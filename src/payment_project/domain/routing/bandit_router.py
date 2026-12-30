"""Strategy Pattern + DIP: Contextual Thompson Sampling router using NPCI priors and CUSUM."""

from __future__ import annotations

import random
import time
from collections.abc import Callable
from datetime import UTC, datetime

from payment_project.domain.models import (
    BetaPrior,
    PaymentGateway,
    PaymentOutcome,
    PgScoreDetail,
    PgStatsSnapshot,
    RouterConfig,
    RoutingContext,
    RoutingDecision,
)
from payment_project.domain.ports.feature_store import (
    BatchCorridorPort,
    DowntimeFlagPort,
    PgStateStore,
)
from payment_project.domain.routing.circuit_breaker import evaluate_corridor_breaker

_BANK_CODE_TO_CANONICAL_PREFIX: dict[str, str] = {
    "AIRTEL": "airtel payments bank",
    "AIR": "airtel payments bank",
    "AU": "au small finance bank",
    "AXB": "axis bank",
    "AXIS": "axis bank",
    "BOB": "bank of baroda",
    "BOI": "bank of india",
    "BOM": "bank of maharashtra",
    "CANARA": "canara bank",
    "CNB": "canara bank",
    "CBI": "central bank of india",
    "DBS": "dbs bank india",
    "EQUITAS": "equitas small finance bank",
    "FED": "federal bank",
    "FEDERAL": "federal bank",
    "HDF": "hdfc bank",
    "HDFC": "hdfc bank",
    "HSBC": "hsbc",
    "ICI": "icici bank",
    "ICICI": "icici bank",
    "IDB": "idbi bank",
    "IDBI": "idbi bank",
    "IDF": "idfc",
    "IDFC": "idfc",
    "INB": "indian bank",
    "INDIAN": "indian bank",
    "INDUS": "indusind bank",
    "INDUSIND": "indusind bank",
    "IOB": "indian overseas bank",
    "IPPB": "india post payments bank",
    "JIO": "jio payments bank",
    "KKB": "kotak mahindra bank",
    "KOTAK": "kotak mahindra bank",
    "NSDL": "nsdl payments bank",
    "PAYTM": "paytm payments bank",
    "PNB": "punjab national bank",
    "RBL": "rbl bank",
    "SBI": "state bank of india",
    "UCO": "uco bank",
    "UBI": "union bank of india",
    "UOB": "union bank of india",
    "UNITY": "unity small finance bank",
    "YES": "yes bank",
}


class NpciPriorStore:
    """In-memory lookup of NPCI recency-weighted bank/PSP Beta priors."""

    def __init__(
        self,
        bank_priors: dict[str, BetaPrior],
        ecosystem_default: BetaPrior,
        code_aliases: dict[str, str] | None = None,
    ) -> None:
        self._bank_priors = {k.lower(): v for k, v in bank_priors.items()}
        self._ecosystem_default = ecosystem_default
        self._code_aliases = {k.upper(): v.lower() for k, v in (code_aliases or {}).items()}

    @property
    def ecosystem_default(self) -> BetaPrior:
        """Return volume-weighted ecosystem fallback prior."""
        return self._ecosystem_default

    @property
    def bank_count(self) -> int:
        """Return number of calibrated bank/PSP priors."""
        return len(self._bank_priors)

    def get_prior(self, issuer_bank_code: str) -> BetaPrior:
        """Resolve an issuer bank code or canonical name to its NPCI Beta prior."""
        raw = " ".join(issuer_bank_code.split()).strip()
        if not raw:
            return self._ecosystem_default

        lower = raw.lower()
        if lower in self._bank_priors:
            return self._bank_priors[lower]

        upper = raw.upper()
        alias_target = self._code_aliases.get(upper)
        if alias_target and alias_target in self._bank_priors:
            return self._bank_priors[alias_target]

        prefix = _BANK_CODE_TO_CANONICAL_PREFIX.get(upper, lower)
        for name, prior in self._bank_priors.items():
            if name == prefix or name.startswith(prefix):
                return prior

        return self._ecosystem_default


class SmartGatewayRouter:
    """Contextual Thompson Sampling router guarded by multi-signal PG circuit breakers."""

    def __init__(
        self,
        prior_store: NpciPriorStore,
        state_store: PgStateStore,
        *,
        downtime_store: DowntimeFlagPort | None = None,
        config: RouterConfig | None = None,
        seed: int | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._priors = prior_store
        self._store = state_store
        self._downtime_store = downtime_store
        self._config = config or RouterConfig()
        self._rng = random.Random(seed)  # nosec B311
        self._clock = clock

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
        ts_now = self._clock() if now_ts is None else now_ts
        prior = self._priors.get_prior(context.issuer_bank_code)
        unique_pgs = tuple(dict.fromkeys(context.candidate_pgs))

        details: list[PgScoreDetail] = []
        closed_details: list[PgScoreDetail] = []
        half_open_details: list[PgScoreDetail] = []
        tripped_pgs: list[PaymentGateway] = []
        any_degraded = False

        ts_dt = datetime.fromtimestamp(ts_now, tz=UTC)
        dt_obj: object = self._downtime_store
        store_obj: object = self._store
        same_downtime_backend = dt_obj is None or dt_obj is store_obj
        include_downtime = dt_obj is store_obj
        batch_data = (
            self._store.get_corridor_batch(
                unique_pgs,
                context.payment_rail,
                context.issuer_bank_code,
                prior,
                include_downtime=include_downtime,
                now_ts=ts_now,
            )
            if same_downtime_backend and isinstance(self._store, BatchCorridorPort)
            else None
        )

        for pg in unique_pgs:
            if batch_data is not None:
                snap, downtime_active = batch_data[pg]
            else:
                snap = self._store.get_snapshot(
                    pg, context.payment_rail, context.issuer_bank_code, prior, now_ts=ts_now
                )
                downtime_active = (
                    self._downtime_store.is_bank_downtime_active(
                        pg,
                        context.payment_rail,
                        context.issuer_bank_code,
                        now=ts_dt,
                    )
                    if self._downtime_store is not None
                    else False
                )
            if snap.degraded:
                any_degraded = True
            status = evaluate_corridor_breaker(
                snap.cusum,
                now_ts=ts_now,
                downtime_active=downtime_active,
            )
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
            degraded=any_degraded,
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
        ts_now = self._clock() if now_ts is None else now_ts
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
