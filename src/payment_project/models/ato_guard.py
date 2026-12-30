"""3-layer UPI ATO Fraud Guardrail: Redis velocity rules, ONNX scorer, and RBA policy."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Literal

import numpy as np
import onnxruntime as ort
from numpy.typing import NDArray
from pydantic import BaseModel, ConfigDict, Field

AtoPolicyAction = Literal["ALLOW", "STEP_UP_RBA", "BLOCK"]
PaySimTxType = Literal["TRANSFER", "CASH_OUT", "PAYMENT", "CASH_IN", "DEBIT"]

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


class AtoRuleConfig(BaseModel):
    """Thresholds for Layer 1 deterministic Redis velocity & entity-link guardrails."""

    model_config = ConfigDict(frozen=True)

    device_tx_10m_rba: int = Field(default=5, ge=1)
    device_tx_10m_block: int = Field(default=10, ge=1)
    device_unique_accts_24h_rba: int = Field(default=3, ge=1)
    device_unique_accts_24h_block: int = Field(default=5, ge=1)
    ip_subnet_tx_10m_rba: int = Field(default=15, ge=1)
    acct_unique_dests_1h_rba: int = Field(default=4, ge=1)
    acct_unique_dests_1h_block: int = Field(default=8, ge=1)
    acct_tx_1h_rba: int = Field(default=6, ge=1)
    degraded_high_amount_paise: int = Field(default=2_000_000, ge=0)


class AtoVelocitySignals(BaseModel):
    """Non-custodial transaction & Redis sliding-window signals for one UPI evaluation."""

    model_config = ConfigDict(frozen=True)

    hour_of_day: int = Field(ge=0, le=23)
    tx_type: PaySimTxType = "TRANSFER"
    amount_inr: float = Field(ge=0.0)
    orig_tx_cnt_1h: int = Field(default=0, ge=0)
    orig_tx_cnt_6h: int = Field(default=0, ge=0)
    orig_tx_cnt_24h: int = Field(default=0, ge=0)
    orig_amt_sum_1h: float = Field(default=0.0, ge=0.0)
    orig_amt_sum_24h: float = Field(default=0.0, ge=0.0)
    orig_amt_to_mean_ratio_24h: float | None = Field(default=None, ge=0.0)
    orig_unique_dest_24h: int = Field(default=0, ge=0)
    orig_sec_since_prev_tx: int | None = Field(default=None, ge=0)
    dest_tx_cnt_24h: int = Field(default=0, ge=0)
    dest_tx_cnt_all: int = Field(default=0, ge=0)
    dest_amt_sum_24h: float = Field(default=0.0, ge=0.0)
    dest_unique_orig_24h: int = Field(default=0, ge=0)
    dest_cashout_ratio_6h: float | None = Field(default=None, ge=0.0, le=1.0)
    dest_sec_since_prev_tx: int | None = Field(default=None, ge=0)

    # Layer 1 online Redis device/IP/fan-out signals (never fabricated from PaySim).
    device_tx_cnt_10m: int = Field(default=0, ge=0)
    device_unique_accts_24h: int = Field(default=0, ge=0)
    ip_subnet_tx_10m: int = Field(default=0, ge=0)
    acct_unique_dests_1h: int = Field(default=0, ge=0)


class AtoDecision(BaseModel):
    """Pillar 2 output combining deterministic Layer 1 rules and Layer 2 ONNX risk score."""

    model_config = ConfigDict(frozen=True)

    action: AtoPolicyAction
    risk_score: float | None
    rule_hits: tuple[str, ...]
    model_version: str
    degraded: bool = False


class AtoModelMetadata(BaseModel):
    """Calibration and schema contract metadata saved alongside the ONNX model."""

    model_config = ConfigDict(frozen=True)

    model_version: str
    feature_names: tuple[str, ...]
    block_threshold: float = Field(ge=0.0, le=1.0)
    step_up_threshold: float = Field(ge=0.0, le=1.0)


def signals_to_feature_vector(signals: AtoVelocitySignals) -> NDArray[np.float32]:
    """Convert non-custodial signals into a single (1, 20) float32 ONNX tensor."""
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


class AtoOnnxScorer:
    """Low-latency CPU ONNX Runtime scorer for PaySim-trained ATO LightGBM models."""

    def __init__(self, onnx_path: Path, metadata: AtoModelMetadata) -> None:
        if metadata.feature_names != ATO_MODEL_FEATURES:
            raise ValueError(
                "ONNX metadata feature_names mismatch against ATO_MODEL_FEATURES contract."
            )
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 1
        opts.inter_op_num_threads = 1
        opts.log_severity_level = 3
        self._session = ort.InferenceSession(
            str(onnx_path),
            sess_options=opts,
            providers=["CPUExecutionProvider"],
        )
        self._input_name = str(self._session.get_inputs()[0].name)
        outputs = self._session.get_outputs()
        self._prob_output_name = str(outputs[1].name if len(outputs) > 1 else outputs[0].name)
        self._metadata = metadata

    @classmethod
    def from_model_dir(
        cls,
        onnx_path: Path,
        metadata_path: Path | None = None,
    ) -> AtoOnnxScorer:
        """Load ONNX session and its companion JSON metadata sidecar."""
        meta_file = metadata_path or onnx_path.with_suffix(".meta.json")
        raw = json.loads(meta_file.read_text(encoding="utf-8"))
        metadata = AtoModelMetadata.model_validate(raw)
        return cls(onnx_path, metadata)

    @property
    def metadata(self) -> AtoModelMetadata:
        """Return validated ONNX model metadata."""
        return self._metadata

    def predict_batch(self, features: NDArray[np.float32]) -> NDArray[np.float64]:
        """Score a (N, 20) float32 batch and return positive fraud probabilities."""
        arr = np.asarray(features, dtype=np.float32)
        if arr.ndim != 2 or arr.shape[1] != len(ATO_MODEL_FEATURES):
            raise ValueError(
                f"Expected shape (N, {len(ATO_MODEL_FEATURES)}), got {tuple(arr.shape)}."
            )
        raw_out = self._session.run([self._prob_output_name], {self._input_name: arr})[0]
        probs = np.asarray(raw_out, dtype=np.float64)
        if probs.ndim == 2 and probs.shape[1] >= 2:
            return probs[:, 1]
        return probs.reshape(-1)

    def predict_one(self, signals: AtoVelocitySignals) -> float:
        """Score one request tensor in <1ms."""
        return float(self.predict_batch(signals_to_feature_vector(signals))[0])


class AtoGuard:
    """Three-layer UPI ATO defense combining deterministic rules and ONNX scoring."""

    def __init__(
        self,
        scorer: AtoOnnxScorer | None = None,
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
        """Run Layer 1 rules -> Layer 2 ONNX model -> Layer 3 tiered policy output."""
        hard_block, rule_rba, hits = self._evaluate_layer1_rules(signals)

        risk_score: float | None = None
        degraded = False
        model_version = "rules_only_degraded"
        model_block = False
        model_rba = False

        if self._scorer is not None:
            model_version = self._scorer.metadata.model_version
            try:
                risk_score = round(self._scorer.predict_one(signals), 6)
                if risk_score >= self._scorer.metadata.block_threshold:
                    model_block = True
                elif risk_score >= self._scorer.metadata.step_up_threshold:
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
