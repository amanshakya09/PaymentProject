"""Offline Trainer + SRP: Trains COD/RTO LightGBM gatekeeper and exports calibrated ONNX."""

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

from payment_project.adapters.ml.onnx_inference import CodOnnxScorer
from payment_project.domain.cod.cod_policy import (
    CITY_TIER_CODES,
    COD_MODEL_FEATURES,
    COURIER_PARTNER_CODES,
    DEVICE_CODES,
    FULFILLED_BY_CODES,
    PRIMARY_CATEGORY_CODES,
    REGION_CODES,
    SALE_EVENT_CODES,
    encode_category_code,
)
from payment_project.domain.evaluation import (
    calibrate_threshold_at_fpr,
    evaluate_at_threshold,
)
from payment_project.domain.models import CodModelMetadata, FraudEvalMetrics

# Static SQL query avoiding any string interpolation (clean bandit B608).
_LOAD_ELIGIBLE_COD_SQL = """
SELECT
    epoch(order_datetime)::BIGINT AS order_epoch,
    hour(order_datetime)::DOUBLE AS order_hour,
    CASE WHEN isodow(order_datetime) >= 6 THEN 1.0 ELSE 0.0 END AS is_weekend,
    account_tenure_days::DOUBLE AS account_tenure_days,
    CASE WHEN coalesce(is_plus_member, FALSE) THEN 1.0 ELSE 0.0 END AS is_plus_member,
    CASE WHEN coalesce(coupon_used, FALSE) THEN 1.0 ELSE 0.0 END AS coupon_used,
    coalesce(coupon_discount, 0.0)::DOUBLE AS coupon_discount,
    coalesce(shipping_fee, 0.0)::DOUBLE AS shipping_fee,
    coalesce(cod_fee, 0.0)::DOUBLE AS cod_fee,
    items_count::DOUBLE AS items_count,
    order_value::DOUBLE AS order_value,
    ln(1.0 + greatest(order_value::DOUBLE, 0.0)) AS log1p_order_value,
    amount_paid::DOUBLE AS amount_paid,
    coalesce(coupon_discount, 0.0)::DOUBLE / greatest(order_value::DOUBLE, 1.0) AS discount_share,
    unique_categories::DOUBLE AS unique_categories,
    CASE WHEN coalesce(has_size_based_item, FALSE) THEN 1.0 ELSE 0.0 END AS has_size_based_item,
    min_product_rating::DOUBLE AS min_product_rating,
    avg_seller_rating::DOUBLE AS avg_seller_rating,
    CASE WHEN coalesce(has_seller_fulfilled_item, FALSE) THEN 1.0 ELSE 0.0 END
        AS has_seller_fulfilled_item,
    promised_delivery_days_max::DOUBLE AS promised_delivery_days_max,
    city_tier,
    region,
    device,
    fulfilled_by_mode,
    courier_partner_mode,
    primary_category,
    sale_event,
    cust_prior_orders_cnt::DOUBLE AS cust_prior_orders_cnt,
    cust_prior_cod_orders_cnt::DOUBLE AS cust_prior_cod_orders_cnt,
    cust_prior_prepaid_share::DOUBLE AS cust_prior_prepaid_share,
    cust_prior_rto_rate_90d::DOUBLE AS cust_prior_rto_rate_90d,
    cust_prior_return_rate_90d::DOUBLE AS cust_prior_return_rate_90d,
    cust_prior_cancel_rate_90d::DOUBLE AS cust_prior_cancel_rate_90d,
    cust_prior_late_delivery_rate_90d::DOUBLE AS cust_prior_late_delivery_rate_90d,
    city_tier_prior_rto_rate_90d::DOUBLE AS city_tier_prior_rto_rate_90d,
    category_prior_rto_rate_90d::DOUBLE AS category_prior_rto_rate_90d,
    y_rto::INTEGER AS y_rto
FROM cod_orders_src
WHERE is_cod_eligible_for_training = TRUE
ORDER BY order_datetime, order_id
"""

_NUMERIC_COD_SQL_COLS: tuple[str, ...] = (
    "order_hour",
    "is_weekend",
    "account_tenure_days",
    "is_plus_member",
    "coupon_used",
    "coupon_discount",
    "shipping_fee",
    "cod_fee",
    "items_count",
    "order_value",
    "log1p_order_value",
    "amount_paid",
    "discount_share",
    "unique_categories",
    "has_size_based_item",
    "min_product_rating",
    "avg_seller_rating",
    "has_seller_fulfilled_item",
    "promised_delivery_days_max",
    "cust_prior_orders_cnt",
    "cust_prior_cod_orders_cnt",
    "cust_prior_prepaid_share",
    "cust_prior_rto_rate_90d",
    "cust_prior_return_rate_90d",
    "cust_prior_cancel_rate_90d",
    "cust_prior_late_delivery_rate_90d",
    "city_tier_prior_rto_rate_90d",
    "category_prior_rto_rate_90d",
)


class CodTrainResult(BaseModel):
    """Training summary, ONNX parity verification, and val/test COD/RTO metrics."""

    model_config = ConfigDict(frozen=True)

    model_version: str
    onnx_path: str
    metadata_path: str
    train_rows: int
    train_rto_count: int
    val_metrics: FraudEvalMetrics
    test_metrics: FraudEvalMetrics
    force_prepaid_threshold: float
    onnx_max_abs_diff: float
    top_features: tuple[tuple[str, int], ...]


def _encode_category_array(
    values: Sequence[object],
    mapping: dict[str, float],
    *,
    none_value: float = -1.0,
) -> NDArray[np.float32]:
    """Encode raw categorical sequence into float32 codes matching CodGatekeeper runtime."""
    encoded = [
        encode_category_code(
            mapping,
            None if val is None else str(val),
            none_value=none_value,
            unknown_value=-1.0,
        )
        for val in values
    ]
    return np.asarray(encoded, dtype=np.float32)


def _load_eligible_cod_arrays(
    parquet_path: Path,
) -> tuple[NDArray[np.int64], NDArray[np.float32], NDArray[np.int32]]:
    """Load mature COD-eligible orders directly from DuckDB into aligned float32 NumPy tensors."""
    conn = duckdb.connect(":memory:")
    try:
        conn.register("cod_orders_src", conn.read_parquet(str(parquet_path)))
        cols = conn.execute(_LOAD_ELIGIBLE_COD_SQL).fetchnumpy()
    finally:
        conn.close()

    epochs = np.asarray(cols["order_epoch"], dtype=np.int64)
    y = np.asarray(cols["y_rto"], dtype=np.int32)
    encoded_cols: dict[str, NDArray[np.float32]] = {
        name: np.asarray(cols[name], dtype=np.float32) for name in _NUMERIC_COD_SQL_COLS
    }
    encoded_cols["city_tier_code"] = _encode_category_array(
        cols["city_tier"].tolist(), CITY_TIER_CODES
    )
    encoded_cols["region_code"] = _encode_category_array(cols["region"].tolist(), REGION_CODES)
    encoded_cols["device_code"] = _encode_category_array(cols["device"].tolist(), DEVICE_CODES)
    encoded_cols["fulfilled_by_code"] = _encode_category_array(
        cols["fulfilled_by_mode"].tolist(), FULFILLED_BY_CODES
    )
    encoded_cols["courier_partner_code"] = _encode_category_array(
        cols["courier_partner_mode"].tolist(), COURIER_PARTNER_CODES
    )
    encoded_cols["primary_category_code"] = _encode_category_array(
        cols["primary_category"].tolist(), PRIMARY_CATEGORY_CODES
    )
    encoded_cols["sale_event_code"] = _encode_category_array(
        cols["sale_event"].tolist(), SALE_EVENT_CODES, none_value=0.0
    )

    feature_matrix = np.column_stack([encoded_cols[name] for name in COD_MODEL_FEATURES]).astype(
        np.float32
    )
    return epochs, feature_matrix, y


def _resolve_chronological_cutoffs(
    epochs: NDArray[np.int64],
    train_max_epoch: int | None,
    val_max_epoch: int | None,
) -> tuple[int, int]:
    """Resolve chronological timestamp boundaries (70% / 85% quantiles by default)."""
    if train_max_epoch is not None and val_max_epoch is not None:
        if train_max_epoch >= val_max_epoch:
            raise ValueError("train_max_epoch must be strictly less than val_max_epoch.")
        return train_max_epoch, val_max_epoch

    t_cut = int(np.quantile(epochs, 0.70))
    v_cut = int(np.quantile(epochs, 0.85))
    if v_cut <= t_cut:
        unique_ts = np.unique(epochs)
        if len(unique_ts) < 3:
            raise ValueError("Need at least 3 distinct order timestamps for chronological splits.")
        t_cut = int(unique_ts[max(0, int(0.6 * len(unique_ts)) - 1)])
        v_cut = int(unique_ts[max(1, int(0.8 * len(unique_ts)) - 1)])
    return t_cut, v_cut


def train_cod_model(
    orders_parquet_path: Path,
    onnx_output_path: Path,
    *,
    model_version: str = "cod_rto_lgbm_v1",
    train_max_epoch: int | None = None,
    val_max_epoch: int | None = None,
    target_fpr: float = 0.05,
    n_estimators: int = 400,
    learning_rate: float = 0.03,
    num_leaves: int = 7,
    max_depth: int = 4,
    reg_lambda: float = 20.0,
    random_state: int = 42,
) -> CodTrainResult:
    """Train LightGBM COD/RTO model chronologically, calibrate threshold, and export to ONNX."""
    epochs, x_all, y_all = _load_eligible_cod_arrays(orders_parquet_path)
    t_cut, v_cut = _resolve_chronological_cutoffs(epochs, train_max_epoch, val_max_epoch)

    train_mask = epochs <= t_cut
    val_mask = (epochs > t_cut) & (epochs <= v_cut)
    test_mask = epochs > v_cut

    x_train, y_train = x_all[train_mask], y_all[train_mask]
    x_val, y_val = x_all[val_mask], y_all[val_mask]
    x_test, y_test = x_all[test_mask], y_all[test_mask]

    if len(x_train) == 0 or len(x_val) == 0 or len(x_test) == 0:
        raise ValueError(
            f"Empty chronological split: train={len(x_train)}, val={len(x_val)}, test={len(x_test)}"
        )

    pos_train = int(np.sum(y_train == 1))
    if pos_train == 0 or int(np.sum(y_val == 1)) == 0 or int(np.sum(y_test == 1)) == 0:
        raise ValueError("Each split (train, val, test) must contain at least one RTO positive.")

    # Preserve calibrated probabilities (scale_pos_weight=1.0) so Brier & cutoffs stay honest.
    clf = lgb.LGBMClassifier(
        objective="binary",
        n_estimators=n_estimators,
        learning_rate=learning_rate,
        num_leaves=num_leaves,
        max_depth=max_depth,
        min_child_samples=max(1, min(150, len(x_train) // 30)),
        reg_lambda=reg_lambda,
        subsample=0.8,
        subsample_freq=1,
        colsample_bytree=0.8,
        scale_pos_weight=1.0,
        random_state=random_state,
        n_jobs=-1,
        verbose=-1,
    )
    clf.fit(
        x_train,
        y_train,
        eval_X=x_val,
        eval_y=y_val,
        eval_metric="binary_logloss",
        callbacks=[lgb.early_stopping(stopping_rounds=40, verbose=False)],
    )

    val_scores_lgb = np.asarray(clf.predict_proba(x_val), dtype=np.float64)[:, 1]

    onnx_output_path.parent.mkdir(parents=True, exist_ok=True)
    onnx_model = convert_lightgbm(
        clf,
        initial_types=[("float_input", FloatTensorType([None, len(COD_MODEL_FEATURES)]))],
        zipmap=False,
    )
    onnx_output_path.write_bytes(onnx_model.SerializeToString())

    probe_meta = CodModelMetadata(
        model_version=model_version,
        feature_names=COD_MODEL_FEATURES,
        force_prepaid_threshold=0.5,
    )
    scorer = CodOnnxScorer(onnx_output_path, probe_meta)
    val_scores_onnx = scorer.predict_batch(x_val)
    test_scores_onnx = scorer.predict_batch(x_test)

    max_abs_diff = float(np.max(np.abs(val_scores_lgb - val_scores_onnx)))
    if max_abs_diff > 1e-4:
        raise RuntimeError(f"ONNX export parity check failed: max_abs_diff={max_abs_diff}")

    force_threshold = min(
        1.0,
        max(0.0, calibrate_threshold_at_fpr(y_val, val_scores_onnx, target_fpr=target_fpr)),
    )
    metadata = CodModelMetadata(
        model_version=model_version,
        feature_names=COD_MODEL_FEATURES,
        force_prepaid_threshold=force_threshold,
    )
    metadata_path = onnx_output_path.with_suffix(".meta.json")
    metadata_path.write_text(metadata.model_dump_json(indent=2) + "\n", encoding="utf-8")

    val_metrics = evaluate_at_threshold(
        y_val, val_scores_onnx, threshold=force_threshold, target_fpr=target_fpr
    )
    test_metrics = evaluate_at_threshold(
        y_test, test_scores_onnx, threshold=force_threshold, target_fpr=target_fpr
    )

    importances = [int(v) for v in clf.feature_importances_]
    ranked_features = tuple(
        sorted(
            zip(COD_MODEL_FEATURES, importances, strict=True),
            key=lambda item: item[1],
            reverse=True,
        )[:10]
    )

    return CodTrainResult(
        model_version=model_version,
        onnx_path=onnx_output_path.as_posix(),
        metadata_path=metadata_path.as_posix(),
        train_rows=len(x_train),
        train_rto_count=pos_train,
        val_metrics=val_metrics,
        test_metrics=test_metrics,
        force_prepaid_threshold=round(force_threshold, 8),
        onnx_max_abs_diff=max_abs_diff,
        top_features=ranked_features,
    )


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for offline COD/RTO training."""
    parser = argparse.ArgumentParser(description="Train COD/RTO LightGBM model -> ONNX.")
    parser.add_argument(
        "--orders-parquet",
        type=Path,
        default=Path("data/processed/cod_rto_orders.parquet"),
        help="Path to cleaned COD/RTO order-grain Parquet table.",
    )
    parser.add_argument(
        "--onnx-output",
        type=Path,
        default=Path("data/processed/models/cod_rto_lgbm_v1.onnx"),
        help="Destination ONNX model path.",
    )
    parser.add_argument("--model-version", type=str, default="cod_rto_lgbm_v1")
    parser.add_argument("--target-fpr", type=float, default=0.05)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> None:
    """CLI entrypoint for offline COD/RTO training and ONNX export."""
    args = _parse_args(argv)
    res = train_cod_model(
        args.orders_parquet,
        args.onnx_output,
        model_version=args.model_version,
        target_fpr=args.target_fpr,
    )
    print(json.dumps(res.model_dump(), indent=2))


if __name__ == "__main__":
    main()
