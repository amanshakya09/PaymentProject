"""Typed in-memory fakes implementing domain.ports Protocols for unit and contract tests."""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Mapping
from datetime import datetime
from typing import Literal
from uuid import UUID

import numpy as np
from numpy.typing import NDArray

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
    ) -> PgStatsSnapshot:
        """Fetch live OK/BD/TD counters and CUSUM state for one corridor."""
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
        return self.get_snapshot(pg, rail, issuer_bank_code, prior)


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
        self.outbox_events.append((outbox_event_type, outbox_payload))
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
        self.outbox_events.append(
            (
                "BANK_DOWNTIME_UPDATED",
                {
                    "provider": event.provider,
                    "external_downtime_id": event.external_downtime_id,
                    "status": event.status,
                    "issuer_bank_code": event.issuer_bank_code,
                },
            )
        )
        return True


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
