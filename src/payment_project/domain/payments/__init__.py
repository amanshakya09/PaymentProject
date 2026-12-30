"""Domain Payment State (SRP): Exports explicit transition matrix, FSM, and rescue paths."""

from payment_project.domain.payments.state_machine import (
    ALLOWED_TRANSITIONS,
    STATE_RANKS,
    attempt_payment_transition,
    recommend_failure_rescue,
)

__all__ = [
    "ALLOWED_TRANSITIONS",
    "STATE_RANKS",
    "attempt_payment_transition",
    "recommend_failure_rescue",
]
