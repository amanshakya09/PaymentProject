"""Contextual Thompson Sampling Multi-PG router and state-store contracts."""

from __future__ import annotations

import random
import time
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from payment_project.routing.cusum import (
    BreakerStatus,
    CusumConfig,
    CusumState,
    PaymentOutcome,
    breaker_status,
    update_cusum_state,
)
from payment_project.routing.priors import BetaPrior, NpciPriorStore

PaymentGateway = Literal["RAZORPAY", "CASHFREE", "PAYU"]
PaymentRail = Literal["UPI", "CARD", "NETBANKING"]


class RoutingContext(BaseModel):
    """Non-custodial checkout routing context passed into Pillar 1."""

    model_config = ConfigDict(frozen=True)

    payment_rail: PaymentRail
    issuer_bank_code: str = Field(min_length=1, max_length=32)
    amount_paise: int = Field(ge=0)
    candidate_pgs: tuple[PaymentGateway, ...] = Field(min_length=1)
    pincode_prefix: str | None = Field(default=None, pattern=r"^\d{3}$")


class PgStatsSnapshot(BaseModel):
    """Live sliding-window gateway counters and CUSUM state for one (PG, rail, bank) corridor."""

    model_config = ConfigDict(frozen=True)

    pg: PaymentGateway
    live_ok: int = Field(default=0, ge=0)
    live_bd: int = Field(default=0, ge=0)
    live_td: int = Field(default=0, ge=0)
    cusum: CusumState


class PgScoreDetail(BaseModel):
    """Audit detail for a single candidate PG during routing selection."""

    model_config = ConfigDict(frozen=True)

    pg: PaymentGateway
    alpha: float
    beta: float
    mean_tech_sr: float
    sampled_score: float
    breaker_state: BreakerStatus
    cusum_s_pos: float
    eligible: bool


class RoutingDecision(BaseModel):
    """Pillar 1 routing output with ranked fallbacks and breaker diagnostics."""

    model_config = ConfigDict(frozen=True)

    selected_pg: PaymentGateway
    ranked_pgs: tuple[PaymentGateway, ...]
    cusum_tripped_pgs: tuple[PaymentGateway, ...]
    half_open_probed_pg: PaymentGateway | None = None
    all_pgs_tripped_fallback: bool = False
    prior_source: str
    pg_details: tuple[PgScoreDetail, ...]


class RouterConfig(BaseModel):
    """Configuration for Contextual Thompson Sampling & live-window blending."""

    model_config = ConfigDict(frozen=True)

    live_window_cap: float = Field(default=500.0, gt=0.0)
    high_ticket_paise: int = Field(default=5_000_000, ge=0)
    high_ticket_td_penalty: float = Field(default=0.02, ge=0.0, le=0.5)
    cusum: CusumConfig = Field(default_factory=CusumConfig)


class PgStateStore(Protocol):
    """Abstract interface implemented by InMemoryPgStateStore (tests) and Redis (runtime)."""

    def get_snapshot(
        self,
        pg: PaymentGateway,
        rail: PaymentRail,
        issuer_bank_code: str,
        prior: BetaPrior,
    ) -> PgStatsSnapshot: ...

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
    ) -> PgStatsSnapshot: ...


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
    ) -> PgStatsSnapshot:
        """Fetch live OK/BD/TD counters and CUSUM state for a corridor."""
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
        return self.get_snapshot(pg, rail, issuer_bank_code, prior)


class SmartGatewayRouter:
    """Contextual Thompson Sampling router guarded by TD-only CUSUM circuit breakers."""

    def __init__(
        self,
        prior_store: NpciPriorStore,
        state_store: PgStateStore,
        *,
        config: RouterConfig | None = None,
        seed: int | None = None,
    ) -> None:
        self._priors = prior_store
        self._store = state_store
        self._config = config or RouterConfig()
        self._rng = random.Random(seed)  # nosec B311

    @property
    def config(self) -> RouterConfig:
        """Return router configuration."""
        return self._config

    def _effective_posterior(
        self,
        prior: BetaPrior,
        snapshot: PgStatsSnapshot,
        context: RoutingContext,
    ) -> tuple[float, float]:
        """Blend NPCI prior with capped live technical OK/TD outcomes (ignoring BD)."""
        live_tech_total = snapshot.live_ok + snapshot.live_td
        if live_tech_total > 0 and live_tech_total > self._config.live_window_cap:
            scale = self._config.live_window_cap / float(live_tech_total)
            eff_ok = snapshot.live_ok * scale
            eff_td = snapshot.live_td * scale
        else:
            eff_ok = float(snapshot.live_ok)
            eff_td = float(snapshot.live_td)

        # High-ticket transactions amplify sensitivity to recent TD variance.
        td_penalty = (
            self._config.high_ticket_td_penalty * eff_td
            if context.amount_paise >= self._config.high_ticket_paise
            else 0.0
        )
        alpha = max(prior.alpha_0 + eff_ok, 1e-3)
        beta = max(prior.beta_0 + eff_td + td_penalty, 1e-3)
        return alpha, beta

    def select_gateway(
        self,
        context: RoutingContext,
        *,
        now_ts: float | None = None,
    ) -> RoutingDecision:
        """Rank candidate payment gateways using CUSUM filtering + Thompson Sampling."""
        ts_now = time.time() if now_ts is None else now_ts
        prior = self._priors.get_prior(context.issuer_bank_code)
        unique_pgs = tuple(dict.fromkeys(context.candidate_pgs))

        details: list[PgScoreDetail] = []
        closed_details: list[PgScoreDetail] = []
        half_open_details: list[PgScoreDetail] = []
        tripped_pgs: list[PaymentGateway] = []

        for pg in unique_pgs:
            snap = self._store.get_snapshot(
                pg, context.payment_rail, context.issuer_bank_code, prior
            )
            status = breaker_status(snap.cusum, now_ts=ts_now)
            alpha, beta = self._effective_posterior(prior, snap, context)
            sampled = self._rng.betavariate(alpha, beta)
            mean_sr = alpha / (alpha + beta)
            is_closed = status == "CLOSED"

            detail = PgScoreDetail(
                pg=pg,
                alpha=round(alpha, 4),
                beta=round(beta, 4),
                mean_tech_sr=round(mean_sr, 6),
                sampled_score=round(sampled, 6),
                breaker_state=status,
                cusum_s_pos=round(snap.cusum.s_pos, 4),
                eligible=is_closed,
            )
            details.append(detail)
            if status == "CLOSED":
                closed_details.append(detail)
            else:
                tripped_pgs.append(pg)
                if status == "HALF_OPEN":
                    half_open_details.append(detail)

        probed_pg: PaymentGateway | None = None
        all_tripped_fallback = False

        if closed_details:
            closed_sorted = sorted(closed_details, key=lambda d: d.sampled_score, reverse=True)
            if half_open_details and self._rng.random() < self._config.cusum.half_open_probe_prob:
                probe_candidate = self._rng.choice(half_open_details)
                probed_pg = probe_candidate.pg
                ranked = (
                    probed_pg,
                    *(d.pg for d in closed_sorted),
                    *(d.pg for d in details if d.pg != probed_pg and not d.eligible),
                )
            else:
                non_closed = sorted(
                    (d for d in details if not d.eligible),
                    key=lambda d: (d.cusum_s_pos, -d.sampled_score),
                )
                ranked = (*(d.pg for d in closed_sorted), *(d.pg for d in non_closed))
        elif half_open_details:
            # All CLOSED PGs exhausted; route preferentially to HALF_OPEN candidates.
            all_tripped_fallback = True
            ho_sorted = sorted(half_open_details, key=lambda d: d.sampled_score, reverse=True)
            open_sorted = sorted(
                (d for d in details if d.breaker_state == "OPEN"),
                key=lambda d: (d.cusum_s_pos, -d.sampled_score),
            )
            probed_pg = ho_sorted[0].pg
            ranked = (*(d.pg for d in ho_sorted), *(d.pg for d in open_sorted))
        else:
            # Emergency fallback: all candidate PGs OPEN -> choose lowest CUSUM accumulation.
            all_tripped_fallback = True
            fallback_sorted = sorted(details, key=lambda d: (d.cusum_s_pos, -d.sampled_score))
            ranked = tuple(d.pg for d in fallback_sorted)

        return RoutingDecision(
            selected_pg=ranked[0],
            ranked_pgs=ranked,
            cusum_tripped_pgs=tuple(tripped_pgs),
            half_open_probed_pg=probed_pg,
            all_pgs_tripped_fallback=all_tripped_fallback,
            prior_source=prior.source,
            pg_details=tuple(details),
        )

    def record_outcome(
        self,
        pg: PaymentGateway,
        context: RoutingContext,
        outcome: PaymentOutcome,
        *,
        now_ts: float | None = None,
    ) -> PgStatsSnapshot:
        """Record live transaction outcome back into PG corridor counters and CUSUM state."""
        ts_now = time.time() if now_ts is None else now_ts
        prior = self._priors.get_prior(context.issuer_bank_code)
        return self._store.record_outcome(
            pg,
            context.payment_rail,
            context.issuer_bank_code,
            outcome,
            prior,
            now_ts=ts_now,
            cusum_config=self._config.cusum,
        )
