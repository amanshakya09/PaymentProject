"""CI-safe unit tests for PaySim causal velocity and graph feature ETL."""

from __future__ import annotations

import csv
from pathlib import Path

import duckdb
import pytest

from payment_project.data.paysim_etl import (
    FORBIDDEN_PAYSIM_COLUMNS,
    main,
    run_paysim_etl,
)


def _write_paysim_csv(path: Path, headers: list[str], rows: list[list[object]]) -> None:
    """Write a synthetic PaySim CSV file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(headers)
        writer.writerows(rows)


def test_paysim_etl_drops_leaky_cols_and_computes_causal_windows(tmp_path: Path) -> None:
    """Verify leakage removal, salted hashing, intra/cross-step causality, and zero-amt guards."""
    raw_csv = tmp_path / "paysim.csv"
    out_parquet = tmp_path / "processed" / "paysim_features.parquet"
    headers = [
        "step",
        "type",
        "amount",
        "nameOrig",
        "oldbalanceOrg",
        "newbalanceOrig",
        "nameDest",
        "oldbalanceDest",
        "newbalanceDest",
        "isFraud",
        "isFlaggedFraud",
    ]
    rows: list[list[object]] = [
        # Row 0 (step 1): C1 -> M1 (PAYMENT, 100.0) - should inform later C1 velocity!
        [1, "PAYMENT", 100.0, "C1", 900.0, 800.0, "M1", 0.0, 100.0, 0, 0],
        # Row 1 (step 1): C1 -> C_mule (TRANSFER, 300.0) in SAME step after Row 0.
        [1, "TRANSFER", 300.0, "C1", 800.0, 500.0, "C_mule", 0.0, 300.0, 0, 0],
        # Row 2 (step 2): C1 -> C_mule (TRANSFER, 200.0) - duplicate dest across step 1 & 2.
        [2, "TRANSFER", 200.0, "C1", 500.0, 300.0, "C_mule", 300.0, 500.0, 0, 0],
        # Row 3 (step 5): C2 -> C_mule (CASH_OUT, 500.0, isFraud=1) - dest has prior C1 history.
        [5, "CASH_OUT", 500.0, "C2", 500.0, 0.0, "C_mule", 500.0, 1000.0, 1, 0],
        # Row 4 (step 30): C1 -> C_new (CASH_OUT, 0.0, isFraud=1) - outside 24h from step 2.
        [30, "CASH_OUT", 0.0, "C1", 0.0, 0.0, "C_new", 0.0, 0.0, 1, 1],
        # Row 5 (step 30): C3 -> C_new (TRANSFER, 150.0) - same step after 0.0-amount C_new tx.
        [30, "TRANSFER", 150.0, "C3", 1000.0, 850.0, "C_new", 0.0, 150.0, 0, 0],
    ]
    _write_paysim_csv(raw_csv, headers, rows)

    result = run_paysim_etl(raw_csv, out_parquet, hash_salt="unit-test-salt")
    assert result.total_rows == 6
    assert result.eligible_rows == 5  # excludes PAYMENT row
    assert result.fraud_rows == 2
    assert result.zero_amount_rows == 1
    assert out_parquet.is_file()

    # Forbidden leaky columns + raw PaySim IDs must never appear in Parquet.
    for forbidden in (*FORBIDDEN_PAYSIM_COLUMNS, "nameOrig", "nameDest"):
        assert forbidden not in result.columns

    conn = duckdb.connect(":memory:")
    try:
        out_rows = conn.read_parquet(str(out_parquet)).fetchall()
    finally:
        conn.close()

    col_idx = {name: i for i, name in enumerate(result.columns)}

    # Row 0: C1 first tx at step 1 -> all prior counts are 0, sec_since_prev_tx is None.
    r0 = out_rows[0]
    assert r0[col_idx["tx_type"]] == "PAYMENT"
    assert r0[col_idx["is_fraud_eligible_type"]] is False
    assert r0[col_idx["orig_tx_cnt_1h"]] == 0
    assert r0[col_idx["orig_amt_sum_1h"]] == pytest.approx(0.0)
    assert r0[col_idx["orig_sec_since_prev_tx"]] is None
    assert len(str(r0[col_idx["orig_hash"]])) == 64
    assert r0[col_idx["orig_hash"]] != "C1"

    # Row 1: C1 second tx in same step 1 -> strictly sees Row 0 (PAYMENT) only!
    r1 = out_rows[1]
    assert r1[col_idx["is_fraud_eligible_type"]] is True
    assert r1[col_idx["orig_tx_cnt_1h"]] == 1
    assert r1[col_idx["orig_amt_sum_1h"]] == pytest.approx(100.0)
    assert r1[col_idx["orig_unique_dest_24h"]] == 1
    assert r1[col_idx["orig_amt_to_mean_ratio_24h"]] == pytest.approx(3.0)
    assert r1[col_idx["orig_sec_since_prev_tx"]] == 0

    # Row 2: step 2 -> C1 sees Row 0 + Row 1 (sum 400, mean 200, ratio 1.0), 2 unique dests.
    r2 = out_rows[2]
    assert r2[col_idx["orig_tx_cnt_1h"]] == 2
    assert r2[col_idx["orig_amt_sum_1h"]] == pytest.approx(400.0)
    assert r2[col_idx["orig_unique_dest_24h"]] == 2
    assert r2[col_idx["orig_amt_to_mean_ratio_24h"]] == pytest.approx(1.0)
    assert r2[col_idx["orig_sec_since_prev_tx"]] == 3600
    # C_mule saw Row 1 (same dest C_mule).
    assert r2[col_idx["dest_tx_cnt_24h"]] == 1
    assert r2[col_idx["dest_unique_orig_24h"]] == 1

    # Row 3: step 5, C2 -> C_mule: C_mule saw Row 1 + Row 2 from C1 (2 txs, 1 unique orig!).
    r3 = out_rows[3]
    assert r3[col_idx["hour_of_day"]] == 5
    assert r3[col_idx["dest_tx_cnt_24h"]] == 2
    assert r3[col_idx["dest_tx_cnt_all"]] == 2
    assert r3[col_idx["dest_amt_sum_24h"]] == pytest.approx(500.0)
    assert r3[col_idx["dest_unique_orig_24h"]] == 1
    assert r3[col_idx["dest_cashout_ratio_6h"]] == pytest.approx(0.0)
    assert r3[col_idx["dest_sec_since_prev_tx"]] == 3 * 3600

    # Row 4: step 30, amount == 0.0 -> outside 24h window from step 2 (28h gap).
    r4 = out_rows[4]
    assert r4[col_idx["is_zero_amount"]] is True
    assert r4[col_idx["log1p_amount"]] == pytest.approx(0.0)
    assert r4[col_idx["orig_tx_cnt_24h"]] == 0
    assert r4[col_idx["orig_sec_since_prev_tx"]] == 28 * 3600

    # Row 5: step 30, C3 -> C_new after Row 4's CASH_OUT(0.0) -> ratio = 1.0, dest_tx_cnt_24h = 1.
    r5 = out_rows[5]
    assert r5[col_idx["dest_tx_cnt_24h"]] == 1
    assert r5[col_idx["dest_cashout_ratio_6h"]] == pytest.approx(1.0)


def test_paysim_etl_validation_errors_and_cli(tmp_path: Path) -> None:
    """Verify required-column checks, non-empty salt check, and CLI execution."""
    bad_csv = tmp_path / "bad.csv"
    _write_paysim_csv(bad_csv, ["step", "type"], [[1, "PAYMENT"]])

    with pytest.raises(ValueError, match="missing required columns"):
        run_paysim_etl(bad_csv, tmp_path / "bad.parquet")

    good_csv = tmp_path / "good.csv"
    _write_paysim_csv(
        good_csv,
        ["step", "type", "amount", "nameOrig", "nameDest", "isFraud"],
        [[1, "TRANSFER", 10.0, "C1", "C2", 0]],
    )
    with pytest.raises(ValueError, match="salt"):
        run_paysim_etl(good_csv, tmp_path / "out.parquet", hash_salt="")

    cli_out = tmp_path / "cli_out.parquet"
    main(["--raw-csv", str(good_csv), "--output", str(cli_out)])
    assert cli_out.is_file()
