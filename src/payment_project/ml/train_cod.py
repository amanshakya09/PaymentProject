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


class CodUnitEconomics(BaseModel):
    """Transparent INR unit-economics trade-off for FORCE_PREPAID_ONLY cutoffs."""

    model_config = ConfigDict(frozen=True)

    rto_logistics_cost_inr: float
    fp_abandonment_rate: float
    gross_margin_rate: float
    avg_fp_order_value_inr: float
    flagged_orders: int
    saved_rto_logistics_inr: float
    fp_friction_cost_inr: float
    net_unit_economics_inr: float
    break_even_precision_pct: float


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
    val_baseline_metrics: FraudEvalMetrics
    test_baseline_metrics: FraudEvalMetrics
    pr_auc_lift_over_baseline: float
    recall_lift_over_baseline: float
    unit_economics: CodUnitEconomics
    force_prepaid_threshold: float
    onnx_max_abs_diff: float
    top_features: tuple[tuple[str, int], ...]
    report_path: str | None = None


def _compute_heuristic_baseline_scores(
    x_split: NDArray[np.float32],
    *,
    train_base_rate: float,
) -> NDArray[np.float64]:
    """Simple non-ML baseline using lagged buyer RTO rate with city-tier prior fallback."""
    cust_idx = COD_MODEL_FEATURES.index("cust_prior_rto_rate_90d")
    tier_idx = COD_MODEL_FEATURES.index("city_tier_prior_rto_rate_90d")
    cust_rto = x_split[:, cust_idx].astype(np.float64)
    tier_rto = x_split[:, tier_idx].astype(np.float64)
    fallback = np.where(np.isnan(tier_rto), float(train_base_rate), tier_rto)
    return np.where(np.isnan(cust_rto), fallback, cust_rto)


def _compute_cod_unit_economics(
    x_test: NDArray[np.float32],
    y_test: NDArray[np.int32],
    test_scores: NDArray[np.float64],
    test_metrics: FraudEvalMetrics,
    *,
    threshold: float,
    rto_logistics_cost_inr: float,
    fp_abandonment_rate: float,
    gross_margin_rate: float,
) -> CodUnitEconomics:
    """Estimate test-split INR RTO savings vs. false-positive prepaid margin friction."""
    val_idx = COD_MODEL_FEATURES.index("order_value")
    fp_mask = (y_test == 0) & (test_scores >= threshold)
    fp_values = x_test[fp_mask, val_idx].astype(np.float64)
    all_values = x_test[:, val_idx].astype(np.float64)
    avg_fp_order_value = (
        float(np.mean(fp_values)) if len(fp_values) > 0 else float(np.mean(all_values))
    )

    saved_inr = float(test_metrics.tp) * rto_logistics_cost_inr
    friction_per_fp = avg_fp_order_value * gross_margin_rate * fp_abandonment_rate
    friction_inr = float(test_metrics.fp) * friction_per_fp
    denom = rto_logistics_cost_inr + friction_per_fp
    break_even_pct = (friction_per_fp / denom * 100.0) if denom > 0.0 else 0.0

    return CodUnitEconomics(
        rto_logistics_cost_inr=round(rto_logistics_cost_inr, 2),
        fp_abandonment_rate=round(fp_abandonment_rate, 4),
        gross_margin_rate=round(gross_margin_rate, 4),
        avg_fp_order_value_inr=round(avg_fp_order_value, 2),
        flagged_orders=test_metrics.tp + test_metrics.fp,
        saved_rto_logistics_inr=round(saved_inr, 2),
        fp_friction_cost_inr=round(friction_inr, 2),
        net_unit_economics_inr=round(saved_inr - friction_inr, 2),
        break_even_precision_pct=round(break_even_pct, 2),
    )


def _render_cod_eval_report(res: CodTrainResult) -> str:
    """Format an honest chronological COD/RTO benchmark & INR unit-economics Markdown report."""
    vm, tm = res.val_metrics, res.test_metrics
    vb, tb = res.val_baseline_metrics, res.test_baseline_metrics
    ue = res.unit_economics
    return "\n".join(
        [
            f"# Q1 COD/RTO Gatekeeper Evaluation Report (`{res.model_version}`)",
            "",
            "## 1. Chronological Split & Base RTO Rates",
            f"- **Train Rows:** `{res.train_rows:,}` (`{res.train_rto_count:,}` RTOs)",
            f"- **Validation Rows:** `{vm.total_rows:,}` (`{vm.positive_rows:,}` RTOs, "
            f"**{vm.positive_rate_pct:.2f}%** base RTO rate)",
            f"- **Test Rows:** `{tm.total_rows:,}` (`{tm.positive_rows:,}` RTOs, "
            f"**{tm.positive_rate_pct:.2f}%** base RTO rate)",
            (
                f"- **Calibrated `FORCE_PREPAID_ONLY` Threshold (Val @ {tm.target_fpr:.1%} "
                f"FPR target):** `{res.force_prepaid_threshold:.6f}` "
                f"(ONNX parity max abs diff: `{res.onnx_max_abs_diff:.2e}`)"
            ),
            "",
            "## 2. Model vs. Non-ML Heuristic Baseline",
            (
                "_Non-ML baseline: lagged customer 90d RTO rate with city-tier prior & "
                "train base-rate fallback._"
            ),
            "",
            (
                "| Split | System | PR-AUC | ROC-AUC | Recall @ Target FPR | "
                "Actual FPR | Precision | Brier |"
            ),
            "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |",
            (
                f"| Val | Heuristic Baseline | {vb.pr_auc:.6f} | {vb.roc_auc:.6f} | "
                f"{vb.recall_at_target_fpr:.4%} | {vb.actual_fpr:.4%} | "
                f"{vb.precision_at_target_fpr:.4%} | {vb.brier_score:.6f} |"
            ),
            (
                f"| Val | LightGBM -> ONNX | {vm.pr_auc:.6f} | {vm.roc_auc:.6f} | "
                f"{vm.recall_at_target_fpr:.4%} | {vm.actual_fpr:.4%} | "
                f"{vm.precision_at_target_fpr:.4%} | {vm.brier_score:.6f} |"
            ),
            (
                f"| Test | Heuristic Baseline | {tb.pr_auc:.6f} | {tb.roc_auc:.6f} | "
                f"{tb.recall_at_target_fpr:.4%} | {tb.actual_fpr:.4%} | "
                f"{tb.precision_at_target_fpr:.4%} | {tb.brier_score:.6f} |"
            ),
            (
                f"| Test | LightGBM -> ONNX | {tm.pr_auc:.6f} | {tm.roc_auc:.6f} | "
                f"{tm.recall_at_target_fpr:.4%} | {tm.actual_fpr:.4%} | "
                f"{tm.precision_at_target_fpr:.4%} | {tm.brier_score:.6f} |"
            ),
            "",
            f"- **Test PR-AUC Lift vs. Heuristic:** `{res.pr_auc_lift_over_baseline:+.6f}`",
            (
                "- **Test Recall @ Target FPR Lift vs. Heuristic:** "
                f"`{res.recall_lift_over_baseline:+.4%}`"
            ),
            (
                f"- **Test Confusion Matrix (Threshold `{res.force_prepaid_threshold:.6f}`):** "
                f"`TP={tm.tp}`, `FP={tm.fp}`, `FN={tm.fn}`, `TN={tm.tn}`"
            ),
            "",
            "## 3. Transparent INR Unit-Economics Analysis (Test Split)",
            "Assumptions documented explicitly for merchant P&L sensitivity:",
            (
                "- Reverse-logistics & lockup cost per prevented RTO: "
                f"`INR {ue.rto_logistics_cost_inr:,.2f}`"
            ),
            (
                "- Good-buyer prepaid conversion drop-off (`fp_abandonment_rate`): "
                f"`{ue.fp_abandonment_rate:.1%}`"
            ),
            f"- Contribution margin rate (`gross_margin_rate`): `{ue.gross_margin_rate:.1%}`",
            (
                "- Average order value among flagged good buyers (FP): "
                f"`INR {ue.avg_fp_order_value_inr:,.2f}`"
            ),
            "",
            "| Metric | Value |",
            "| :--- | ---: |",
            f"| Orders Flagged (`TP + FP`) | {ue.flagged_orders} ({tm.tp} TP / {tm.fp} FP) |",
            (
                f"| Reverse-Logistics Cost Saved (`TP x INR {ue.rto_logistics_cost_inr:,.0f}`) | "
                f"INR {ue.saved_rto_logistics_inr:,.2f} |"
            ),
            f"| False-Positive Prepaid Margin Friction | INR {ue.fp_friction_cost_inr:,.2f} |",
            f"| **Net Test P&L Impact** | **INR {ue.net_unit_economics_inr:,.2f}** |",
            f"| **Break-Even Precision Required** | **{ue.break_even_precision_pct:.2f}%** |",
            "",
            (
                "> **Engineering Takeaway:** Because the single-marketplace public dataset "
                f"exhibits modest behavioral lift (Test ROC-AUC `{tm.roc_auc:.4f}`, Precision "
                f"`{tm.precision_at_target_fpr:.2%}` vs. break-even "
                f"`{ue.break_even_precision_pct:.2f}%`), hard `FORCE_PREPAID_ONLY` cutoffs are "
                "reserved for extreme repeat-RTO/cancellation offenders (Layer 1 guardrails) "
                "and verified merchant telemetry pipelines, rather than aggressive checkout "
                "blocking on weak signals."
            ),
            "",
        ]
    )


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
    report_output_path: Path | None = None,
    rto_logistics_cost_inr: float = 180.0,
    fp_abandonment_rate: float = 0.35,
    gross_margin_rate: float = 0.20,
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

    train_base_rate = float(np.mean(y_train))
    val_heur_scores = _compute_heuristic_baseline_scores(x_val, train_base_rate=train_base_rate)
    test_heur_scores = _compute_heuristic_baseline_scores(x_test, train_base_rate=train_base_rate)
    heur_threshold = min(
        1.0,
        max(0.0, calibrate_threshold_at_fpr(y_val, val_heur_scores, target_fpr=target_fpr)),
    )
    val_baseline_metrics = evaluate_at_threshold(
        y_val, val_heur_scores, threshold=heur_threshold, target_fpr=target_fpr
    )
    test_baseline_metrics = evaluate_at_threshold(
        y_test, test_heur_scores, threshold=heur_threshold, target_fpr=target_fpr
    )
    unit_economics = _compute_cod_unit_economics(
        x_test,
        y_test,
        test_scores_onnx,
        test_metrics,
        threshold=force_threshold,
        rto_logistics_cost_inr=rto_logistics_cost_inr,
        fp_abandonment_rate=fp_abandonment_rate,
        gross_margin_rate=gross_margin_rate,
    )

    importances = [int(v) for v in clf.feature_importances_]
    ranked_features = tuple(
        sorted(
            zip(COD_MODEL_FEATURES, importances, strict=True),
            key=lambda item: item[1],
            reverse=True,
        )[:10]
    )

    result = CodTrainResult(
        model_version=model_version,
        onnx_path=onnx_output_path.as_posix(),
        metadata_path=metadata_path.as_posix(),
        train_rows=len(x_train),
        train_rto_count=pos_train,
        val_metrics=val_metrics,
        test_metrics=test_metrics,
        val_baseline_metrics=val_baseline_metrics,
        test_baseline_metrics=test_baseline_metrics,
        pr_auc_lift_over_baseline=round(test_metrics.pr_auc - test_baseline_metrics.pr_auc, 6),
        recall_lift_over_baseline=round(
            test_metrics.recall_at_target_fpr - test_baseline_metrics.recall_at_target_fpr, 6
        ),
        unit_economics=unit_economics,
        force_prepaid_threshold=round(force_threshold, 8),
        onnx_max_abs_diff=max_abs_diff,
        top_features=ranked_features,
        report_path=report_output_path.as_posix() if report_output_path is not None else None,
    )
    if report_output_path is not None:
        report_output_path.parent.mkdir(parents=True, exist_ok=True)
        report_output_path.write_text(_render_cod_eval_report(result), encoding="utf-8")
    return result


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
    parser.add_argument(
        "--report-output",
        type=Path,
        default=None,
        help="Optional Markdown evaluation report path (e.g., docs/cod_eval_report.md).",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> None:
    """CLI entrypoint for offline COD/RTO training and ONNX export."""
    args = _parse_args(argv)
    res = train_cod_model(
        args.orders_parquet,
        args.onnx_output,
        model_version=args.model_version,
        target_fpr=args.target_fpr,
        report_output_path=args.report_output,
    )
    print(json.dumps(res.model_dump(), indent=2))


if __name__ == "__main__":
    main()
