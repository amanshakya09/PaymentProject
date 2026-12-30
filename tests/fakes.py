"""Typed in-memory fakes implementing domain.ports Protocols for unit and contract tests."""

from __future__ import annotations

from datetime import datetime

import numpy as np
from numpy.typing import NDArray

from payment_project.domain.cod.cod_policy import COD_MODEL_FEATURES, cod_signals_to_feature_vector
from payment_project.domain.fraud.ato_policy import ATO_MODEL_FEATURES, signals_to_feature_vector
from payment_project.domain.models import (
    AtoModelMetadata,
    AtoVelocitySignals,
    BankDowntimeEvent,
    BetaPrior,
    CodCheckoutSignals,
    CodModelMetadata,
    CusumConfig,
    CusumState,
    PaymentGateway,
    PaymentOutcome,
    PaymentRail,
    PgStatsSnapshot,
)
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
