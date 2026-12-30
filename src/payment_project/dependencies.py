"""Composition Root (DIP + SRP): Wires ONNX, Redis, Postgres, ClickHouse, and use cases."""

from __future__ import annotations

import logging
import queue
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from fastapi import HTTPException, Request, status

from payment_project.adapters.cache import (
    InMemoryPgStateStore,
    RedisFeatureStore,
    create_redis_client,
)
from payment_project.adapters.db import (
    ClickHouseTelemetryRepo,
    PostgresPaymentRepository,
    create_clickhouse_client,
    create_postgres_pool,
)
from payment_project.adapters.ml import AtoOnnxScorer, CodOnnxScorer
from payment_project.adapters.webhooks import CashfreeWebhookAdapter, RazorpayWebhookAdapter
from payment_project.application import EvaluatePaymentUseCase, IngestWebhookUseCase
from payment_project.config import Settings
from payment_project.domain.cod import CodGatekeeper
from payment_project.domain.fraud import AtoGuard
from payment_project.domain.models import (
    BankDowntimeEvent,
    CheckoutEvaluationCommand,
    CheckoutEvaluationResult,
    PaymentGateway,
    PaymentRail,
)
from payment_project.domain.ports import (
    DowntimeFlagPort,
    PaymentPersistencePort,
    PgStateStore,
    TelemetryReadPort,
    WebhookDedupPort,
)
from payment_project.domain.routing import NpciPriorStore, SmartGatewayRouter
from payment_project.domain.routing.circuit_breaker import is_downtime_event_active
from payment_project.ml.fit_npci_priors import calibrate_priors_from_npci_parquet

_LOGGER = logging.getLogger(__name__)


class _AsyncAuditQueue:
    """Non-blocking background OLTP audit writer decoupling checkout sockets from PG fsync."""

    def __init__(self, persistence: PaymentPersistencePort, *, maxsize: int = 10_000) -> None:
        self._persistence = persistence
        self._queue: queue.Queue[
            tuple[CheckoutEvaluationCommand, CheckoutEvaluationResult] | None
        ] = queue.Queue(maxsize=maxsize)
        self._thread = threading.Thread(target=self._worker, name="audit-writer", daemon=True)
        self._thread.start()

    def enqueue(
        self,
        command: CheckoutEvaluationCommand,
        result: CheckoutEvaluationResult,
    ) -> None:
        try:
            self._queue.put_nowait((command, result))
        except queue.Full:
            _LOGGER.warning("Audit queue full; dropping non-critical OLTP checkout audit log.")

    def _worker(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                self._queue.task_done()
                return
            cmd, res = item
            try:
                self._persistence.record_checkout_evaluation(cmd, res)
            except Exception as exc:
                _LOGGER.warning("Async OLTP checkout audit write failed: %s", exc)
            finally:
                self._queue.task_done()

    def close(self) -> None:
        try:
            self._queue.put(None, timeout=0.5)
        except queue.Full:
            return
        self._thread.join(timeout=2.0)


class _InMemoryFallbackDowntimeFlags:
    """Thread-safe fallback DowntimeFlagPort used only when Redis URL is unconfigured."""

    def __init__(self) -> None:
        self._events: dict[tuple[str, str, str], BankDowntimeEvent] = {}

    def apply_downtime_event(self, event: BankDowntimeEvent, *, now: datetime) -> None:
        del now
        key = (
            event.provider.upper(),
            event.payment_method.upper(),
            event.issuer_bank_code.upper(),
        )
        prev = self._events.get(key)
        if prev is not None and event.provider_updated_at <= prev.provider_updated_at:
            return
        self._events[key] = event

    def is_bank_downtime_active(
        self,
        gateway: PaymentGateway,
        rail: PaymentRail,
        issuer_bank_code: str,
        *,
        now: datetime,
    ) -> bool:
        key = (gateway.upper(), rail.upper(), issuer_bank_code.upper())
        ev = self._events.get(key)
        if ev is None:
            return False
        return is_downtime_event_active(ev, now=now)


@dataclass(slots=True)
class AppContainer:
    """Runtime container managed across FastAPI lifespan."""

    settings: Settings
    prior_store: NpciPriorStore
    ato_onnx_loaded: bool
    cod_onnx_loaded: bool
    evaluate_use_case: EvaluatePaymentUseCase
    webhook_use_cases: dict[str, IngestWebhookUseCase]
    telemetry_reader: TelemetryReadPort | None
    redis_ping: Callable[[], bool]
    postgres_ping: Callable[[], bool]
    cleanup_callbacks: list[Callable[[], None]] = field(default_factory=list)

    def close(self) -> None:
        """Cleanly dispose connection pools and clients on application shutdown."""
        for cb in self.cleanup_callbacks:
            try:
                cb()
            except Exception:
                continue


def _ping_unavailable() -> bool:
    """Default ping fallback when an optional backing store URL is omitted."""
    return False


def build_app_container(settings: Settings | None = None) -> AppContainer:
    """Assemble concrete infrastructure adapters into pure Hexagonal application use cases."""
    cfg = settings or Settings()
    cleanups: list[Callable[[], None]] = []

    prior_store = calibrate_priors_from_npci_parquet(cfg.npci_parquet_dir)

    ato_scorer = (
        AtoOnnxScorer.from_model_dir(cfg.ato_model_path) if cfg.ato_model_path.is_file() else None
    )
    cod_scorer = (
        CodOnnxScorer.from_model_dir(cfg.cod_model_path) if cfg.cod_model_path.is_file() else None
    )

    state_store: PgStateStore
    downtime_flags: DowntimeFlagPort
    dedup_cache: WebhookDedupPort | None = None
    redis_ping: Callable[[], bool]

    if cfg.redis_url:
        redis_client = create_redis_client(cfg.redis_url, timeout_ms=cfg.redis_timeout_ms)
        redis_store = RedisFeatureStore(
            redis_client,
            default_downtime_ttl_seconds=cfg.downtime_default_ttl_seconds,
        )
        state_store = redis_store
        downtime_flags = redis_store
        dedup_cache = redis_store
        redis_ping = redis_store.ping
        cleanups.append(redis_client.close)
    else:
        state_store = InMemoryPgStateStore()
        downtime_flags = _InMemoryFallbackDowntimeFlags()
        redis_ping = _ping_unavailable

    persistence: PaymentPersistencePort | None = None
    audit_enqueuer: Callable[[CheckoutEvaluationCommand, CheckoutEvaluationResult], None] | None = (
        None
    )
    postgres_ping: Callable[[], bool]
    if cfg.postgres_dsn:
        pg_pool: Any = create_postgres_pool(cfg.postgres_dsn)
        pg_repo = PostgresPaymentRepository(pg_pool)
        persistence = pg_repo
        postgres_ping = pg_repo.ping
        audit_writer = _AsyncAuditQueue(pg_repo)
        audit_enqueuer = audit_writer.enqueue
        cleanups.append(audit_writer.close)
        cleanups.append(pg_pool.close)
    else:
        postgres_ping = _ping_unavailable

    telemetry_reader: TelemetryReadPort | None = None
    if cfg.clickhouse_host:
        ch_client = create_clickhouse_client(
            host=cfg.clickhouse_host,
            port=cfg.clickhouse_port,
            username=cfg.clickhouse_user,
            password=cfg.clickhouse_password,
            database=cfg.clickhouse_db,
        )
        telemetry_reader = ClickHouseTelemetryRepo(ch_client)

    router = SmartGatewayRouter(prior_store, state_store, downtime_store=downtime_flags)
    ato_guard = AtoGuard(ato_scorer)
    cod_gatekeeper = CodGatekeeper(cod_scorer)
    evaluate_uc = EvaluatePaymentUseCase(
        router,
        ato_guard,
        cod_gatekeeper,
        persistence=persistence,
        audit_enqueuer=audit_enqueuer,
    )

    webhook_ucs: dict[str, IngestWebhookUseCase] = {}
    if persistence is not None:
        webhook_ucs["razorpay"] = IngestWebhookUseCase(
            RazorpayWebhookAdapter(cfg.razorpay_webhook_secret),
            persistence,
            state_store,
            downtime_flags,
            prior_store,
            dedup_cache=dedup_cache,
        )
        webhook_ucs["cashfree"] = IngestWebhookUseCase(
            CashfreeWebhookAdapter(cfg.cashfree_webhook_secret),
            persistence,
            state_store,
            downtime_flags,
            prior_store,
            dedup_cache=dedup_cache,
        )

    return AppContainer(
        settings=cfg,
        prior_store=prior_store,
        ato_onnx_loaded=ato_scorer is not None,
        cod_onnx_loaded=cod_scorer is not None,
        evaluate_use_case=evaluate_uc,
        webhook_use_cases=webhook_ucs,
        telemetry_reader=telemetry_reader,
        redis_ping=redis_ping,
        postgres_ping=postgres_ping,
        cleanup_callbacks=cleanups,
    )


def get_container(request: Request) -> AppContainer:
    """Resolve active AppContainer stored on FastAPI application state."""
    container: AppContainer | None = getattr(request.app.state, "container", None)
    if container is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Application container not initialized.",
        )
    return container


def get_evaluate_use_case(request: Request) -> EvaluatePaymentUseCase:
    """FastAPI Depends provider returning EvaluatePaymentUseCase."""
    return get_container(request).evaluate_use_case


def get_webhook_use_cases(request: Request) -> dict[str, IngestWebhookUseCase]:
    """FastAPI Depends provider returning configured webhook ingestion handlers."""
    return get_container(request).webhook_use_cases


def get_telemetry_reader(request: Request) -> TelemetryReadPort:
    """FastAPI Depends provider returning ClickHouse Radar reader when available."""
    reader = get_container(request).telemetry_reader
    if reader is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ClickHouse OLAP radar is not configured.",
        )
    return reader
