"""CI-safe unit tests for Pillar 2 UPI ATO metrics, LightGBM -> ONNX trainer, and 3-layer guard."""

from __future__ import annotations

from pathlib import Path

import duckdb
import numpy as np
import pytest

from payment_project.models import (
    ATO_MODEL_FEATURES,
    AtoGuard,
    AtoModelMetadata,
    AtoOnnxScorer,
    AtoVelocitySignals,
    calibrate_threshold_at_fpr,
    evaluate_at_threshold,
)
from payment_project.models.ato_trainer import main as ato_trainer_main
from payment_project.models.ato_trainer import train_ato_model


def _write_synthetic_paysim_parquet(path: Path) -> None:
    """Create a synthetic paysim_features.parquet across steps 1..20."""
    path.parent.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(42)
    rows: list[tuple[object, ...]] = []
    for idx in range(240):
        step = (idx // 12) + 1  # steps 1..20
        if idx % 15 == 0:
            tx_type = "PAYMENT"
            is_eligible = False
            is_fraud = 0
            hour = 14
            amount = 500.0
            dest_all = 10
        elif idx % 8 == 0:
            tx_type = "TRANSFER" if (idx % 16 == 0) else "CASH_OUT"
            is_eligible = True
            is_fraud = 1
            hour = 3
            amount = float(500_000.0 + rng.uniform(0.0, 200_000.0))
            dest_all = 0
        else:
            tx_type = "CASH_OUT" if (idx % 2 == 0) else "TRANSFER"
            is_eligible = True
            is_fraud = 0
            hour = 14
            amount = float(2_000.0 + rng.uniform(0.0, 5_000.0))
            dest_all = 8

        rows.append(
            (
                step,
                hour,
                tx_type,
                amount,
                amount == 0.0,
                float(np.log1p(amount)),
                f"orig_{idx}",
                f"dest_{idx}",
                1 if is_fraud else 0,
                2 if is_fraud else 0,
                3 if is_fraud else 1,
                amount if is_fraud else 0.0,
                amount if is_fraud else 5000.0,
                None if dest_all == 0 else 1.2,
                2 if is_fraud else 1,
                None if is_fraud else 7200,
                0 if is_fraud else 2,
                dest_all,
                0.0 if is_fraud else 10000.0,
                0 if is_fraud else 2,
                None if is_fraud else 0.25,
                None if is_fraud else 3600,
                is_eligible,
                is_fraud,
            )
        )

    conn = duckdb.connect(":memory:")
    try:
        conn.execute(
            """
            CREATE TEMP TABLE pf (
                step INTEGER,
                hour_of_day INTEGER,
                tx_type VARCHAR,
                amount DOUBLE,
                is_zero_amount BOOLEAN,
                log1p_amount DOUBLE,
                orig_hash VARCHAR,
                dest_hash VARCHAR,
                orig_tx_cnt_1h INTEGER,
                orig_tx_cnt_6h INTEGER,
                orig_tx_cnt_24h INTEGER,
                orig_amt_sum_1h DOUBLE,
                orig_amt_sum_24h DOUBLE,
                orig_amt_to_mean_ratio_24h DOUBLE,
                orig_unique_dest_24h INTEGER,
                orig_sec_since_prev_tx INTEGER,
                dest_tx_cnt_24h INTEGER,
                dest_tx_cnt_all INTEGER,
                dest_amt_sum_24h DOUBLE,
                dest_unique_orig_24h INTEGER,
                dest_cashout_ratio_6h DOUBLE,
                dest_sec_since_prev_tx INTEGER,
                is_fraud_eligible_type BOOLEAN,
                is_fraud TINYINT
            )
            """
        )
        conn.executemany(
            "INSERT INTO pf VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            rows,
        )
        conn.table("pf").to_parquet(str(path))
    finally:
        conn.close()


def test_fraud_metrics_and_strict_fpr_calibration() -> None:
    """Verify PR-AUC, ROC-AUC, tie-safe FPR calibration, and threshold evaluation."""
    y_true = np.array([0, 0, 0, 0, 1, 1], dtype=np.int32)
    y_score = np.array([0.05, 0.10, 0.20, 0.20, 0.85, 0.95], dtype=np.float64)

    thresh = calibrate_threshold_at_fpr(y_true, y_score, target_fpr=0.25)
    metrics = evaluate_at_threshold(y_true, y_score, threshold=thresh, target_fpr=0.25)

    assert metrics.pr_auc == pytest.approx(1.0)
    assert metrics.roc_auc == pytest.approx(1.0)
    assert metrics.actual_fpr <= 0.25
    assert metrics.recall_at_target_fpr == pytest.approx(1.0)
    assert metrics.tp == 2
    assert metrics.fp <= 1

    # Small target_fpr where max_fp == 0 sets threshold strictly above max negative score.
    strict_thresh = calibrate_threshold_at_fpr(y_true, y_score, target_fpr=0.001)
    strict_metrics = evaluate_at_threshold(
        y_true, y_score, threshold=strict_thresh, target_fpr=0.001
    )
    assert strict_metrics.actual_fpr == 0.0
    assert strict_metrics.recall_at_target_fpr == pytest.approx(1.0)

    with pytest.raises(ValueError, match="target_fpr"):
        calibrate_threshold_at_fpr(y_true, y_score, target_fpr=1.5)


def test_ato_trainer_onnx_export_and_3_layer_guard(tmp_path: Path) -> None:
    """Train synthetic LightGBM -> ONNX, check parity, and test all 3 AtoGuard policy layers."""
    parquet_path = tmp_path / "paysim_features.parquet"
    onnx_path = tmp_path / "models" / "ato_lgbm_v1.onnx"
    _write_synthetic_paysim_parquet(parquet_path)

    result = train_ato_model(
        parquet_path,
        onnx_path,
        n_estimators=20,
        num_leaves=7,
    )
    assert onnx_path.is_file()
    assert Path(result.metadata_path).is_file()
    assert result.onnx_max_abs_diff < 1e-4
    assert result.val_metrics.pr_auc > 0.8
    assert result.test_metrics.pr_auc > 0.8

    scorer = AtoOnnxScorer.from_model_dir(onnx_path)
    guard = AtoGuard(scorer)

    # 1. Clean legitimate transaction -> ALLOW
    legit_sig = AtoVelocitySignals(
        hour_of_day=14,
        tx_type="CASH_OUT",
        amount_inr=2500.0,
        orig_tx_cnt_24h=1,
        orig_amt_sum_24h=5000.0,
        orig_amt_to_mean_ratio_24h=1.2,
        orig_unique_dest_24h=1,
        orig_sec_since_prev_tx=7200,
        dest_tx_cnt_24h=2,
        dest_tx_cnt_all=8,
        dest_amt_sum_24h=10000.0,
        dest_unique_orig_24h=2,
        dest_cashout_ratio_6h=0.25,
        dest_sec_since_prev_tx=3600,
    )
    allow_dec = guard.evaluate(legit_sig)
    assert allow_dec.action == "ALLOW"
    assert allow_dec.risk_score is not None
    assert allow_dec.degraded is False

    # 2. Layer 1 RBA rule triggers STEP_UP_RBA (e.g., IP subnet burst + zero amount)
    rba_sig = legit_sig.model_copy(update={"ip_subnet_tx_10m": 20, "amount_inr": 0.0})
    rba_dec = guard.evaluate(rba_sig)
    assert rba_dec.action == "STEP_UP_RBA"
    assert "IP_SUBNET_BURST_10M_RBA" in rba_dec.rule_hits
    assert "ZERO_AMOUNT_ELIGIBLE_RBA" in rba_dec.rule_hits

    # 3. Layer 1 severe rule triggers BLOCK even if ONNX is clean
    block_rule_sig = legit_sig.model_copy(
        update={"device_tx_cnt_10m": 12, "device_unique_accts_24h": 6}
    )
    block_rule_dec = guard.evaluate(block_rule_sig)
    assert block_rule_dec.action == "BLOCK"
    assert "DEVICE_BURST_10M_BLOCK" in block_rule_dec.rule_hits
    assert "SHARED_DEVICE_MULTI_ACCT_BLOCK" in block_rule_dec.rule_hits

    # 4. Layer 2 ONNX fraud pattern triggers BLOCK
    fraud_sig = AtoVelocitySignals(
        hour_of_day=3,
        tx_type="TRANSFER",
        amount_inr=600_000.0,
        orig_tx_cnt_1h=1,
        orig_tx_cnt_6h=2,
        orig_tx_cnt_24h=3,
        orig_amt_sum_1h=600_000.0,
        orig_amt_sum_24h=600_000.0,
        orig_unique_dest_24h=2,
        dest_tx_cnt_24h=0,
        dest_tx_cnt_all=0,
    )
    fraud_dec = guard.evaluate(fraud_sig)
    assert fraud_dec.action in {"STEP_UP_RBA", "BLOCK"}
    assert fraud_dec.risk_score is not None and fraud_dec.risk_score > (allow_dec.risk_score or 0.0)

    # 5. Graceful degraded mode without ONNX scorer
    degraded_guard = AtoGuard(scorer=None)
    deg_high = degraded_guard.evaluate(legit_sig.model_copy(update={"amount_inr": 25_000.0}))
    assert deg_high.degraded is True
    assert deg_high.action == "STEP_UP_RBA"
    assert "DEGRADED_HIGH_VALUE_STEP_UP" in deg_high.rule_hits

    deg_low = degraded_guard.evaluate(legit_sig.model_copy(update={"amount_inr": 500.0}))
    assert deg_low.degraded is True
    assert deg_low.action == "ALLOW"

    # 6. Contract validation errors & CLI
    bad_meta = AtoModelMetadata(
        model_version="bad",
        feature_names=("wrong_feature",),
        block_threshold=0.5,
        step_up_threshold=0.2,
    )
    with pytest.raises(ValueError, match="feature_names mismatch"):
        AtoOnnxScorer(onnx_path, bad_meta)

    with pytest.raises(ValueError, match="Expected shape"):
        scorer.predict_batch(np.zeros((1, len(ATO_MODEL_FEATURES) - 1), dtype=np.float32))

    cli_onnx = tmp_path / "cli_models" / "ato.onnx"
    ato_trainer_main(["--features-parquet", str(parquet_path), "--onnx-output", str(cli_onnx)])
    assert cli_onnx.is_file()
