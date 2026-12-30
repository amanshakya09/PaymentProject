"""Adapter Pattern + SRP: In-memory PgStateStore implementation for benchmarks and parity tests."""

from __future__ import annotations

from payment_project.domain.models import (
    BetaPrior,
    CusumConfig,
    CusumState,
    PaymentGateway,
    PaymentOutcome,
    PaymentRail,
    PgStatsSnapshot,
)
from payment_project.domain.routing.cusum import update_cusum_state


class InMemoryPgStateStore:
    """Thread-safe/deterministic in-memory PG corridor store for tests and simulation."""

    def __init__(self, *, window_decay: float = 0.995) -> None:
        if not (0.0 < window_decay <= 1.0):
            raise ValueError("window_decay must lie in (0.0, 1.0].")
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
        """Fetch live OK/BD/TD counters and CUSUM state for a corridor."""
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
        """Update decayed OK/BD/TD counters and advance the TD-only CUSUM breaker."""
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
