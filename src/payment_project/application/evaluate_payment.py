"""Use Case + DIP + SRP: Orchestrates Q1/Q2/Q3 3-lane evaluation behind domain ports."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime
from uuid import uuid4

from payment_project.domain.cod import CodGatekeeper
from payment_project.domain.fraud import AtoGuard
from payment_project.domain.models import (
    AtoDecision,
    AtoVelocitySignals,
    CheckoutEvaluationCommand,
    CheckoutEvaluationResult,
    CodDecision,
    PaymentRail,
    RoutingContext,
    RoutingDecision,
)
from payment_project.domain.ports.persistence import PaymentPersistencePort
from payment_project.domain.routing import SmartGatewayRouter

_LOGGER = logging.getLogger(__name__)


class EvaluatePaymentUseCase:
    """Synchronous 3-lane checkout evaluation orchestrating Q1, Q2, and Q3 domain engines."""

    def __init__(
        self,
        router: SmartGatewayRouter,
        ato_guard: AtoGuard,
        cod_gatekeeper: CodGatekeeper,
        *,
        persistence: PaymentPersistencePort | None = None,
        audit_enqueuer: Callable[[CheckoutEvaluationCommand, CheckoutEvaluationResult], None]
        | None = None,
    ) -> None:
        self._router = router
        self._ato_guard = ato_guard
        self._cod_gatekeeper = cod_gatekeeper
        self._persistence = persistence
        self._audit_enqueuer = audit_enqueuer

    def _light_card_signals(
        self,
        command: CheckoutEvaluationCommand,
        *,
        now_ts: float,
    ) -> AtoVelocitySignals:
        """Construct lightweight velocity/amount context when full UPI signals are absent."""
        hour = datetime.fromtimestamp(now_ts, tz=UTC).hour
        return AtoVelocitySignals(
            hour_of_day=hour,
            tx_type="PAYMENT",
            amount_inr=command.amount_paise / 100.0,
        )

    def persist_evaluation(
        self,
        command: CheckoutEvaluationCommand,
        result: CheckoutEvaluationResult,
    ) -> None:
        """Persist checkout audit trail off the critical path without crashing workers."""
        if self._audit_enqueuer is not None:
            self._audit_enqueuer(command, result)
            return
        if self._persistence is None:
            return
        try:
            self._persistence.record_checkout_evaluation(command, result)
        except Exception as exc:
            _LOGGER.warning("Deferred OLTP checkout persistence failed: %s", exc)

    def evaluate(
        self,
        command: CheckoutEvaluationCommand,
        *,
        now_ts: float | None = None,
        defer_persistence: bool = False,
    ) -> CheckoutEvaluationResult:
        """Execute HLD 3-lane evaluation (COD vs UPI vs Cards/Netbanking) in-process."""
        start_perf = time.perf_counter()
        eval_ts = time.time() if now_ts is None else now_ts

        degraded_flags: list[str] = []
        model_versions: dict[str, str] = {}
        routing_dec: RoutingDecision | None = None
        ato_dec: AtoDecision | None = None

        if command.payment_rail == "COD":
            if command.cod_signals is not None:
                cod_dec = self._cod_gatekeeper.evaluate(command.cod_signals, cod_requested=True)
            else:
                degraded_flags.append("cod_missing_context_allow_fallback")
                cod_dec = CodDecision(
                    action="ALLOW_COD",
                    rto_probability=None,
                    rule_hits=("MISSING_COD_CONTEXT_FALLBACK",),
                    model_version="fallback_no_context",
                    degraded=True,
                )
            model_versions["cod_gatekeeper"] = cod_dec.model_version
            if cod_dec.degraded:
                degraded_flags.append("cod_onnx_degraded")
        else:
            signals = command.ato_signals or self._light_card_signals(command, now_ts=eval_ts)
            ato_dec = self._ato_guard.evaluate(signals)
            model_versions["ato_guard"] = ato_dec.model_version
            if ato_dec.degraded:
                degraded_flags.append("ato_onnx_degraded")

            if ato_dec.action != "BLOCK":
                rail: PaymentRail = command.payment_rail
                r_ctx = RoutingContext(
                    payment_rail=rail,
                    issuer_bank_code=command.issuer_bank_code,
                    amount_paise=command.amount_paise,
                    candidate_pgs=command.candidate_pgs,
                    pincode_prefix=command.pincode_prefix,
                )
                routing_dec = self._router.select_gateway(r_ctx, now_ts=eval_ts)
                model_versions["routing_prior"] = routing_dec.prior_source
                if routing_dec.degraded:
                    degraded_flags.append("redis_sr_fallback")

            if command.allow_cod_option and command.cod_signals is not None:
                cod_dec = self._cod_gatekeeper.evaluate(command.cod_signals, cod_requested=True)
                model_versions["cod_gatekeeper"] = cod_dec.model_version
                if cod_dec.degraded:
                    degraded_flags.append("cod_onnx_degraded")
            else:
                cod_dec = CodDecision(
                    action="NOT_APPLICABLE",
                    rto_probability=None,
                    rule_hits=(),
                    model_version="not_requested",
                    degraded=False,
                )

        latency_ms = round((time.perf_counter() - start_perf) * 1000.0, 4)
        result = CheckoutEvaluationResult(
            decision_id=uuid4(),
            payment_intent_id=uuid4(),
            routing=routing_dec,
            ato_guard=ato_dec,
            cod_gatekeeper=cod_dec,
            model_versions=model_versions,
            degraded_mode_flags=tuple(dict.fromkeys(degraded_flags)),
            latency_ms=latency_ms,
        )

        if not defer_persistence and self._persistence is not None:
            try:
                self._persistence.record_checkout_evaluation(command, result)
            except Exception:
                return result.model_copy(
                    update={
                        "degraded_mode_flags": (
                            *result.degraded_mode_flags,
                            "oltp_audit_degraded",
                        )
                    }
                )
        return result
