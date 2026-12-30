"""Finite State Machine + SRP: Enforces monotonic payment state transitions and rescue paths."""

from __future__ import annotations

from payment_project.domain.models import (
    CanonicalPaymentState,
    PaymentTransitionResult,
    RescueRecommendation,
)

STATE_RANKS: dict[CanonicalPaymentState, int] = {
    "CREATED": 10,
    "ROUTED": 20,
    "PENDING_2FA": 30,
    "AUTHORIZED": 40,
    "FAILED_BD": 50,
    "FAILED_TD": 50,
    "EXPIRED": 50,
    "CAPTURED": 60,
    "REFUNDED": 70,
    "CHARGEBACK_OPEN": 80,
    "CHARGEBACK_WON": 90,
    "CHARGEBACK_LOST": 90,
}

_ALLOWED_PREDECESSORS: dict[CanonicalPaymentState, frozenset[CanonicalPaymentState]] = {
    "CREATED": frozenset(),
    "ROUTED": frozenset({"CREATED"}),
    "PENDING_2FA": frozenset({"CREATED", "ROUTED"}),
    "AUTHORIZED": frozenset({"CREATED", "ROUTED", "PENDING_2FA"}),
    "FAILED_BD": frozenset({"CREATED", "ROUTED", "PENDING_2FA", "AUTHORIZED"}),
    "FAILED_TD": frozenset({"CREATED", "ROUTED", "PENDING_2FA", "AUTHORIZED"}),
    "EXPIRED": frozenset({"CREATED", "ROUTED", "PENDING_2FA", "AUTHORIZED"}),
    "CAPTURED": frozenset(
        {"CREATED", "ROUTED", "PENDING_2FA", "AUTHORIZED", "FAILED_TD", "EXPIRED"}
    ),
    "REFUNDED": frozenset({"CAPTURED"}),
    "CHARGEBACK_OPEN": frozenset({"CAPTURED", "REFUNDED"}),
    "CHARGEBACK_WON": frozenset({"CHARGEBACK_OPEN"}),
    "CHARGEBACK_LOST": frozenset({"CHARGEBACK_OPEN"}),
}


def attempt_payment_transition(
    current_state: CanonicalPaymentState,
    incoming_state: CanonicalPaymentState,
) -> PaymentTransitionResult:
    """Apply monotonic forward state transition, rejecting regressions and invalid jumps."""
    current_rank = STATE_RANKS[current_state]
    incoming_rank = STATE_RANKS[incoming_state]

    if incoming_state == current_state:
        return PaymentTransitionResult(
            applied=False,
            previous_state=current_state,
            new_state=current_state,
            new_rank=current_rank,
            status="NO_OP_DUPLICATE",
            reason="DUPLICATE_TARGET_STATE",
        )

    valid_preds = _ALLOWED_PREDECESSORS[incoming_state]
    if incoming_rank <= current_rank or current_state not in valid_preds:
        return PaymentTransitionResult(
            applied=False,
            previous_state=current_state,
            new_state=current_state,
            new_rank=current_rank,
            status="IGNORED_STALE",
            reason="STALE_OR_INVALID_TRANSITION",
        )

    return PaymentTransitionResult(
        applied=True,
        previous_state=current_state,
        new_state=incoming_state,
        new_rank=incoming_rank,
        status="APPLIED",
        reason="OK",
    )


def recommend_failure_rescue(
    state: CanonicalPaymentState,
    *,
    otp_started: bool,
    has_alternate_pg: bool,
) -> RescueRecommendation:
    """Select one of the 4 HLD shopper rescue paths respecting RBI single-use 2FA rules."""
    if state == "FAILED_BD":
        return RescueRecommendation(
            strategy="BD_USER_PROMPT",
            switch_pg=False,
            verify_first=False,
            require_fresh_2fa=False,
            update_cusum=False,
            user_message="Payment declined by bank/user input; check PIN or balance before retry.",
        )

    if state == "EXPIRED":
        return RescueRecommendation(
            strategy="TIMEOUT_VERIFY_BEFORE_RETRY",
            switch_pg=False,
            verify_first=True,
            require_fresh_2fa=True,
            update_cusum=False,
            user_message="Gateway status uncertain; verify order status before retrying.",
        )

    if state == "FAILED_TD" and has_alternate_pg:
        if otp_started:
            return RescueRecommendation(
                strategy="POST_OTP_ONE_TAP_RETRY",
                switch_pg=True,
                verify_first=False,
                require_fresh_2fa=True,
                update_cusum=True,
                user_message="Bank/PG technical failure; offer 1-tap retry with fresh OTP/PIN.",
            )
        return RescueRecommendation(
            strategy="PRE_OTP_SILENT_FALLBACK",
            switch_pg=True,
            verify_first=False,
            require_fresh_2fa=False,
            update_cusum=True,
            user_message="Pre-2FA technical error; silently switch to next healthy gateway.",
        )

    return RescueRecommendation(
        strategy="NO_RECOVERY_TERMINAL",
        switch_pg=False,
        verify_first=False,
        require_fresh_2fa=False,
        update_cusum=False,
        user_message="No automated gateway rescue available for this state.",
    )
