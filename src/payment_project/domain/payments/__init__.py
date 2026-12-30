"""Domain Payment State (SRP): Exports monotonic payment FSM and failure-rescue policies."""

from payment_project.domain.payments.state_machine import (
    STATE_RANKS,
    attempt_payment_transition,
    recommend_failure_rescue,
)

__all__ = ["STATE_RANKS", "attempt_payment_transition", "recommend_failure_rescue"]
