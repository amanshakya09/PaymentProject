"""Finite State Machine + SRP: Explicit ALLOWED_TRANSITIONS matrix and 4 HLD rescue paths."""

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

# Forward-only transition graph preventing illegal jumps (e.g., FAILED_BD -> REFUNDED/CAPTURED).
ALLOWED_TRANSITIONS: dict[CanonicalPaymentState, frozenset[CanonicalPaymentState]] = {
    "CREATED": frozenset(
        {"ROUTED", "PENDING_2FA", "AUTHORIZED", "FAILED_BD", "FAILED_TD", "EXPIRED", "CAPTURED"}
    ),
    "ROUTED": frozenset(
        {"PENDING_2FA", "AUTHORIZED", "FAILED_BD", "FAILED_TD", "EXPIRED", "CAPTURED"}
    ),
    "PENDING_2FA": frozenset({"AUTHORIZED", "FAILED_BD", "FAILED_TD", "EXPIRED", "CAPTURED"}),
    "AUTHORIZED": frozenset({"FAILED_BD", "FAILED_TD", "EXPIRED", "CAPTURED"}),
    "FAILED_BD": frozenset(),
    "FAILED_TD": frozenset({"CAPTURED"}),  # Allows late RBI/UPI capture reconciliation only.
    "EXPIRED": frozenset({"CAPTURED"}),
    "CAPTURED": frozenset({"REFUNDED", "CHARGEBACK_OPEN"}),
    "REFUNDED": frozenset({"CHARGEBACK_OPEN"}),
    "CHARGEBACK_OPEN": frozenset({"CHARGEBACK_WON", "CHARGEBACK_LOST"}),
    "CHARGEBACK_WON": frozenset(),
    "CHARGEBACK_LOST": frozenset(),
}


def attempt_payment_transition(
    current_state: CanonicalPaymentState,
    incoming_state: CanonicalPaymentState,
) -> PaymentTransitionResult:
    """Enforce ALLOWED_TRANSITIONS and monotonic rank, rejecting regressions and illegal jumps."""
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

    allowed_targets = ALLOWED_TRANSITIONS[current_state]
    if incoming_rank <= current_rank or incoming_state not in allowed_targets:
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
