"""Feature ETL + SRP: Aggregates order-grain COD/RTO features with zero post-order leakage."""

from __future__ import annotations

import argparse
import os
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import duckdb
from duckdb import ColumnExpression, ConstantExpression, FunctionExpression

DEFAULT_HASH_SALT_ENV = "PAYMENT_PROJECT_HASH_SALT"
_DEFAULT_OFFLINE_SALT = "payment-project-offline-dev-salt-v1"
DEFAULT_MATURITY_DAYS = 10

REQUIRED_COD_INPUT_COLUMNS: tuple[str, ...] = (
    "order_id",
    "order_datetime",
    "customer_id",
    "payment_method",
    "order_status",
    "order_value",
    "amount_paid",
    "category",
    "item_total",
    "is_late_delivery",
    "is_returned",
    "shipped_datetime",
    "delivered_datetime",
)

CHECKOUT_ALLOWLIST_COLUMNS: tuple[str, ...] = (
    "order_id",
    "order_datetime",
    "customer_hash",
    "gender",
    "age",
    "city",
    "state",
    "region",
    "city_tier",
    "account_tenure_days",
    "is_plus_member",
    "sale_event",
    "device",
    "payment_method",
    "coupon_used",
    "coupon_discount",
    "shipping_fee",
    "cod_fee",
    "items_count",
    "order_value",
    "amount_paid",
    "primary_category",
    "unique_categories",
    "has_size_based_item",
    "min_product_rating",
    "avg_seller_rating",
    "fulfilled_by_mode",
    "has_seller_fulfilled_item",
    "promised_delivery_days_max",
    "courier_partner_mode",
)

HISTORICAL_FEATURE_COLUMNS: tuple[str, ...] = (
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

OFFLINE_ONLY_COD_COLUMNS: tuple[str, ...] = (
    "is_late_delivery",
    "order_status_raw",
    "order_status_canonical",
    "is_pre_shipment_cancelled",
    "is_mature_for_training",
    "is_cod_eligible_for_training",
    "y_rto",
)

# Static DuckDB SQL avoids string-interpolated queries (bandit B608 clean).
_CREATE_COD_ORDERS_TABLE_SQL = """
CREATE OR REPLACE TEMP TABLE cod_rto_orders_out AS
WITH item_prep AS (
    SELECT
        order_id::VARCHAR AS order_id,
        order_datetime::TIMESTAMP AS order_datetime,
        customer_id::VARCHAR AS customer_id,
        gender::VARCHAR AS gender,
        age::INTEGER AS age,
        city::VARCHAR AS city,
        state::VARCHAR AS state,
        region::VARCHAR AS region,
        city_tier::VARCHAR AS city_tier,
        signup_date::DATE AS signup_date,
        is_plus_member::BOOLEAN AS is_plus_member,
        sale_event::VARCHAR AS sale_event,
        device::VARCHAR AS device,
        payment_method::VARCHAR AS payment_method,
        coupon_used::BOOLEAN AS coupon_used,
        coupon_discount::DOUBLE AS coupon_discount,
        shipping_fee::DOUBLE AS shipping_fee,
        cod_fee::DOUBLE AS cod_fee,
        items_count::INTEGER AS items_count,
        order_value::DOUBLE AS order_value,
        amount_paid::DOUBLE AS amount_paid,
        category::VARCHAR AS category,
        is_size_based::BOOLEAN AS is_size_based,
        product_avg_rating::DOUBLE AS product_avg_rating,
        seller_rating::DOUBLE AS seller_rating,
        fulfilled_by::VARCHAR AS fulfilled_by,
        item_total::DOUBLE AS item_total,
        courier_partner::VARCHAR AS courier_partner,
        promised_delivery_days::INTEGER AS promised_delivery_days,
        shipped_datetime::TIMESTAMP AS shipped_datetime,
        delivered_datetime::TIMESTAMP AS delivered_datetime,
        CASE
            WHEN is_late_delivery IS NULL THEN NULL
            ELSE (is_late_delivery::DOUBLE >= 1.0)
        END::BOOLEAN AS is_late_delivery_bool,
        order_status::VARCHAR AS order_status_raw,
        is_returned::BOOLEAN AS is_returned_item,
        return_requested_date::DATE AS return_requested_date
    FROM cod_raw
),
order_grain AS (
    SELECT
        order_id,
        min(order_datetime) AS order_datetime,
        sha256(concat(?, any_value(customer_id))) AS customer_hash,
        any_value(customer_id) AS _customer_id,
        any_value(gender) AS gender,
        any_value(age) AS age,
        any_value(city) AS city,
        any_value(state) AS state,
        any_value(region) AS region,
        any_value(city_tier) AS city_tier,
        greatest(
            date_diff('day', min(signup_date), min(order_datetime)::DATE),
            0
        )::INTEGER AS account_tenure_days,
        bool_or(is_plus_member) AS is_plus_member,
        any_value(sale_event) AS sale_event,
        any_value(device) AS device,
        any_value(payment_method) AS payment_method,
        bool_or(coupon_used) AS coupon_used,
        max(coupon_discount) AS coupon_discount,
        max(shipping_fee) AS shipping_fee,
        max(cod_fee) AS cod_fee,
        coalesce(max(items_count), count(*)::INTEGER)::INTEGER AS items_count,
        max(order_value) AS order_value,
        max(amount_paid) AS amount_paid,
        arg_max(category, struct_pack(t := item_total, c := category)) AS primary_category,
        count(DISTINCT category)::INTEGER AS unique_categories,
        bool_or(is_size_based) AS has_size_based_item,
        min(product_avg_rating) AS min_product_rating,
        avg(seller_rating) AS avg_seller_rating,
        mode(fulfilled_by) AS fulfilled_by_mode,
        bool_or(fulfilled_by = 'Seller') AS has_seller_fulfilled_item,
        max(promised_delivery_days)::INTEGER AS promised_delivery_days_max,
        mode(courier_partner) AS courier_partner_mode,
        bool_or(is_late_delivery_bool) AS is_late_delivery,
        any_value(order_status_raw) AS order_status_raw,
        CASE
            WHEN any_value(order_status_raw) IN ('RTO (Returned to Origin)', 'RTO') THEN 'RTO'
            ELSE any_value(order_status_raw)
        END AS order_status_canonical,
        (
            any_value(order_status_raw) = 'Cancelled' OR min(shipped_datetime) IS NULL
        ) AS is_pre_shipment_cancelled,
        min(shipped_datetime) AS _shipped_datetime,
        max(delivered_datetime) AS _delivered_datetime,
        bool_or(is_returned_item) AS _any_returned,
        max(return_requested_date) AS _max_return_date
    FROM item_prep
    GROUP BY order_id
),
order_events AS (
    SELECT
        *,
        (order_status_canonical = 'RTO') AS _is_rto,
        (order_status_canonical = 'Cancelled') AS _is_cancelled,
        (payment_method = 'Cash on Delivery') AS _is_cod,
        -- Conservative timestamp when post-order outcome actually becomes observable.
        CASE
            WHEN order_status_canonical = 'RTO' THEN coalesce(
                _shipped_datetime + promised_delivery_days_max * INTERVAL '1' DAY,
                order_datetime + INTERVAL '5' DAY
            )
            ELSE _delivered_datetime
        END AS _rto_resolved_ts,
        CASE
            WHEN _any_returned THEN coalesce(
                _max_return_date::TIMESTAMP + INTERVAL '1' DAY,
                _delivered_datetime + INTERVAL '6' DAY
            )
            ELSE _delivered_datetime
        END AS _return_resolved_ts,
        CASE
            WHEN order_status_canonical = 'Cancelled'
                THEN order_datetime + INTERVAL '1' DAY
            ELSE coalesce(_shipped_datetime, order_datetime + INTERVAL '1' DAY)
        END AS _cancel_resolved_ts,
        (
            SELECT max(order_datetime) - (? * INTERVAL '1' DAY) FROM order_grain
        ) AS _maturity_cutoff_ts
    FROM order_grain
),
checkout_lags AS (
    SELECT
        *,
        count(*) OVER (
            PARTITION BY _customer_id ORDER BY order_datetime
            ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING
        )::INTEGER AS cust_prior_orders_cnt,
        sum(CASE WHEN _is_cod THEN 1 ELSE 0 END) OVER (
            PARTITION BY _customer_id ORDER BY order_datetime
            ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING
        )::INTEGER AS cust_prior_cod_orders_cnt,
        avg(CASE WHEN NOT _is_cod THEN 1.0 ELSE 0.0 END) OVER (
            PARTITION BY _customer_id ORDER BY order_datetime
            ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING
        )::DOUBLE AS cust_prior_prepaid_share,
        -- Macro rates use a 10-day safety lag so recent unmatured orders never leak.
        avg(CASE WHEN _is_cod AND NOT is_pre_shipment_cancelled THEN
            CASE WHEN _is_rto THEN 1.0 ELSE 0.0 END
        END) OVER (
            PARTITION BY city_tier ORDER BY order_datetime
            RANGE BETWEEN INTERVAL '90' DAY PRECEDING AND INTERVAL '10' DAY PRECEDING
        )::DOUBLE AS city_tier_prior_rto_rate_90d,
        avg(CASE WHEN _is_cod AND NOT is_pre_shipment_cancelled THEN
            CASE WHEN _is_rto THEN 1.0 ELSE 0.0 END
        END) OVER (
            PARTITION BY primary_category ORDER BY order_datetime
            RANGE BETWEEN INTERVAL '90' DAY PRECEDING AND INTERVAL '10' DAY PRECEDING
        )::DOUBLE AS category_prior_rto_rate_90d
    FROM order_events
),
customer_resolved_lags AS (
    SELECT
        cur.order_id,
        avg(
            CASE
                WHEN prev._is_cod
                    AND NOT prev.is_pre_shipment_cancelled
                    AND prev._rto_resolved_ts IS NOT NULL
                    AND prev._rto_resolved_ts >= cur.order_datetime - INTERVAL '90' DAY
                    AND prev._rto_resolved_ts < cur.order_datetime
                THEN CASE WHEN prev._is_rto THEN 1.0 ELSE 0.0 END
            END
        )::DOUBLE AS cust_prior_rto_rate_90d,
        avg(
            CASE
                WHEN prev._delivered_datetime IS NOT NULL
                    AND prev._return_resolved_ts IS NOT NULL
                    AND prev._return_resolved_ts >= cur.order_datetime - INTERVAL '90' DAY
                    AND prev._return_resolved_ts < cur.order_datetime
                THEN CASE WHEN prev._any_returned THEN 1.0 ELSE 0.0 END
            END
        )::DOUBLE AS cust_prior_return_rate_90d,
        avg(
            CASE
                WHEN prev._cancel_resolved_ts >= cur.order_datetime - INTERVAL '90' DAY
                    AND prev._cancel_resolved_ts < cur.order_datetime
                THEN CASE WHEN prev._is_cancelled THEN 1.0 ELSE 0.0 END
            END
        )::DOUBLE AS cust_prior_cancel_rate_90d,
        avg(
            CASE
                WHEN prev._delivered_datetime IS NOT NULL
                    AND prev.is_late_delivery IS NOT NULL
                    AND prev._delivered_datetime >= cur.order_datetime - INTERVAL '90' DAY
                    AND prev._delivered_datetime < cur.order_datetime
                THEN CASE WHEN prev.is_late_delivery THEN 1.0 ELSE 0.0 END
            END
        )::DOUBLE AS cust_prior_late_delivery_rate_90d
    FROM checkout_lags AS cur
    LEFT JOIN checkout_lags AS prev
        ON cur._customer_id = prev._customer_id
        AND prev.order_datetime < cur.order_datetime
    GROUP BY cur.order_id
)
SELECT
    c.order_id,
    c.order_datetime,
    c.customer_hash,
    c.gender,
    c.age,
    c.city,
    c.state,
    c.region,
    c.city_tier,
    c.account_tenure_days,
    c.is_plus_member,
    c.sale_event,
    c.device,
    c.payment_method,
    c.coupon_used,
    c.coupon_discount,
    c.shipping_fee,
    c.cod_fee,
    c.items_count,
    c.order_value,
    c.amount_paid,
    c.primary_category,
    c.unique_categories,
    c.has_size_based_item,
    c.min_product_rating,
    c.avg_seller_rating,
    c.fulfilled_by_mode,
    c.has_seller_fulfilled_item,
    c.promised_delivery_days_max,
    c.courier_partner_mode,
    coalesce(c.cust_prior_orders_cnt, 0)::INTEGER AS cust_prior_orders_cnt,
    coalesce(c.cust_prior_cod_orders_cnt, 0)::INTEGER AS cust_prior_cod_orders_cnt,
    c.cust_prior_prepaid_share,
    l.cust_prior_rto_rate_90d,
    l.cust_prior_return_rate_90d,
    l.cust_prior_cancel_rate_90d,
    l.cust_prior_late_delivery_rate_90d,
    c.city_tier_prior_rto_rate_90d,
    c.category_prior_rto_rate_90d,
    c.is_late_delivery,
    c.order_status_raw,
    c.order_status_canonical,
    c.is_pre_shipment_cancelled,
    (c.order_datetime <= c._maturity_cutoff_ts) AS is_mature_for_training,
    (
        c._is_cod
        AND NOT c.is_pre_shipment_cancelled
        AND (c.order_datetime <= c._maturity_cutoff_ts)
    ) AS is_cod_eligible_for_training,
    (CASE WHEN c._is_rto THEN 1 ELSE 0 END)::TINYINT AS y_rto
FROM checkout_lags AS c
JOIN customer_resolved_lags AS l ON c.order_id = l.order_id
ORDER BY c.order_datetime, c.order_id
"""


@dataclass(frozen=True)
class CodRtoEtlResult:
    """Summary counts and schema metadata from the COD/RTO order-grain ETL."""

    raw_item_rows: int
    order_rows: int
    mature_cod_training_rows: int
    mature_cod_rto_rows: int
    all_cod_rto_rows: int
    output_path: Path
    columns: tuple[str, ...]


def run_cod_rto_etl(
    raw_csv_path: Path,
    output_path: Path,
    *,
    maturity_days: int = DEFAULT_MATURITY_DAYS,
    hash_salt: str | None = None,
) -> CodRtoEtlResult:
    """Collapse raw COD/RTO order-item rows to order_id grain and compute lagged features."""
    if maturity_days < 0:
        raise ValueError("maturity_days must be non-negative.")
    salt = (
        hash_salt
        if hash_salt is not None
        else os.environ.get(DEFAULT_HASH_SALT_ENV, _DEFAULT_OFFLINE_SALT)
    )
    if not salt:
        raise ValueError("COD/RTO hash salt must not be empty.")

    conn = duckdb.connect(":memory:")
    try:
        raw_rel = conn.read_csv(str(raw_csv_path))
        col_set = set(raw_rel.columns)
        missing_required = [c for c in REQUIRED_COD_INPUT_COLUMNS if c not in col_set]
        if missing_required:
            raise ValueError(f"COD/RTO CSV missing required columns: {missing_required}")

        raw_item_rows = int(raw_rel.aggregate([FunctionExpression("count")]).fetchall()[0][0])
        conn.register("cod_raw", raw_rel)
        conn.execute(_CREATE_COD_ORDERS_TABLE_SQL, [salt, maturity_days])

        output_path.parent.mkdir(parents=True, exist_ok=True)
        conn.table("cod_rto_orders_out").to_parquet(
            str(output_path),
            compression="zstd",
            overwrite=True,
        )

        out_rel = conn.read_parquet(str(output_path))
        out_cols = tuple(out_rel.columns)
        if "customer_id" in out_cols:
            raise RuntimeError("Raw customer_id leaked into output Parquet.")

        type_map = {name: str(dtype) for name, dtype in zip(out_cols, out_rel.types, strict=True)}
        if type_map.get("is_late_delivery") != "BOOLEAN":
            raise RuntimeError(
                f"Expected is_late_delivery BOOLEAN, got {type_map.get('is_late_delivery')}."
            )

        order_rows = int(out_rel.aggregate([FunctionExpression("count")]).fetchall()[0][0])
        eligible_rel = out_rel.filter(
            ColumnExpression("is_cod_eligible_for_training") == ConstantExpression(True)
        )
        mature_cod_training_rows = int(
            eligible_rel.aggregate([FunctionExpression("count")]).fetchall()[0][0]
        )
        mature_cod_rto_rows = int(
            eligible_rel.filter(ColumnExpression("y_rto") == ConstantExpression(1))
            .aggregate([FunctionExpression("count")])
            .fetchall()[0][0]
        )
        all_cod_rto_rows = int(
            out_rel.filter(
                (ColumnExpression("payment_method") == ConstantExpression("Cash on Delivery"))
                & (ColumnExpression("y_rto") == ConstantExpression(1))
            )
            .aggregate([FunctionExpression("count")])
            .fetchall()[0][0]
        )
    finally:
        conn.close()

    return CodRtoEtlResult(
        raw_item_rows=raw_item_rows,
        order_rows=order_rows,
        mature_cod_training_rows=mature_cod_training_rows,
        mature_cod_rto_rows=mature_cod_rto_rows,
        all_cod_rto_rows=all_cod_rto_rows,
        output_path=output_path,
        columns=out_cols,
    )


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for the COD/RTO canonical ETL."""
    parser = argparse.ArgumentParser(description="Run canonical COD/RTO order-grain ETL.")
    parser.add_argument(
        "--raw-csv",
        type=Path,
        default=Path("data/raw/cod_rto/india_ecommerce_orders_returns.csv"),
        help="Path to read-only India e-commerce orders & returns CSV.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data/processed/cod_rto_orders.parquet"),
        help="Destination Parquet path (default: data/processed/cod_rto_orders.parquet).",
    )
    parser.add_argument(
        "--maturity-days",
        type=int,
        default=DEFAULT_MATURITY_DAYS,
        help="Right-censoring cutoff days before max(order_datetime) (default: 10).",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> None:
    """CLI entrypoint for COD/RTO order-grain ETL."""
    args = _parse_args(argv)
    result = run_cod_rto_etl(args.raw_csv, args.output, maturity_days=args.maturity_days)
    print(
        "COD/RTO ETL complete: "
        f"raw_items={result.raw_item_rows:,}, orders={result.order_rows:,}, "
        f"mature_cod_train={result.mature_cod_training_rows:,}, "
        f"mature_cod_rto={result.mature_cod_rto_rows:,}, all_cod_rto={result.all_cod_rto_rows:,}, "
        f"cols={len(result.columns)} -> {result.output_path}"
    )


if __name__ == "__main__":
    main()
