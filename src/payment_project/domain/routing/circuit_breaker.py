"""Multi-Signal Circuit Breaker (SRP): Combines active BankDowntimeEvent flags with CUSUM."""

from __future__ import annotations

from datetime import datetime

from payment_project.domain.models import BankDowntimeEvent, BreakerStatus, CusumState
from payment_project.domain.routing.cusum import breaker_status


def is_downtime_event_active(event: BankDowntimeEvent, *, now: datetime) -> bool:
    """Return True only when an official downtime notice is ACTIVE in its live window."""
    if event.status != "ACTIVE":
        return False
    if now < event.window_start:
        return False
    return event.window_end is None or now <= event.window_end


def evaluate_corridor_breaker(
    cusum_state: CusumState,
    *,
    now_ts: float,
    downtime_active: bool = False,
) -> BreakerStatus:
    """Combine Signal A (active downtime flag) with Signal B (TD-only CUSUM state)."""
    if downtime_active:
        return "OPEN"
    return breaker_status(cusum_state, now_ts=now_ts)
