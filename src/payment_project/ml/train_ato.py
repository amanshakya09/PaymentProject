"""Offline Trainer + SRP: Trains PaySim LightGBM ATO model, calibrates FPR, and exports ONNX."""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from pathlib import Path

import duckdb
import lightgbm as lgb
import numpy as np
from numpy.typing import NDArray
from onnxmltools import convert_lightgbm
from onnxmltools.convert.common.data_types import FloatTensorType
from pydantic import BaseModel, ConfigDict

from payment_project.adapters.ml.onnx_inference import AtoOnnxScorer
from payment_project.domain.evaluation import (
    calibrate_threshold_at_fpr,
    evaluate_at_threshold,
)
from payment_project.domain.fraud.ato_policy import ATO_MODEL_FEATURES
from payment_project.domain.models import AtoModelMetadata, FraudEvalMetrics

# Static SQL query avoiding any string interpolation (clean bandit B608).
_LOAD_ELIGIBLE_PAYSIM_SQL = """
SELECT
    step::INTEGER AS step,
    hour_of_day::DOUBLE AS hour_of_day,
    CASE WHEN tx_type = 'TRANSFER' THEN 1.0 ELSE 0.0 END AS is_transfer,
    CASE WHEN tx_type = 'CASH_OUT' THEN 1.0 ELSE 0.0 END AS is_cash_out,
    amount::DOUBLE AS amount,
    log1p_amount::DOUBLE AS log1p_amount,
    CASE WHEN is_zero_amount THEN 1.0 ELSE 0.0 END AS is_zero_amount,
    orig_tx_cnt_1h::DOUBLE AS orig_tx_cnt_1h,
    orig_tx_cnt_6h::DOUBLE AS orig_tx_cnt_6h,
    orig_tx_cnt_24h::DOUBLE AS orig_tx_cnt_24h,
    orig_amt_sum_1h::DOUBLE AS orig_amt_sum_1h,
    orig_amt_sum_24h::DOUBLE AS orig_amt_sum_24h,
    orig_amt_to_mean_ratio_24h::DOUBLE AS orig_amt_to_mean_ratio_24h,
    orig_unique_dest_24h::DOUBLE AS orig_unique_dest_24h,
    orig_sec_since_prev_tx::DOUBLE AS orig_sec_since_prev_tx,
    dest_tx_cnt_24h::DOUBLE AS dest_tx_cnt_24h,
    dest_tx_cnt_all::DOUBLE AS dest_tx_cnt_all,
    dest_amt_sum_24h::DOUBLE AS dest_amt_sum_24h,
    dest_unique_orig_24h::DOUBLE AS dest_unique_orig_24h,
    dest_cashout_ratio_6h::DOUBLE AS dest_cashout_ratio_6h,
    dest_sec_since_prev_tx::DOUBLE AS dest_sec_since_prev_tx,
    is_fraud::INTEGER AS is_fraud
FROM paysim_features_src
WHERE is_fraud_eligible_type = TRUE
ORDER BY step
"""


class AtoTrainResult(BaseModel):
    """Training summary, ONNX parity verification, and val/test fraud metrics."""

    model_config = ConfigDict(frozen=True)

    model_version: str
    onnx_path: str
    metadata_path: str
    train_rows: int
    train_frauds: int
    val_metrics: FraudEvalMetrics
    test_metrics: FraudEvalMetrics
    step_up_threshold: float
    block_threshold: float
    onnx_max_abs_diff: float
    top_features: tuple[tuple[str, int], ...]


def _load_eligible_arrays(
    parquet_path: Path,
) -> tuple[NDArray[np.int32], NDArray[np.float32], NDArray[np.int32]]:
    """Load TRANSFER + CASH_OUT feature tensors and targets directly from DuckDB into NumPy."""
    conn = duckdb.connect(":memory:")
    try:
        conn.register("paysim_features_src", conn.read_parquet(str(parquet_path)))
        cols = conn.execute(_LOAD_ELIGIBLE_PAYSIM_SQL).fetchnumpy()
    finally:
        conn.close()

    steps = np.asarray(cols["step"], dtype=np.int32)
    y = np.asarray(cols["is_fraud"], dtype=np.int32)
    feature_matrix = np.column_stack(
        [np.asarray(cols[name], dtype=np.float32) for name in ATO_MODEL_FEATURES]
    ).astype(np.float32)
    return steps, feature_matrix, y


def _resolve_chronological_cutoffs(
    steps: NDArray[np.int32],
    train_max_step: int | None,
    val_max_step: int | None,
) -> tuple[int, int]:
    """Resolve chronological step boundaries (default 375/525 on PaySim, or 70/85 quantiles)."""
    if train_max_step is not None and val_max_step is not None:
        if train_max_step >= val_max_step:
            raise ValueError("train_max_step must be strictly less than val_max_step.")
        return train_max_step, val_max_step

    max_step = int(np.max(steps))
    if max_step >= 700:
        return 375, 525

    t_cut = int(np.quantile(steps, 0.70))
    v_cut = int(np.quantile(steps, 0.85))
    if v_cut <= t_cut:
        unique_steps = np.unique(steps)
        if len(unique_steps) < 3:
            raise ValueError("Need at least 3 distinct step values for chronological splitting.")
        t_cut = int(unique_steps[max(0, int(0.6 * len(unique_steps)) - 1)])
        v_cut = int(unique_steps[max(1, int(0.8 * len(unique_steps)) - 1)])
    return t_cut, v_cut


def train_ato_model(
    features_parquet_path: Path,
    onnx_output_path: Path,
    *,
    model_version: str = "ato_lgbm_v1",
    train_max_step: int | None = None,
    val_max_step: int | None = None,
    n_estimators: int = 400,
    learning_rate: float = 0.05,
    num_leaves: int = 31,
    reg_lambda: float = 10.0,
    max_pos_weight: float = 3.0,
    random_state: int = 42,
) -> AtoTrainResult:
    """Train LightGBM ATO model on PaySim, calibrate @ 0.1% FPR, and export to ONNX."""
    steps, x_all, y_all = _load_eligible_arrays(features_parquet_path)
    t_cut, v_cut = _resolve_chronological_cutoffs(steps, train_max_step, val_max_step)

    train_mask = steps <= t_cut
    val_mask = (steps > t_cut) & (steps <= v_cut)
    test_mask = steps > v_cut

    x_train, y_train = x_all[train_mask], y_all[train_mask]
    x_val, y_val = x_all[val_mask], y_all[val_mask]
    x_test, y_test = x_all[test_mask], y_all[test_mask]

    if len(x_train) == 0 or len(x_val) == 0 or len(x_test) == 0:
        raise ValueError(
            f"Empty chronological split: train={len(x_train)}, val={len(x_val)}, test={len(x_test)}"
        )

    pos_train = int(np.sum(y_train == 1))
    neg_train = int(np.sum(y_train == 0))
    if pos_train == 0 or int(np.sum(y_val == 1)) == 0 or int(np.sum(y_test == 1)) == 0:
        raise ValueError("Each split (train, val, test) must contain at least one positive fraud.")

    # Moderate weight + L2 regularization prevent extreme logits that saturate float32 ONNX outputs.
    pos_weight = min(max_pos_weight, max(1.0, math_sqrt_ratio(neg_train, pos_train)))
    clf = lgb.LGBMClassifier(
        objective="binary",
        n_estimators=n_estimators,
        learning_rate=learning_rate,
        num_leaves=num_leaves,
        min_child_samples=max(1, min(100, len(x_train) // 50)),
        reg_lambda=reg_lambda,
        subsample=0.8,
        subsample_freq=1,
        colsample_bytree=0.8,
        scale_pos_weight=pos_weight,
        random_state=random_state,
        n_jobs=-1,
        verbose=-1,
    )
    clf.fit(
        x_train,
        y_train,
        eval_X=x_val,
        eval_y=y_val,
        eval_metric="average_precision",
        callbacks=[lgb.early_stopping(stopping_rounds=40, verbose=False)],
    )

    val_scores_lgb = np.asarray(clf.predict_proba(x_val), dtype=np.float64)[:, 1]

    onnx_output_path.parent.mkdir(parents=True, exist_ok=True)
    onnx_model = convert_lightgbm(
        clf,
        initial_types=[("float_input", FloatTensorType([None, len(ATO_MODEL_FEATURES)]))],
        zipmap=False,
    )
    onnx_output_path.write_bytes(onnx_model.SerializeToString())

    # Evaluate parity and calibrate thresholds directly on exported float32 ONNX probabilities.
    probe_meta = AtoModelMetadata(
        model_version=model_version,
        feature_names=ATO_MODEL_FEATURES,
        block_threshold=0.9,
        step_up_threshold=0.5,
    )
    scorer = AtoOnnxScorer(onnx_output_path, probe_meta)
    val_scores_onnx = scorer.predict_batch(x_val)
    test_scores_onnx = scorer.predict_batch(x_test)

    max_abs_diff = float(np.max(np.abs(val_scores_lgb - val_scores_onnx)))
    if max_abs_diff > 1e-4:
        raise RuntimeError(f"ONNX export parity check failed: max_abs_diff={max_abs_diff}")

    # Calibrate BLOCK threshold at strict 0.1% FPR and STEP_UP_RBA threshold at 0.5% FPR.
    block_threshold = min(
        1.0,
        max(0.0, calibrate_threshold_at_fpr(y_val, val_scores_onnx, target_fpr=0.001)),
    )
    step_up_threshold = min(
        block_threshold,
        max(0.0, calibrate_threshold_at_fpr(y_val, val_scores_onnx, target_fpr=0.005)),
    )

    metadata = AtoModelMetadata(
        model_version=model_version,
        feature_names=ATO_MODEL_FEATURES,
        block_threshold=block_threshold,
        step_up_threshold=step_up_threshold,
    )
    metadata_path = onnx_output_path.with_suffix(".meta.json")
    metadata_path.write_text(metadata.model_dump_json(indent=2) + "\n", encoding="utf-8")

    val_metrics = evaluate_at_threshold(
        y_val, val_scores_onnx, threshold=block_threshold, target_fpr=0.001
    )
    test_metrics = evaluate_at_threshold(
        y_test, test_scores_onnx, threshold=block_threshold, target_fpr=0.001
    )

    importances = [int(v) for v in clf.feature_importances_]
    ranked_features = tuple(
        sorted(
            zip(ATO_MODEL_FEATURES, importances, strict=True),
            key=lambda item: item[1],
            reverse=True,
        )[:10]
    )

    return AtoTrainResult(
        model_version=model_version,
        onnx_path=onnx_output_path.as_posix(),
        metadata_path=metadata_path.as_posix(),
        train_rows=len(x_train),
        train_frauds=pos_train,
        val_metrics=val_metrics,
        test_metrics=test_metrics,
        step_up_threshold=round(step_up_threshold, 8),
        block_threshold=round(block_threshold, 8),
        onnx_max_abs_diff=max_abs_diff,
        top_features=ranked_features,
    )


def math_sqrt_ratio(neg: int, pos: int) -> float:
    """Compute square-root class imbalance dampener sqrt(neg / pos)."""
    return float(np.sqrt(float(neg) / float(max(pos, 1))))


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for offline PaySim ATO training."""
    parser = argparse.ArgumentParser(description="Train PaySim ATO LightGBM model -> ONNX.")
    parser.add_argument(
        "--features-parquet",
        type=Path,
        default=Path("data/processed/paysim_features.parquet"),
        help="Path to cleaned PaySim Parquet features.",
    )
    parser.add_argument(
        "--onnx-output",
        type=Path,
        default=Path("data/processed/models/ato_lgbm_v1.onnx"),
        help="Destination ONNX model path.",
    )
    parser.add_argument("--model-version", type=str, default="ato_lgbm_v1")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> None:
    """CLI entrypoint for PaySim ATO training and ONNX export."""
    args = _parse_args(argv)
    res = train_ato_model(
        args.features_parquet,
        args.onnx_output,
        model_version=args.model_version,
    )
    print(json.dumps(res.model_dump(), indent=2))


if __name__ == "__main__":
    main()
