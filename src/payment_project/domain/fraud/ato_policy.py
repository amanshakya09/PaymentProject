"""Strategy + DIP + SRP: 3-layer UPI ATO policy combining deterministic rules and AtoScorerPort."""

from __future__ import annotations

import math

import numpy as np
from numpy.typing import NDArray

from payment_project.domain.models import (
    AtoDecision,
    AtoPolicyAction,
    AtoRuleConfig,
    AtoVelocitySignals,
)
from payment_project.domain.ports.inference import AtoScorerPort

# Exact feature contract shared between offline LightGBM training and ONNX serving.
ATO_MODEL_FEATURES: tuple[str, ...] = (
    "hour_of_day",
    "is_transfer",
    "is_cash_out",
    "amount",
    "log1p_amount",
    "is_zero_amount",
    "orig_tx_cnt_1h",
    "orig_tx_cnt_6h",
    "orig_tx_cnt_24h",
    "orig_amt_sum_1h",
    "orig_amt_sum_24h",
    "orig_amt_to_mean_ratio_24h",
    "orig_unique_dest_24h",
    "orig_sec_since_prev_tx",
    "dest_tx_cnt_24h",
    "dest_tx_cnt_all",
    "dest_amt_sum_24h",
    "dest_unique_orig_24h",
    "dest_cashout_ratio_6h",
    "dest_sec_since_prev_tx",
)


def signals_to_feature_vector(signals: AtoVelocitySignals) -> NDArray[np.float32]:
    """Convert non-custodial signals into a single (1, 20) float32 inference tensor."""
    amount = float(signals.amount_inr)
    is_zero = 1.0 if amount == 0.0 else 0.0
    nan = float("nan")
    values: list[float] = [
        float(signals.hour_of_day),
        1.0 if signals.tx_type == "TRANSFER" else 0.0,
        1.0 if signals.tx_type == "CASH_OUT" else 0.0,
        amount,
        math.log1p(max(amount, 0.0)),
        is_zero,
        float(signals.orig_tx_cnt_1h),
        float(signals.orig_tx_cnt_6h),
        float(signals.orig_tx_cnt_24h),
        float(signals.orig_amt_sum_1h),
        float(signals.orig_amt_sum_24h),
        nan if signals.orig_amt_to_mean_ratio_24h is None else signals.orig_amt_to_mean_ratio_24h,
        float(signals.orig_unique_dest_24h),
        nan if signals.orig_sec_since_prev_tx is None else float(signals.orig_sec_since_prev_tx),
        float(signals.dest_tx_cnt_24h),
        float(signals.dest_tx_cnt_all),
        float(signals.dest_amt_sum_24h),
        float(signals.dest_unique_orig_24h),
        nan if signals.dest_cashout_ratio_6h is None else float(signals.dest_cashout_ratio_6h),
        nan if signals.dest_sec_since_prev_tx is None else float(signals.dest_sec_since_prev_tx),
    ]
    return np.asarray([values], dtype=np.float32)


class AtoGuard:
    """Three-layer UPI ATO defense combining deterministic rules and AtoScorerPort."""

    def __init__(
        self,
        scorer: AtoScorerPort | None = None,
        *,
        rule_config: AtoRuleConfig | None = None,
    ) -> None:
        self._scorer = scorer
        self._rules = rule_config or AtoRuleConfig()

    def _evaluate_layer1_rules(
        self, signals: AtoVelocitySignals
    ) -> tuple[bool, bool, tuple[str, ...]]:
        """Evaluate deterministic velocity & device/IP link rules."""
        hits: list[str] = []
        hard_block = False
        step_up = False

        if signals.device_tx_cnt_10m >= self._rules.device_tx_10m_block:
            hits.append("DEVICE_BURST_10M_BLOCK")
            hard_block = True
        elif signals.device_tx_cnt_10m >= self._rules.device_tx_10m_rba:
            hits.append("DEVICE_BURST_10M_RBA")
            step_up = True

        if signals.device_unique_accts_24h >= self._rules.device_unique_accts_24h_block:
            hits.append("SHARED_DEVICE_MULTI_ACCT_BLOCK")
            hard_block = True
        elif signals.device_unique_accts_24h >= self._rules.device_unique_accts_24h_rba:
            hits.append("SHARED_DEVICE_MULTI_ACCT_RBA")
            step_up = True

        if signals.acct_unique_dests_1h >= self._rules.acct_unique_dests_1h_block:
            hits.append("MULE_DEST_FANOUT_1H_BLOCK")
            hard_block = True
        elif signals.acct_unique_dests_1h >= self._rules.acct_unique_dests_1h_rba:
            hits.append("MULE_DEST_FANOUT_1H_RBA")
            step_up = True

        if signals.ip_subnet_tx_10m >= self._rules.ip_subnet_tx_10m_rba:
            hits.append("IP_SUBNET_BURST_10M_RBA")
            step_up = True

        if signals.orig_tx_cnt_1h >= self._rules.acct_tx_1h_rba:
            hits.append("ACCOUNT_VELOCITY_1H_RBA")
            step_up = True

        if signals.amount_inr == 0.0 and signals.tx_type in {"TRANSFER", "CASH_OUT"}:
            hits.append("ZERO_AMOUNT_ELIGIBLE_RBA")
            step_up = True

        return hard_block, step_up, tuple(hits)

    def evaluate(self, signals: AtoVelocitySignals) -> AtoDecision:
        """Run Layer 1 rules -> Layer 2 ML scorer -> Layer 3 tiered policy output."""
        hard_block, rule_rba, hits = self._evaluate_layer1_rules(signals)

        risk_score: float | None = None
        degraded = False
        model_version = "rules_only_degraded"
        model_block = False
        model_rba = False

        if self._scorer is not None:
            model_version = self._scorer.metadata.model_version
            try:
                raw_score = self._scorer.predict_one(signals)
                risk_score = round(raw_score, 6)
                if raw_score >= self._scorer.metadata.block_threshold:
                    model_block = True
                elif raw_score >= self._scorer.metadata.step_up_threshold:
                    model_rba = True
            except Exception:
                degraded = True
        else:
            degraded = True

        if hard_block or model_block:
            action: AtoPolicyAction = "BLOCK"
        elif rule_rba or model_rba:
            action = "STEP_UP_RBA"
        elif (
            degraded
            and signals.tx_type in {"TRANSFER", "CASH_OUT"}
            and round(signals.amount_inr * 100.0) >= self._rules.degraded_high_amount_paise
        ):
            action = "STEP_UP_RBA"
            hits = (*hits, "DEGRADED_HIGH_VALUE_STEP_UP")
        else:
            action = "ALLOW"

        return AtoDecision(
            action=action,
            risk_score=risk_score,
            rule_hits=hits,
            model_version=model_version,
            degraded=degraded,
        )
