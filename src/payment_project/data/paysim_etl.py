"""Out-of-core DuckDB ETL building leakage-free causal velocity and graph features from PaySim."""

from __future__ import annotations

import argparse
import os
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import duckdb
from duckdb import ColumnExpression, ConstantExpression, FunctionExpression

FORBIDDEN_PAYSIM_COLUMNS: tuple[str, ...] = (
    "oldbalanceOrg",
    "newbalanceOrig",
    "oldbalanceDest",
    "newbalanceDest",
    "isFlaggedFraud",
)
REQUIRED_PAYSIM_INPUT_COLUMNS: tuple[str, ...] = (
    "step",
    "type",
    "amount",
    "nameOrig",
    "nameDest",
    "isFraud",
)
DEFAULT_HASH_SALT_ENV = "PAYMENT_PROJECT_HASH_SALT"
_DEFAULT_OFFLINE_SALT = "payment-project-offline-dev-salt-v1"

# Static DuckDB SQL keeps zero raw SQL string interpolation (clean bandit B608).
_CREATE_PAYSIM_FEATURES_TABLE_SQL = """
CREATE OR REPLACE TEMP TABLE paysim_features_out AS
WITH projected AS (
    SELECT
        step::INTEGER AS step,
        type::VARCHAR AS tx_type,
        amount::DOUBLE AS amount,
        nameOrig::VARCHAR AS name_orig,
        nameDest::VARCHAR AS name_dest,
        isFraud::TINYINT AS is_fraud,
        row_number() OVER () AS event_seq
    FROM paysim_raw
),
window_parts AS (
    SELECT
        step,
        tx_type,
        amount,
        name_orig,
        name_dest,
        is_fraud,
        event_seq,
        -- Originator strictly prior hours [step - W, step - 1]
        count(*) OVER (
            PARTITION BY name_orig ORDER BY step RANGE BETWEEN 1 PRECEDING AND 1 PRECEDING
        ) AS orig_prev_cnt_1h,
        coalesce(sum(amount) OVER (
            PARTITION BY name_orig ORDER BY step RANGE BETWEEN 1 PRECEDING AND 1 PRECEDING
        ), 0.0) AS orig_prev_amt_1h,
        count(*) OVER (
            PARTITION BY name_orig ORDER BY step RANGE BETWEEN 6 PRECEDING AND 1 PRECEDING
        ) AS orig_prev_cnt_6h,
        count(*) OVER (
            PARTITION BY name_orig ORDER BY step RANGE BETWEEN 24 PRECEDING AND 1 PRECEDING
        ) AS orig_prev_cnt_24h,
        coalesce(sum(amount) OVER (
            PARTITION BY name_orig ORDER BY step RANGE BETWEEN 24 PRECEDING AND 1 PRECEDING
        ), 0.0) AS orig_prev_amt_24h,
        coalesce(list(name_dest) OVER (
            PARTITION BY name_orig ORDER BY step RANGE BETWEEN 24 PRECEDING AND 1 PRECEDING
        ), CAST([] AS VARCHAR[])) AS orig_prev_dests_24h,
        -- Originator strictly prior same-step events (event_seq < current)
        count(*) OVER (
            PARTITION BY name_orig, step ORDER BY event_seq
            ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING
        ) AS orig_same_step_cnt,
        coalesce(sum(amount) OVER (
            PARTITION BY name_orig, step ORDER BY event_seq
            ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING
        ), 0.0) AS orig_same_step_amt,
        coalesce(list(name_dest) OVER (
            PARTITION BY name_orig, step ORDER BY event_seq
            ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING
        ), CAST([] AS VARCHAR[])) AS orig_same_step_dests,
        lag(step) OVER (PARTITION BY name_orig ORDER BY step, event_seq) AS orig_prev_step,

        -- Destination strictly prior hours [step - W, step - 1]
        count(*) OVER (
            PARTITION BY name_dest ORDER BY step RANGE BETWEEN 6 PRECEDING AND 1 PRECEDING
        ) AS dest_prev_cnt_6h,
        sum(CASE WHEN tx_type = 'CASH_OUT' THEN 1 ELSE 0 END) OVER (
            PARTITION BY name_dest ORDER BY step RANGE BETWEEN 6 PRECEDING AND 1 PRECEDING
        ) AS dest_prev_co_6h,
        count(*) OVER (
            PARTITION BY name_dest ORDER BY step RANGE BETWEEN 24 PRECEDING AND 1 PRECEDING
        ) AS dest_prev_cnt_24h,
        coalesce(sum(amount) OVER (
            PARTITION BY name_dest ORDER BY step RANGE BETWEEN 24 PRECEDING AND 1 PRECEDING
        ), 0.0) AS dest_prev_amt_24h,
        coalesce(list(name_orig) OVER (
            PARTITION BY name_dest ORDER BY step RANGE BETWEEN 24 PRECEDING AND 1 PRECEDING
        ), CAST([] AS VARCHAR[])) AS dest_prev_origs_24h,
        -- Destination strictly prior same-step events & lifetime prior count
        count(*) OVER (
            PARTITION BY name_dest, step ORDER BY event_seq
            ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING
        ) AS dest_same_step_cnt,
        sum(CASE WHEN tx_type = 'CASH_OUT' THEN 1 ELSE 0 END) OVER (
            PARTITION BY name_dest, step ORDER BY event_seq
            ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING
        ) AS dest_same_step_co,
        coalesce(sum(amount) OVER (
            PARTITION BY name_dest, step ORDER BY event_seq
            ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING
        ), 0.0) AS dest_same_step_amt,
        coalesce(list(name_orig) OVER (
            PARTITION BY name_dest, step ORDER BY event_seq
            ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING
        ), CAST([] AS VARCHAR[])) AS dest_same_step_origs,
        count(*) OVER (
            PARTITION BY name_dest ORDER BY step, event_seq
            ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING
        ) AS dest_tx_cnt_all,
        lag(step) OVER (PARTITION BY name_dest ORDER BY step, event_seq) AS dest_prev_step
    FROM projected
),
combined AS (
    SELECT
        event_seq,
        step,
        (step % 24)::INTEGER AS hour_of_day,
        tx_type,
        amount,
        (amount = 0.0) AS is_zero_amount,
        ln(1.0 + greatest(amount, 0.0)) AS log1p_amount,
        sha256(concat(?, name_orig)) AS orig_hash,
        sha256(concat(?, name_dest)) AS dest_hash,
        (orig_prev_cnt_1h + orig_same_step_cnt)::INTEGER AS orig_tx_cnt_1h,
        (orig_prev_cnt_6h + orig_same_step_cnt)::INTEGER AS orig_tx_cnt_6h,
        (orig_prev_cnt_24h + orig_same_step_cnt)::INTEGER AS orig_tx_cnt_24h,
        (orig_prev_amt_1h + orig_same_step_amt)::DOUBLE AS orig_amt_sum_1h,
        (orig_prev_amt_24h + orig_same_step_amt)::DOUBLE AS orig_amt_sum_24h,
        (orig_prev_cnt_24h + orig_same_step_cnt) AS _orig_cnt_24h,
        (orig_prev_amt_24h + orig_same_step_amt) AS _orig_amt_24h,
        len(list_distinct(list_concat(orig_prev_dests_24h, orig_same_step_dests)))::INTEGER
            AS orig_unique_dest_24h,
        CASE
            WHEN orig_prev_step IS NULL THEN NULL
            ELSE ((step - orig_prev_step) * 3600)::INTEGER
        END AS orig_sec_since_prev_tx,
        (dest_prev_cnt_24h + dest_same_step_cnt)::INTEGER AS dest_tx_cnt_24h,
        dest_tx_cnt_all::INTEGER AS dest_tx_cnt_all,
        (dest_prev_amt_24h + dest_same_step_amt)::DOUBLE AS dest_amt_sum_24h,
        len(list_distinct(list_concat(dest_prev_origs_24h, dest_same_step_origs)))::INTEGER
            AS dest_unique_orig_24h,
        (
            coalesce(dest_prev_co_6h, 0) + coalesce(dest_same_step_co, 0)
        )::DOUBLE / NULLIF((dest_prev_cnt_6h + dest_same_step_cnt)::DOUBLE, 0.0)
            AS dest_cashout_ratio_6h,
        CASE
            WHEN dest_prev_step IS NULL THEN NULL
            ELSE ((step - dest_prev_step) * 3600)::INTEGER
        END AS dest_sec_since_prev_tx,
        (tx_type IN ('TRANSFER', 'CASH_OUT')) AS is_fraud_eligible_type,
        is_fraud
    FROM window_parts
)
SELECT
    step,
    hour_of_day,
    tx_type,
    amount,
    is_zero_amount,
    log1p_amount,
    orig_hash,
    dest_hash,
    orig_tx_cnt_1h,
    orig_tx_cnt_6h,
    orig_tx_cnt_24h,
    orig_amt_sum_1h,
    orig_amt_sum_24h,
    amount / NULLIF(
        CASE WHEN _orig_cnt_24h > 0 THEN _orig_amt_24h / _orig_cnt_24h ELSE NULL END,
        0.0
    ) AS orig_amt_to_mean_ratio_24h,
    orig_unique_dest_24h,
    orig_sec_since_prev_tx,
    dest_tx_cnt_24h,
    dest_tx_cnt_all,
    dest_amt_sum_24h,
    dest_unique_orig_24h,
    dest_cashout_ratio_6h,
    dest_sec_since_prev_tx,
    is_fraud_eligible_type,
    is_fraud
FROM combined
ORDER BY step, event_seq
"""


@dataclass(frozen=True)
class PaySimEtlResult:
    """Output metrics and schema summary from the PaySim canonical feature ETL."""

    total_rows: int
    eligible_rows: int
    fraud_rows: int
    zero_amount_rows: int
    output_path: Path
    columns: tuple[str, ...]


def run_paysim_etl(
    raw_csv_path: Path,
    output_path: Path,
    *,
    hash_salt: str | None = None,
) -> PaySimEtlResult:
    """Compute causal velocity/graph features across all PaySim rows and write Parquet."""
    salt = hash_salt if hash_salt is not None else os.environ.get(DEFAULT_HASH_SALT_ENV, _DEFAULT_OFFLINE_SALT)
    if not salt:
        raise ValueError("PaySim hash salt must not be empty.")

    conn = duckdb.connect(":memory:")
    try:
        raw_rel = conn.read_csv(str(raw_csv_path))
        col_set = set(raw_rel.columns)
        missing_required = [c for c in REQUIRED_PAYSIM_INPUT_COLUMNS if c not in col_set]
        if missing_required:
            raise ValueError(f"PaySim CSV missing required columns: {missing_required}")

        conn.register("paysim_raw", raw_rel)
        conn.execute(_CREATE_PAYSIM_FEATURES_TABLE_SQL, [salt, salt])

        output_path.parent.mkdir(parents=True, exist_ok=True)
        conn.table("paysim_features_out").to_parquet(
            str(output_path),
            compression="zstd",
            overwrite=True,
        )

        out_rel = conn.read_parquet(str(output_path))
        out_cols = tuple(out_rel.columns)
        leaked = sorted(set(FORBIDDEN_PAYSIM_COLUMNS) & set(out_cols))
        if leaked:
            raise RuntimeError(f"Leaky columns leaked into output Parquet: {leaked}")

        total_rows = int(out_rel.aggregate([FunctionExpression("count")]).fetchall()[0][0])
        eligible_rows = int(
            out_rel.filter(ColumnExpression("is_fraud_eligible_type") == ConstantExpression(True))
            .aggregate([FunctionExpression("count")])
            .fetchall()[0][0]
        )
        fraud_rows = int(
            out_rel.filter(ColumnExpression("is_fraud") == ConstantExpression(1))
            .aggregate([FunctionExpression("count")])
            .fetchall()[0][0]
        )
        zero_amount_rows = int(
            out_rel.filter(ColumnExpression("is_zero_amount") == ConstantExpression(True))
            .aggregate([FunctionExpression("count")])
            .fetchall()[0][0]
        )
    finally:
        conn.close()

    return PaySimEtlResult(
        total_rows=total_rows,
        eligible_rows=eligible_rows,
        fraud_rows=fraud_rows,
        zero_amount_rows=zero_amount_rows,
        output_path=output_path,
        columns=out_cols,
    )


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for PaySim canonical ETL."""
    parser = argparse.ArgumentParser(description="Run canonical PaySim causal feature ETL.")
    parser.add_argument(
        "--raw-csv",
        type=Path,
        default=Path("data/raw/paysim/PS_20174392719_1491204439457_log.csv"),
        help="Path to read-only PaySim CSV.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data/processed/paysim_features.parquet"),
        help="Destination Parquet path (default: data/processed/paysim_features.parquet).",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> None:
    """CLI entrypoint for PaySim causal feature ETL."""
    args = _parse_args(argv)
    result = run_paysim_etl(args.raw_csv, args.output)
    print(
        "PaySim ETL complete: "
        f"total_rows={result.total_rows:,}, eligible_rows={result.eligible_rows:,}, "
        f"fraud_rows={result.fraud_rows:,}, zero_amount_rows={result.zero_amount_rows:,}, "
        f"cols={len(result.columns)} -> {result.output_path}"
    )


if __name__ == "__main__":
    main()
