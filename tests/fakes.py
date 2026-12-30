"""Typed in-memory fakes implementing domain.ports Protocols for unit and contract tests."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID

import numpy as np
from numpy.typing import NDArray
from redis.exceptions import TimeoutError as RedisTimeoutError

from payment_project.adapters.db.postgres_write import (
    SqlConnectionProtocol,
    SqlCursorProtocol,
)
from payment_project.domain.cod.cod_policy import COD_MODEL_FEATURES, cod_signals_to_feature_vector
from payment_project.domain.fraud.ato_policy import ATO_MODEL_FEATURES, signals_to_feature_vector
from payment_project.domain.models import (
    AtoModelMetadata,
    AtoVelocitySignals,
    BankDowntimeEvent,
    BetaPrior,
    CanonicalPaymentState,
    CheckoutEvaluationCommand,
    CheckoutEvaluationResult,
    CodCheckoutSignals,
    CodModelMetadata,
    CusumConfig,
    CusumState,
    OutboxEventRecord,
    ParsedWebhook,
    PaymentGateway,
    PaymentIntentRecord,
    PaymentOutcome,
    PaymentRail,
    PgStatsSnapshot,
    WebhookProcessingStatus,
    WebhookProvider,
)
from payment_project.domain.payments import STATE_RANKS
from payment_project.domain.routing.circuit_breaker import is_downtime_event_active
from payment_project.domain.routing.cusum import update_cusum_state


class FakePgStateStore:
    """In-memory fake implementing PgStateStore Protocol cleanly for fast isolated tests."""

    def __init__(self, *, window_decay: float = 0.995) -> None:
        self._window_decay = window_decay
        self._counts: dict[tuple[PaymentGateway, PaymentRail, str], list[float]] = {}
        self._cusums: dict[tuple[PaymentGateway, PaymentRail, str], CusumState] = {}

    def _key(
        self,
        pg: PaymentGateway,
        rail: PaymentRail,
        issuer_bank_code: str,
    ) -> tuple[PaymentGateway, PaymentRail, str]:
        return (pg, rail, issuer_bank_code.strip().upper())

    def get_snapshot(
        self,
        pg: PaymentGateway,
        rail: PaymentRail,
        issuer_bank_code: str,
        prior: BetaPrior,
        *,
        now_ts: float | None = None,
    ) -> PgStatsSnapshot:
        """Fetch live OK/BD/TD counters and CUSUM state for one corridor."""
        del now_ts
        key = self._key(pg, rail, issuer_bank_code)
        ok_cnt, bd_cnt, td_cnt = self._counts.get(key, [0.0, 0.0, 0.0])
        cusum = self._cusums.get(key, CusumState(mu_0=prior.baseline_td_rate))
        return PgStatsSnapshot(
            pg=pg,
            live_ok=round(ok_cnt),
            live_bd=round(bd_cnt),
            live_td=round(td_cnt),
            cusum=cusum,
        )

    def record_outcome(
        self,
        pg: PaymentGateway,
        rail: PaymentRail,
        issuer_bank_code: str,
        outcome: PaymentOutcome,
        prior: BetaPrior,
        *,
        now_ts: float,
        cusum_config: CusumConfig,
    ) -> PgStatsSnapshot:
        """Advance OK/BD/TD counters and TD-only CUSUM state."""
        key = self._key(pg, rail, issuer_bank_code)
        counts = self._counts.setdefault(key, [0.0, 0.0, 0.0])
        counts[0] *= self._window_decay
        counts[1] *= self._window_decay
        counts[2] *= self._window_decay
        if outcome == "OK":
            counts[0] += 1.0
        elif outcome == "BD":
            counts[1] += 1.0
        else:
            counts[2] += 1.0
        prev_cusum = self._cusums.get(key, CusumState(mu_0=prior.baseline_td_rate))
        self._cusums[key] = update_cusum_state(
            prev_cusum,
            outcome,
            now_ts=now_ts,
            config=cusum_config,
        )
        return self.get_snapshot(pg, rail, issuer_bank_code, prior, now_ts=now_ts)


class FakeDowntimeFlagStore:
    """In-memory fake implementing DowntimeFlagPort with stale-event ordering guards."""

    def __init__(self) -> None:
        self._events: dict[tuple[str, str, str], BankDowntimeEvent] = {}

    def apply_downtime_event(self, event: BankDowntimeEvent, *, now: datetime) -> None:
        """Store downtime notice unless superseded by a newer provider_updated_at timestamp."""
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
        """Check whether an ACTIVE, in-window downtime flag exists for the corridor."""
        key = (gateway.upper(), rail.upper(), issuer_bank_code.upper())
        event = self._events.get(key)
        if event is None:
            return False
        return is_downtime_event_active(event, now=now)


class FakeAtoScorer:
    """Deterministic fake implementing AtoScorerPort for unit and LSP contract tests."""

    def __init__(self, metadata: AtoModelMetadata | None = None) -> None:
        self._metadata = metadata or AtoModelMetadata(
            model_version="fake_ato_v1",
            feature_names=ATO_MODEL_FEATURES,
            block_threshold=0.80,
            step_up_threshold=0.40,
        )

    @property
    def metadata(self) -> AtoModelMetadata:
        """Return model schema and threshold metadata."""
        return self._metadata

    def predict_batch(self, features: NDArray[np.float32]) -> NDArray[np.float64]:
        """Score a (N, 20) float32 batch monotonically between [0.0, 1.0]."""
        arr = np.asarray(features, dtype=np.float32)
        if arr.ndim != 2 or arr.shape[1] != len(ATO_MODEL_FEATURES):
            raise ValueError(
                f"Expected shape (N, {len(ATO_MODEL_FEATURES)}), got {tuple(arr.shape)}."
            )
        log_amt = np.clip(arr[:, 4], 0.0, 20.0)
        raw = 1.0 / (1.0 + np.exp(-(log_amt - 11.5)))
        return np.asarray(raw, dtype=np.float64)

    def predict_one(self, signals: AtoVelocitySignals) -> float:
        """Score a single request signal."""
        return float(self.predict_batch(signals_to_feature_vector(signals))[0])


class FakeCodScorer:
    """Deterministic fake implementing CodScorerPort for unit and LSP contract tests."""

    def __init__(self, metadata: CodModelMetadata | None = None) -> None:
        self._metadata = metadata or CodModelMetadata(
            model_version="fake_cod_v1",
            feature_names=COD_MODEL_FEATURES,
            force_prepaid_threshold=0.50,
        )

    @property
    def metadata(self) -> CodModelMetadata:
        """Return model schema and threshold metadata."""
        return self._metadata

    def predict_batch(self, features: NDArray[np.float32]) -> NDArray[np.float64]:
        """Score a (N, 35) float32 batch monotonically between [0.0, 1.0]."""
        arr = np.asarray(features, dtype=np.float32)
        if arr.ndim != 2 or arr.shape[1] != len(COD_MODEL_FEATURES):
            raise ValueError(
                f"Expected shape (N, {len(COD_MODEL_FEATURES)}), got {tuple(arr.shape)}."
            )
        tier = np.where(np.isnan(arr[:, 19]), 1.0, arr[:, 19])
        delivery_days = np.clip(arr[:, 18], 1.0, 7.0)
        logit = (tier - 2.0) * 1.1 + (delivery_days - 3.5) * 0.8 - 1.2
        return np.asarray(1.0 / (1.0 + np.exp(-logit)), dtype=np.float64)

    def predict_one(self, signals: CodCheckoutSignals) -> float:
        """Score a single COD checkout request signal."""
        return float(self.predict_batch(cod_signals_to_feature_vector(signals))[0])


class FakeWebhookDedupStore:
    """In-memory fake implementing WebhookDedupPort (emulates Redis SET NX EX)."""

    def __init__(self) -> None:
        self._seen: set[tuple[WebhookProvider, str]] = set()

    def claim_if_unseen(
        self,
        provider: WebhookProvider,
        provider_event_id: str,
        *,
        ttl_seconds: int = 172_800,
    ) -> bool:
        """Return True on first observation of (provider, provider_event_id), else False."""
        del ttl_seconds
        key = (provider, provider_event_id)
        if key in self._seen:
            return False
        self._seen.add(key)
        return True


class FakePersistenceStore:
    """In-memory fake implementing PaymentPersistencePort + Transactional Outbox."""

    def __init__(self, *, fail_checkout_writes: bool = False) -> None:
        self._fail_checkout_writes = fail_checkout_writes
        self.intents: dict[UUID, PaymentIntentRecord] = {}
        self.evaluations: list[tuple[CheckoutEvaluationCommand, CheckoutEvaluationResult]] = []
        self.webhook_logs: dict[tuple[WebhookProvider, str], dict[str, object]] = {}
        self.bank_downtimes: dict[tuple[str, str, str, str], BankDowntimeEvent] = {}
        self.outbox_events: list[tuple[str, dict[str, object]]] = []
        self._outbox_rows: list[dict[str, Any]] = []
        self._next_outbox_id = 1

    def ping(self) -> bool:
        """Return True when healthy."""
        return not self._fail_checkout_writes

    def _append_outbox(
        self, aggregate_type: str, aggregate_id: str, event_type: str, payload: dict[str, object]
    ) -> None:
        self.outbox_events.append((event_type, payload))
        self._outbox_rows.append(
            {
                "outbox_id": self._next_outbox_id,
                "aggregate_type": aggregate_type,
                "aggregate_id": aggregate_id,
                "event_type": event_type,
                "payload": payload,
                "status": "PENDING",
                "retry_count": 0,
                "last_error": None,
                "dead_lettered_at": None,
                "available_at": datetime.now(tz=UTC),
            }
        )
        self._next_outbox_id += 1

    def record_checkout_evaluation(
        self,
        command: CheckoutEvaluationCommand,
        result: CheckoutEvaluationResult,
    ) -> None:
        """Store evaluation audit record and initial CREATED/ROUTED payment intent."""
        if self._fail_checkout_writes:
            raise RuntimeError("Simulated OLTP persistence outage.")
        self.evaluations.append((command, result))
        state: CanonicalPaymentState = "ROUTED" if result.routing is not None else "CREATED"
        self.intents[result.payment_intent_id] = PaymentIntentRecord(
            payment_intent_id=result.payment_intent_id,
            merchant_id=command.merchant_id,
            idempotency_key=command.idempotency_key,
            order_hash=command.order_hash,
            account_hash=command.account_hash,
            payment_rail=command.payment_rail,
            issuer_bank_code=command.issuer_bank_code,
            amount_paise=command.amount_paise,
            selected_pg=result.routing.selected_pg if result.routing is not None else None,
            canonical_state=state,
            state_rank=STATE_RANKS[state],
            last_event_at=None,
        )
        self._append_outbox(
            "PAYMENT_INTENT",
            str(result.payment_intent_id),
            "EVALUATION_RECORDED",
            {
                "payment_intent_id": str(result.payment_intent_id),
                "selected_pg": (result.routing.selected_pg if result.routing is not None else None),
                "payment_rail": command.payment_rail,
                "issuer_bank_code": command.issuer_bank_code,
            },
        )

    def claim_webhook_event(
        self,
        *,
        provider: WebhookProvider,
        provider_event_id: str,
        event_type: str,
        payload_sha256: str,
        sig_verified: bool,
    ) -> bool:
        """Enforce unique (provider, provider_event_id) idempotency lock."""
        key = (provider, provider_event_id)
        if key in self.webhook_logs:
            return False
        self.webhook_logs[key] = {
            "event_type": event_type,
            "payload_sha256": payload_sha256,
            "sig_verified": sig_verified,
            "status": "RECEIVED",
        }
        return True

    def mark_webhook_status(
        self,
        *,
        provider: WebhookProvider,
        provider_event_id: str,
        status: WebhookProcessingStatus,
        payment_intent_id: UUID | None = None,
        failure_class: Literal["BD", "TD"] | None = None,
    ) -> None:
        """Update logged webhook processing outcome."""
        entry = self.webhook_logs[(provider, provider_event_id)]
        entry["status"] = status
        entry["payment_intent_id"] = payment_intent_id
        entry["failure_class"] = failure_class

    def get_payment_intent(self, payment_intent_id: UUID) -> PaymentIntentRecord | None:
        """Fetch stored payment intent by UUID."""
        return self.intents.get(payment_intent_id)

    def apply_payment_state_update(
        self,
        *,
        payment_intent_id: UUID,
        new_state: CanonicalPaymentState,
        new_rank: int,
        event_ts: datetime,
        outbox_event_type: str,
        outbox_payload: dict[str, object],
    ) -> bool:
        """Atomically advance intent state when monotonic rank strictly increases."""
        intent = self.intents.get(payment_intent_id)
        if intent is None or new_rank <= intent.state_rank:
            return False
        self.intents[payment_intent_id] = PaymentIntentRecord(
            payment_intent_id=intent.payment_intent_id,
            merchant_id=intent.merchant_id,
            idempotency_key=intent.idempotency_key,
            order_hash=intent.order_hash,
            account_hash=intent.account_hash,
            payment_rail=intent.payment_rail,
            issuer_bank_code=intent.issuer_bank_code,
            amount_paise=intent.amount_paise,
            selected_pg=intent.selected_pg,
            canonical_state=new_state,
            state_rank=new_rank,
            last_event_at=event_ts,
        )
        self._append_outbox(
            "PAYMENT_INTENT",
            str(payment_intent_id),
            outbox_event_type,
            outbox_payload,
        )
        return True

    def upsert_bank_downtime(self, event: BankDowntimeEvent) -> bool:
        """Upsert downtime row only if newer than stored provider_updated_at, appending outbox."""
        key = (
            event.provider,
            event.external_downtime_id,
            event.payment_method,
            event.issuer_bank_code,
        )
        prev = self.bank_downtimes.get(key)
        if prev is not None and event.provider_updated_at <= prev.provider_updated_at:
            return False
        self.bank_downtimes[key] = event
        self._append_outbox(
            "BANK_DOWNTIME",
            f"{event.provider}:{event.external_downtime_id}",
            "BANK_DOWNTIME_UPDATED",
            {
                "provider": event.provider,
                "external_downtime_id": event.external_downtime_id,
                "status": event.status,
                "payment_method": event.payment_method,
                "issuer_bank_code": event.issuer_bank_code,
            },
        )
        return True

    def claim_pending_outbox(self, limit: int) -> tuple[OutboxEventRecord, ...]:
        """Return up to limit PENDING outbox records under a 30s claim lease."""
        now = datetime.now(tz=UTC)
        pending = [
            r for r in self._outbox_rows if r["status"] == "PENDING" and r["available_at"] <= now
        ][: max(1, limit)]
        claimed: list[OutboxEventRecord] = []
        for r in pending:
            r["available_at"] = now + timedelta(seconds=30)
            claimed.append(
                OutboxEventRecord(
                    outbox_id=int(r["outbox_id"]),
                    aggregate_type=str(r["aggregate_type"]),
                    aggregate_id=str(r["aggregate_id"]),
                    event_type=str(r["event_type"]),
                    payload=dict(r["payload"]),
                    retry_count=int(r["retry_count"]),
                    last_error=str(r["last_error"]) if r["last_error"] is not None else None,
                    dead_lettered_at=r["dead_lettered_at"],
                )
            )
        return tuple(claimed)

    def mark_outbox_relayed(self, outbox_ids: tuple[int, ...]) -> None:
        """Mark claimed outbox rows as RELAYED."""
        id_set = set(outbox_ids)
        for row in self._outbox_rows:
            if int(row["outbox_id"]) in id_set:
                row["status"] = "RELAYED"
                row["last_error"] = None

    def mark_outbox_retry(self, outbox_id: int, *, error: str, max_attempts: int) -> None:
        """Increment retry_count with error context or dead-letter on max_attempts."""
        now = datetime.now(tz=UTC)
        for row in self._outbox_rows:
            if int(row["outbox_id"]) == outbox_id:
                row["retry_count"] = int(row["retry_count"]) + 1
                row["last_error"] = error[:500]
                row["available_at"] = now
                if int(row["retry_count"]) >= max(1, max_attempts):
                    row["status"] = "DEAD_LETTER"
                    row["dead_lettered_at"] = now


class FakeWebhookParser:
    """In-memory fake implementing WebhookParserPort for LSP contract verification."""

    def __init__(self, secret: str = "fake-secret", provider: WebhookProvider = "PAYU") -> None:
        self._secret = secret.encode("utf-8")
        self._provider = provider

    @property
    def provider(self) -> WebhookProvider:
        """Return configured fake provider."""
        return self._provider

    def verify_signature(self, headers: Mapping[str, str], raw_body: bytes) -> bool:
        """Check x-fake-signature HMAC-SHA256 hex digest."""
        sig = next((v for k, v in headers.items() if k.lower() == "x-fake-signature"), "")
        if not sig:
            return False
        expected = hmac.new(self._secret, raw_body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, sig.lower())

    def parse_webhook(self, headers: Mapping[str, str], raw_body: bytes) -> ParsedWebhook:
        """Parse minimal JSON object into ParsedWebhook."""
        del headers
        data = json.loads(raw_body.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Expected JSON object.")
        return ParsedWebhook(
            provider=self._provider,
            provider_event_id=str(data.get("id", "evt_fake")),
            event_type=str(data.get("event", "unknown")),
            kind="IGNORED",
            payload_sha256=hashlib.sha256(raw_body).hexdigest(),
        )


class FakeRedisPipeline:
    """In-memory Redis Pipeline executing queued hash/expire operations cleanly."""

    def __init__(self, client: FakeRedisClient) -> None:
        self._client = client
        self._ops: list[Callable[[], object]] = []

    def hgetall(self, name: str) -> FakeRedisPipeline:
        def _op() -> dict[str, str]:
            self._client._purge_if_expired(name)
            return dict(self._client.hashes.get(name, {}))

        self._ops.append(_op)
        return self

    def hincrby(self, name: str, key: str, amount: int = 1) -> FakeRedisPipeline:
        def _op() -> int:
            self._client._purge_if_expired(name)
            bucket = self._client.hashes.setdefault(name, {})
            new_val = int(bucket.get(key, "0")) + amount
            bucket[key] = str(new_val)
            return new_val

        self._ops.append(_op)
        return self

    def hset(self, name: str, mapping: Mapping[str, str]) -> FakeRedisPipeline:
        def _op() -> int:
            self._client._purge_if_expired(name)
            bucket = self._client.hashes.setdefault(name, {})
            bucket.update({str(k): str(v) for k, v in mapping.items()})
            return len(mapping)

        self._ops.append(_op)
        return self

    def expire(self, name: str, time: int) -> FakeRedisPipeline:
        def _op() -> bool:
            self._client.set_expire(name, time)
            return True

        self._ops.append(_op)
        return self

    def execute(self) -> list[object]:
        if self._client.simulate_timeout:
            raise RedisTimeoutError("Simulated <15ms Redis socket timeout.")
        return [op() for op in self._ops]


class FakeRedisClient:
    """In-memory behavioral fake implementing RedisClientProtocol with TTL and timeout hooks."""

    def __init__(
        self,
        *,
        simulate_timeout: bool = False,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.simulate_timeout = simulate_timeout
        self._clock = clock
        self.hashes: dict[str, dict[str, str]] = {}
        self.strings: dict[str, str] = {}
        self.ttls: dict[str, int] = {}
        self._expires_at: dict[str, float] = {}

    def _purge_if_expired(self, name: str) -> None:
        exp = self._expires_at.get(name)
        if exp is not None and self._clock() >= exp:
            self.hashes.pop(name, None)
            self.strings.pop(name, None)
            self.ttls.pop(name, None)
            self._expires_at.pop(name, None)

    def set_expire(self, name: str, ttl_seconds: int) -> None:
        self.ttls[name] = ttl_seconds
        self._expires_at[name] = self._clock() + ttl_seconds
        self._purge_if_expired(name)

    def pipeline(self, transaction: bool = False) -> FakeRedisPipeline:
        del transaction
        return FakeRedisPipeline(self)

    def hgetall(self, name: str) -> dict[str, str]:
        if self.simulate_timeout:
            raise RedisTimeoutError("Simulated <15ms Redis socket timeout.")
        self._purge_if_expired(name)
        return dict(self.hashes.get(name, {}))

    def set(
        self,
        name: str,
        value: str,
        *,
        nx: bool = False,
        ex: int | None = None,
    ) -> bool:
        if self.simulate_timeout:
            raise RedisTimeoutError("Simulated <15ms Redis socket timeout.")
        self._purge_if_expired(name)
        if nx and name in self.strings:
            return False
        self.strings[name] = value
        if ex is not None:
            self.set_expire(name, ex)
        return True

    def delete(self, *names: str) -> int:
        if self.simulate_timeout:
            raise RedisTimeoutError("Simulated <15ms Redis socket timeout.")
        deleted = 0
        for name in names:
            self._purge_if_expired(name)
            if name in self.hashes or name in self.strings:
                self.hashes.pop(name, None)
                self.strings.pop(name, None)
                self.ttls.pop(name, None)
                self._expires_at.pop(name, None)
                deleted += 1
        return deleted

    def ping(self) -> bool:
        return not self.simulate_timeout


class _FakeSqlCursor:
    """Minimal cursor returning tuples from FakeSqlConnection."""

    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self._rows = rows

    def fetchone(self) -> tuple[Any, ...] | None:
        return self._rows[0] if self._rows else None

    def fetchall(self) -> list[tuple[Any, ...]]:
        return list(self._rows)


class _FakeSqlConnection:
    """In-memory SQL dispatcher supporting PostgresPaymentRepository parameterized SQL."""

    def __init__(self, db: FakeSqlPool) -> None:
        self._db = db

    @contextmanager
    def transaction(self) -> Iterator[None]:
        yield

    def execute(self, query: Any, params: Any = None) -> SqlCursorProtocol:
        sql = " ".join(str(query).split())
        p = dict(params or {})

        if sql == "SELECT 1":
            return _FakeSqlCursor([(1,)])

        if sql.startswith("INSERT INTO payment_intents"):
            key = (str(p["merchant_id"]), str(p["idempotency_key"]))
            if key not in self._db.intent_idem_keys:
                self._db.intent_idem_keys.add(key)
                pid = UUID(str(p["payment_intent_id"]))
                self._db.intents[pid] = {
                    **p,
                    "payment_intent_id": pid,
                    "last_event_at": None,
                }
            return _FakeSqlCursor([])

        if sql.startswith("INSERT INTO routing_decisions"):
            self._db.decisions.append(p)
            return _FakeSqlCursor([])

        if sql.startswith("INSERT INTO webhook_events"):
            key_wh = (str(p["provider"]), str(p["provider_event_id"]))
            if key_wh in self._db.webhooks:
                return _FakeSqlCursor([])
            self._db.webhooks[key_wh] = {**p, "id": self._db.next_id(), "status": "RECEIVED"}
            return _FakeSqlCursor([(self._db.webhooks[key_wh]["id"],)])

        if sql.startswith("UPDATE webhook_events"):
            key_wh = (str(p["provider"]), str(p["provider_event_id"]))
            if key_wh in self._db.webhooks:
                self._db.webhooks[key_wh]["status"] = p["status"]
            return _FakeSqlCursor([])

        if sql.startswith("SELECT payment_intent_id, merchant_id"):
            pid = UUID(str(p["payment_intent_id"]))
            r = self._db.intents.get(pid)
            if r is None:
                return _FakeSqlCursor([])
            return _FakeSqlCursor(
                [
                    (
                        r["payment_intent_id"],
                        r["merchant_id"],
                        r["idempotency_key"],
                        r["order_hash"],
                        r["account_hash"],
                        r["payment_rail"],
                        r["issuer_bank_code"],
                        r["amount_paise"],
                        r["selected_pg"],
                        r["canonical_state"],
                        r["state_rank"],
                        r["last_event_at"],
                    )
                ]
            )

        if sql.startswith("UPDATE payment_intents"):
            pid = UUID(str(p["payment_intent_id"]))
            r = self._db.intents.get(pid)
            if r is not None and int(r["state_rank"]) < int(p["new_rank"]):
                r["canonical_state"] = p["new_state"]
                r["state_rank"] = int(p["new_rank"])
                r["last_event_at"] = p["event_ts"]
                return _FakeSqlCursor([(pid,)])
            return _FakeSqlCursor([])

        if sql.startswith("INSERT INTO bank_downtime_events"):
            key_dt = (
                str(p["provider"]),
                str(p["external_downtime_id"]),
                str(p["payment_method"]),
                str(p["issuer_bank_code"]),
            )
            prev = self._db.downtimes.get(key_dt)
            if prev is not None and p["provider_updated_at"] <= prev["provider_updated_at"]:
                return _FakeSqlCursor([])
            self._db.downtimes[key_dt] = p
            return _FakeSqlCursor([(p["external_downtime_id"],)])

        if sql.startswith("SELECT provider, external_downtime_id"):
            active = [r for r in self._db.downtimes.values() if r["status"] == "ACTIVE"][
                : int(p["limit"])
            ]
            return _FakeSqlCursor(
                [
                    (
                        r["provider"],
                        r["external_downtime_id"],
                        r["status"],
                        r["severity"],
                        r["payment_method"],
                        r["issuer_bank_code"],
                        r["window_start"],
                        r["window_end"],
                        r["provider_updated_at"],
                    )
                    for r in active
                ]
            )

        if sql.startswith("INSERT INTO domain_outbox_events"):
            oid = self._db.next_id()
            self._db.outbox.append(
                {
                    "outbox_id": oid,
                    "aggregate_type": p["aggregate_type"],
                    "aggregate_id": p["aggregate_id"],
                    "event_type": p["event_type"],
                    "payload": json.loads(str(p["payload"])),
                    "status": "PENDING",
                    "retry_count": 0,
                    "last_error": None,
                    "dead_lettered_at": None,
                    "available_at": datetime.now(tz=UTC),
                }
            )
            return _FakeSqlCursor([])

        if sql.startswith("UPDATE domain_outbox_events SET available_at = NOW()"):
            now = datetime.now(tz=UTC)
            pending = [
                r for r in self._db.outbox if r["status"] == "PENDING" and r["available_at"] <= now
            ][: int(p["limit"])]
            for r in pending:
                r["available_at"] = now + timedelta(seconds=30)
            return _FakeSqlCursor(
                [
                    (
                        r["outbox_id"],
                        r["aggregate_type"],
                        r["aggregate_id"],
                        r["event_type"],
                        r["payload"],
                        r["retry_count"],
                        r["last_error"],
                        r["dead_lettered_at"],
                    )
                    for r in pending
                ]
            )

        if sql.startswith("UPDATE domain_outbox_events SET status = 'RELAYED'"):
            id_set = set(p["ids"])
            for r in self._db.outbox:
                if r["outbox_id"] in id_set:
                    r["status"] = "RELAYED"
                    r["last_error"] = None
            return _FakeSqlCursor([])

        if sql.startswith("UPDATE domain_outbox_events SET retry_count = retry_count + 1"):
            oid = int(p["outbox_id"])
            max_a = int(p["max_attempts"])
            err = str(p.get("last_error", ""))
            now = datetime.now(tz=UTC)
            for r in self._db.outbox:
                if r["outbox_id"] == oid:
                    r["retry_count"] = int(r["retry_count"]) + 1
                    r["last_error"] = err[:500]
                    r["available_at"] = now
                    if int(r["retry_count"]) >= max_a:
                        r["status"] = "DEAD_LETTER"
                        r["dead_lettered_at"] = now
            return _FakeSqlCursor([])

        raise AssertionError(f"Unexpected SQL in FakeSqlPool: {sql}")


class FakeSqlPool:
    """Thread-local in-memory SQL pool backing PostgresPaymentRepository contract tests."""

    def __init__(self, *, fail_connection: bool = False) -> None:
        self.fail_connection = fail_connection
        self.intents: dict[UUID, dict[str, Any]] = {}
        self.intent_idem_keys: set[tuple[str, str]] = set()
        self.decisions: list[dict[str, Any]] = []
        self.webhooks: dict[tuple[str, str], dict[str, Any]] = {}
        self.downtimes: dict[tuple[str, str, str, str], dict[str, Any]] = {}
        self.outbox: list[dict[str, Any]] = []
        self._seq = 1

    def next_id(self) -> int:
        val = self._seq
        self._seq += 1
        return val

    @contextmanager
    def connection(self) -> Iterator[SqlConnectionProtocol]:
        if self.fail_connection:
            raise RuntimeError("Simulated Postgres outage.")
        yield _FakeSqlConnection(self)


class _FakeClickHouseResult:
    def __init__(self, rows: list[list[Any]]) -> None:
        self._rows = rows

    @property
    def result_rows(self) -> Sequence[Sequence[Any]]:
        return self._rows


class FakeClickHouseClient:
    """In-memory behavioral fake implementing ClickHouseClientProtocol."""

    def __init__(
        self,
        *,
        fail_writes: bool = False,
        poison_event_types: set[str] | None = None,
    ) -> None:
        self.fail_writes = fail_writes
        self.poison_event_types = set(poison_event_types or set())
        self.inserted_rows: list[list[Any]] = []

    def ping(self) -> bool:
        return not self.fail_writes

    def insert(
        self,
        table: str,
        data: Sequence[Sequence[Any]],
        column_names: Sequence[str] | None = None,
    ) -> None:
        del table, column_names
        if self.fail_writes:
            raise RuntimeError("Simulated ClickHouse write failure.")
        rows = [list(r) for r in data]
        for row in rows:
            if len(row) > 4 and str(row[4]) in self.poison_event_types:
                raise RuntimeError(f"Simulated ClickHouse poison row failure: {row[4]}")
        self.inserted_rows.extend(rows)

    def query(
        self,
        query: str,
        parameters: Mapping[str, Any] | None = None,
    ) -> _FakeClickHouseResult:
        del query
        limit = int((parameters or {}).get("limit", 50))
        grouped: dict[tuple[str, str, str], list[int]] = {}
        for row in self.inserted_rows:
            key = (str(row[1]), str(row[2]), str(row[3]))
            bucket = grouped.setdefault(key, [0, 0, 0])
            bucket[0] += int(row[7])
            bucket[1] += int(row[8])
            bucket[2] += int(row[9])
        out: list[list[Any]] = [
            [k[0], k[1], k[2], v[0], v[1], v[2]]
            for k, v in sorted(grouped.items(), key=lambda kv: kv[1][2], reverse=True)[:limit]
        ]
        return _FakeClickHouseResult(out)
