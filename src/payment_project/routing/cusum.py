"""TD-only CUSUM sequential circuit breaker for payment gateway/bank health."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

PaymentOutcome = Literal["OK", "BD", "TD"]
BreakerStatus = Literal["CLOSED", "OPEN", "HALF_OPEN"]


class CusumConfig(BaseModel):
    """Tuning parameters for the TD-only CUSUM circuit breaker."""

    model_config = ConfigDict(frozen=True)

    slack: float = Field(default=0.04, gt=0.0, lt=0.5)
    threshold_h: float = Field(default=3.5, gt=0.0)
    cooldown_seconds: float = Field(default=60.0, ge=0.0)
    half_open_successes_to_close: int = Field(default=3, ge=1)
    half_open_probe_prob: float = Field(default=0.05, ge=0.0, le=1.0)


class CusumState(BaseModel):
    """Serializable per-(PG, rail, bank) CUSUM breaker state matching Redis hash fields."""

    model_config = ConfigDict(frozen=True)

    mu_0: float = Field(ge=0.0, le=1.0)
    s_pos: float = Field(default=0.0, ge=0.0)
    tripped: bool = False
    cooldown_until: float = Field(default=0.0, ge=0.0)
    half_open_ok_streak: int = Field(default=0, ge=0)


def breaker_status(state: CusumState, *, now_ts: float) -> BreakerStatus:
    """Return CLOSED, OPEN, or HALF_OPEN depending on tripped flag and cooldown expiry."""
    if not state.tripped:
        return "CLOSED"
    if now_ts < state.cooldown_until:
        return "OPEN"
    return "HALF_OPEN"


def update_cusum_state(
    state: CusumState,
    outcome: PaymentOutcome,
    *,
    now_ts: float,
    config: CusumConfig | None = None,
) -> CusumState:
    """Advance CUSUM state on OK/TD outcomes while strictly ignoring customer BD declines."""
    cfg = config or CusumConfig()

    # Business Declines (wrong PIN, low funds, limit exceeded) must never trip PG breakers.
    if outcome == "BD":
        return state

    status = breaker_status(state, now_ts=now_ts)
    if status == "HALF_OPEN":
        if outcome == "OK":
            next_streak = state.half_open_ok_streak + 1
            if next_streak >= cfg.half_open_successes_to_close:
                return CusumState(
                    mu_0=state.mu_0,
                    s_pos=0.0,
                    tripped=False,
                    cooldown_until=0.0,
                    half_open_ok_streak=0,
                )
            return CusumState(
                mu_0=state.mu_0,
                s_pos=state.s_pos,
                tripped=True,
                cooldown_until=state.cooldown_until,
                half_open_ok_streak=next_streak,
            )
        # Technical decline during half-open probe immediately re-opens cooldown.
        return CusumState(
            mu_0=state.mu_0,
            s_pos=cfg.threshold_h,
            tripped=True,
            cooldown_until=now_ts + cfg.cooldown_seconds,
            half_open_ok_streak=0,
        )

    if status == "OPEN":
        if outcome == "TD":
            return CusumState(
                mu_0=state.mu_0,
                s_pos=cfg.threshold_h,
                tripped=True,
                cooldown_until=max(state.cooldown_until, now_ts + cfg.cooldown_seconds),
                half_open_ok_streak=0,
            )
        return state

    # CLOSED state: standard one-sided upper Bernoulli CUSUM step.
    x = 1.0 if outcome == "TD" else 0.0
    reference_rate = min(state.mu_0 + cfg.slack, 0.95)
    next_s = max(0.0, state.s_pos + (x - reference_rate))
    if next_s >= cfg.threshold_h:
        return CusumState(
            mu_0=state.mu_0,
            s_pos=cfg.threshold_h,
            tripped=True,
            cooldown_until=now_ts + cfg.cooldown_seconds,
            half_open_ok_streak=0,
        )
    return CusumState(
        mu_0=state.mu_0,
        s_pos=next_s,
        tripped=False,
        cooldown_until=0.0,
        half_open_ok_streak=0,
    )
