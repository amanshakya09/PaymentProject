"""CI-safe unit tests for Pillar 3 COD/RTO trainer, ONNX scorer, and CodGatekeeper."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import duckdb
import numpy as np
import pytest

from payment_project.adapters.ml.onnx_inference import CodOnnxScorer
from payment_project.domain.cod import COD_MODEL_FEATURES, CodGatekeeper
from payment_project.domain.models import CodCheckoutSignals, CodModelMetadata
from payment_project.ml.train_cod import main as train_cod_main
from payment_project.ml.train_cod import train_cod_model


def _write_synthetic_cod_orders_parquet(path: Path) -> None:
    """Create synthetic cod_rto_orders.parquet mimicking full ETL schema and hygiene flags."""
    path.parent.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(7)
    base_ts = datetime(2025, 1, 1, 10, 0)
    rows: list[tuple[object, ...]] = []

    for idx in range(260):
        order_ts = base_ts + timedelta(days=idx // 2, hours=idx % 24)
        # Include prepaid / immature rows with y_rto=1 sentinel that MUST be ignored by training.
        if idx % 13 == 0:
            is_eligible = False
            pay_method = "UPI"
            status_canon = "DELIVERED"
            y_rto = 1
            tier = "Tier 1"
            prom_days = 2
            order_val = 1200.0
            prior_rto: float | None = None
            prom_rto_tier = 0.03
        elif idx % 5 == 0:
            is_eligible = True
            pay_method = "Cash on Delivery"
            status_canon = "RTO"
            y_rto = 1
            tier = "Tier 3"
            prom_days = 5
            order_val = float(12_000.0 + rng.uniform(0.0, 4_000.0))
            prior_rto = 0.55
            prom_rto_tier = 0.08
        else:
            is_eligible = True
            pay_method = "Cash on Delivery"
            status_canon = "DELIVERED"
            y_rto = 0
            tier = "Tier 1"
            prom_days = 2
            order_val = float(1_200.0 + rng.uniform(0.0, 1_500.0))
            prior_rto = 0.0
            prom_rto_tier = 0.03

        rows.append(
            (
                f"ORD_{idx:05d}",
                order_ts,
                f"cust_{idx}",
                "Male",
                28,
                "Bengaluru",
                "Karnataka",
                "South" if tier == "Tier 1" else "North-East",
                tier,
                180,
                tier == "Tier 1",
                None if idx % 3 else "Festive Mega Sale",
                "iOS App" if tier == "Tier 1" else "Desktop",
                pay_method,
                idx % 2 == 0,
                100.0 if idx % 2 == 0 else 0.0,
                40.0 if tier == "Tier 3" else 0.0,
                49.0 if pay_method == "Cash on Delivery" else 0.0,
                1,
                order_val,
                order_val,
                "Electronics" if y_rto else "Books",
                1,
                False,
                4.2,
                4.3,
                "Seller" if y_rto else "Marketplace Warehouse",
                bool(y_rto),
                prom_days,
                "Courier B" if y_rto else "Courier A",
                2,
                1 if y_rto else 0,
                0.2 if y_rto else 0.8,
                prior_rto,
                0.0,
                0.35 if y_rto else 0.0,
                0.40 if y_rto else 0.0,
                prom_rto_tier,
                0.07 if y_rto else 0.04,
                False,
                status_canon,
                status_canon,
                False,
                True,
                is_eligible,
                y_rto,
            )
        )

    conn = duckdb.connect(":memory:")
    try:
        conn.execute(
            """
            CREATE TEMP TABLE cod_orders (
                order_id VARCHAR,
                order_datetime TIMESTAMP,
                customer_hash VARCHAR,
                gender VARCHAR,
                age INTEGER,
                city VARCHAR,
                state VARCHAR,
                region VARCHAR,
                city_tier VARCHAR,
                account_tenure_days INTEGER,
                is_plus_member BOOLEAN,
                sale_event VARCHAR,
                device VARCHAR,
                payment_method VARCHAR,
                coupon_used BOOLEAN,
                coupon_discount DOUBLE,
                shipping_fee DOUBLE,
                cod_fee DOUBLE,
                items_count INTEGER,
                order_value DOUBLE,
                amount_paid DOUBLE,
                primary_category VARCHAR,
                unique_categories INTEGER,
                has_size_based_item BOOLEAN,
                min_product_rating DOUBLE,
                avg_seller_rating DOUBLE,
                fulfilled_by_mode VARCHAR,
                has_seller_fulfilled_item BOOLEAN,
                promised_delivery_days_max INTEGER,
                courier_partner_mode VARCHAR,
                cust_prior_orders_cnt INTEGER,
                cust_prior_cod_orders_cnt INTEGER,
                cust_prior_prepaid_share DOUBLE,
                cust_prior_rto_rate_90d DOUBLE,
                cust_prior_return_rate_90d DOUBLE,
                cust_prior_cancel_rate_90d DOUBLE,
                cust_prior_late_delivery_rate_90d DOUBLE,
                city_tier_prior_rto_rate_90d DOUBLE,
                category_prior_rto_rate_90d DOUBLE,
                is_late_delivery BOOLEAN,
                order_status_raw VARCHAR,
                order_status_canonical VARCHAR,
                is_pre_shipment_cancelled BOOLEAN,
                is_mature_for_training BOOLEAN,
                is_cod_eligible_for_training BOOLEAN,
                y_rto TINYINT
            )
            """
        )
        placeholders = ",".join(["?"] * 46)
        conn.executemany(f"INSERT INTO cod_orders VALUES ({placeholders})", rows)  # nosec B608
        conn.table("cod_orders").to_parquet(str(path))
    finally:
        conn.close()


def test_cod_trainer_onnx_export_and_gatekeeper_policy(tmp_path: Path) -> None:
    """Train synthetic COD LightGBM -> ONNX, verify parity, and test all CodGatekeeper paths."""
    parquet_path = tmp_path / "cod_rto_orders.parquet"
    onnx_path = tmp_path / "models" / "cod_rto_lgbm_v1.onnx"
    _write_synthetic_cod_orders_parquet(parquet_path)

    result = train_cod_model(
        parquet_path,
        onnx_path,
        n_estimators=25,
        num_leaves=7,
    )
    assert onnx_path.is_file()
    assert Path(result.metadata_path).is_file()
    assert result.onnx_max_abs_diff < 1e-4
    assert result.val_metrics.pr_auc > 0.85
    assert result.test_metrics.pr_auc > 0.85

    scorer = CodOnnxScorer.from_model_dir(onnx_path)
    gatekeeper = CodGatekeeper(scorer)

    safe_sig = CodCheckoutSignals(
        order_hour=14,
        account_tenure_days=200,
        is_plus_member=True,
        order_value=1400.0,
        amount_paid=1400.0,
        promised_delivery_days_max=2,
        city_tier="Tier 1",
        region="South",
        device="iOS App",
        primary_category="Books",
        cust_prior_orders_cnt=2,
        cust_prior_cod_orders_cnt=0,
        cust_prior_prepaid_share=1.0,
        cust_prior_rto_rate_90d=0.0,
    )
    not_app = gatekeeper.evaluate(safe_sig, cod_requested=False)
    assert not_app.action == "NOT_APPLICABLE"

    allow_dec = gatekeeper.evaluate(safe_sig)
    assert allow_dec.action == "ALLOW_COD"
    assert allow_dec.rto_probability is not None
    assert allow_dec.degraded is False

    # Layer 1 repeat-RTO + extreme cancellation guardrails force prepaid regardless of model score.
    repeat_rto_sig = safe_sig.model_copy(
        update={
            "cust_prior_orders_cnt": 4,
            "cust_prior_cod_orders_cnt": 2,
            "cust_prior_rto_rate_90d": 0.50,
            "cust_prior_cancel_rate_90d": 0.75,
        }
    )
    rule_dec = gatekeeper.evaluate(repeat_rto_sig)
    assert rule_dec.action == "FORCE_PREPAID_ONLY"
    assert "REPEAT_RTO_HISTORY_FORCE_PREPAID" in rule_dec.rule_hits
    assert "EXTREME_CANCEL_HISTORY_FORCE_PREPAID" in rule_dec.rule_hits

    # Layer 2 high-risk pattern raises RTO probability and triggers FORCE_PREPAID_ONLY.
    risky_sig = CodCheckoutSignals(
        order_hour=23,
        is_weekend=True,
        account_tenure_days=5,
        shipping_fee=40.0,
        cod_fee=49.0,
        order_value=14_500.0,
        amount_paid=14_500.0,
        promised_delivery_days_max=5,
        city_tier="Tier 3",
        region="North-East",
        device="Desktop",
        fulfilled_by_mode="Seller",
        has_seller_fulfilled_item=True,
        courier_partner_mode="Courier B",
        primary_category="Electronics",
        sale_event="Festive Mega Sale",
        cust_prior_orders_cnt=1,
        cust_prior_cod_orders_cnt=1,
        cust_prior_prepaid_share=0.0,
        cust_prior_rto_rate_90d=0.55,
        cust_prior_cancel_rate_90d=0.35,
        cust_prior_late_delivery_rate_90d=0.40,
        city_tier_prior_rto_rate_90d=0.08,
        category_prior_rto_rate_90d=0.07,
    )
    risky_dec = gatekeeper.evaluate(risky_sig)
    assert risky_dec.action == "FORCE_PREPAID_ONLY"
    assert risky_dec.rto_probability is not None
    assert risky_dec.rto_probability > (allow_dec.rto_probability or 0.0)

    # Graceful degraded mode without ONNX scorer.
    degraded_gatekeeper = CodGatekeeper(scorer=None)
    deg_force = degraded_gatekeeper.evaluate(risky_sig)
    assert deg_force.degraded is True
    assert deg_force.action == "FORCE_PREPAID_ONLY"
    assert "DEGRADED_TIER3_SLOW_HIGH_VALUE_FORCE_PREPAID" in deg_force.rule_hits

    deg_allow = degraded_gatekeeper.evaluate(safe_sig)
    assert deg_allow.degraded is True
    assert deg_allow.action == "ALLOW_COD"

    bad_meta = CodModelMetadata(
        model_version="bad",
        feature_names=("wrong_feature",),
        force_prepaid_threshold=0.5,
    )
    with pytest.raises(ValueError, match="feature_names mismatch"):
        CodOnnxScorer(onnx_path, bad_meta)

    with pytest.raises(ValueError, match="Expected shape"):
        scorer.predict_batch(np.zeros((1, len(COD_MODEL_FEATURES) - 1), dtype=np.float32))

    cli_onnx = tmp_path / "cli" / "cod.onnx"
    cli_report = tmp_path / "cli" / "cod_report.md"
    train_cod_main(
        [
            "--orders-parquet",
            str(parquet_path),
            "--onnx-output",
            str(cli_onnx),
            "--report-output",
            str(cli_report),
        ]
    )
    assert cli_onnx.is_file()
    assert cli_report.is_file()
    report_text = cli_report.read_text(encoding="utf-8")
    assert "Heuristic Baseline" in report_text
    assert "Unit-Economics Analysis" in report_text
    assert result.test_baseline_metrics.positive_rate_pct > 0.0
    assert result.unit_economics.flagged_orders == (result.test_metrics.tp + result.test_metrics.fp)
