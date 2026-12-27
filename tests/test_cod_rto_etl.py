"""CI-safe unit tests for COD/RTO order-grain aggregation and point-in-time hygiene."""

from __future__ import annotations

import csv
from pathlib import Path

import duckdb
import pytest

from payment_project.data.cod_rto_etl import (
    CHECKOUT_ALLOWLIST_COLUMNS,
    HISTORICAL_FEATURE_COLUMNS,
    OFFLINE_ONLY_COD_COLUMNS,
    main,
    run_cod_rto_etl,
)


def _write_cod_csv(path: Path, headers: list[str], rows: list[list[object]]) -> None:
    """Write a synthetic COD/RTO orders & returns CSV."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(headers)
        writer.writerows(rows)


def _full_headers() -> list[str]:
    """Return full CSV header matching india_ecommerce_orders_returns.csv."""
    return [
        "order_id",
        "order_item_id",
        "order_datetime",
        "customer_id",
        "gender",
        "age",
        "city",
        "state",
        "region",
        "city_tier",
        "signup_date",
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
        "product_id",
        "category",
        "sub_category",
        "brand",
        "is_size_based",
        "product_avg_rating",
        "product_rating_count",
        "seller_id",
        "seller_rating",
        "fulfilled_by",
        "quantity",
        "mrp",
        "discount_pct",
        "selling_price",
        "item_total",
        "courier_partner",
        "promised_delivery_days",
        "shipped_datetime",
        "delivered_datetime",
        "actual_delivery_days",
        "is_late_delivery",
        "order_status",
        "cancel_reason",
        "item_status",
        "is_returned",
        "review_rating",
        "return_id",
        "return_requested_date",
        "days_to_return",
        "return_reason",
        "return_status",
        "refund_mode",
        "refund_amount",
        "refund_days",
    ]


def _make_row(
    order_id: str,
    item_id: int,
    order_dt: str,
    customer_id: str,
    payment_method: str,
    order_status: str,
    item_status: str,
    *,
    category: str = "Mobiles",
    item_total: float = 1000.0,
    fulfilled_by: str = "Seller",
    is_size_based: bool = False,
    shipped_dt: str = "2026-08-02 10:00:00",
    delivered_dt: str = "2026-08-04 10:00:00",
    is_late_delivery: object = 0.0,
    is_returned: bool = False,
    return_req_date: str = "",
) -> list[object]:
    """Construct a complete synthetic row with sensible defaults."""
    return [
        order_id,
        item_id,
        order_dt,
        customer_id,
        "Male",
        30,
        "Mumbai",
        "Maharashtra",
        "West",
        "Tier 1",
        "2025-01-01",
        False,
        "",
        "Android App",
        payment_method,
        False,
        0.0,
        0.0,
        10.0 if payment_method == "Cash on Delivery" else 0.0,
        1,
        item_total,
        item_total,
        "P001",
        category,
        "Smartphones",
        "BrandX",
        is_size_based,
        4.5,
        100,
        "S001",
        4.2,
        fulfilled_by,
        1,
        item_total,
        0.0,
        item_total,
        item_total,
        "Courier A",
        3,
        shipped_dt,
        delivered_dt,
        2.0 if delivered_dt else "",
        is_late_delivery,
        order_status,
        "Changed my mind" if order_status == "Cancelled" else "",
        item_status,
        is_returned,
        "",
        "RT1" if is_returned else "",
        return_req_date,
        2.0 if return_req_date else "",
        "Quality" if is_returned else "",
        "Approved" if is_returned else "",
        "Bank Transfer" if is_returned else "",
        item_total if is_returned else "",
        5.0 if is_returned else "",
    ]


def test_cod_rto_etl_order_grain_point_in_time_and_cutoff(tmp_path: Path) -> None:
    """Verify order_id collapsing, y_rto mapping, AS-OF outcome lags, and maturity cutoff."""
    raw_csv = tmp_path / "orders.csv"
    out_parquet = tmp_path / "processed" / "cod_rto_orders.parquet"

    rows = [
        # OD1 (2026-08-01, C1, COD, RTO): 2 items -> must collapse to 1 order row!
        # Shipped 2026-08-02 + promised 3d => RTO resolved 2026-08-05.
        _make_row(
            "OD1",
            1,
            "2026-08-01 10:00:00",
            "C1",
            "Cash on Delivery",
            "RTO (Returned to Origin)",
            "RTO",
            category="Books",
            item_total=200.0,
            fulfilled_by="Marketplace Warehouse",
            shipped_dt="2026-08-02 10:00:00",
            delivered_dt="",
            is_late_delivery="",
        ),
        _make_row(
            "OD1",
            2,
            "2026-08-01 10:00:00",
            "C1",
            "Cash on Delivery",
            "RTO (Returned to Origin)",
            "RTO",
            category="Mobiles",
            item_total=1500.0,
            fulfilled_by="Seller",
            is_size_based=True,
            shipped_dt="2026-08-02 10:00:00",
            delivered_dt="",
            is_late_delivery="",
        ),
        # OD2 (2026-08-03, C1, UPI, Delivered late on 2026-08-07):
        # At 2026-08-03 checkout, OD1's RTO (resolved 2026-08-05) is NOT known yet!
        _make_row(
            "OD2",
            1,
            "2026-08-03 10:00:00",
            "C1",
            "UPI",
            "Delivered",
            "Delivered",
            shipped_dt="2026-08-04 10:00:00",
            delivered_dt="2026-08-07 10:00:00",
            is_late_delivery=1.0,
        ),
        # OD3 (2026-08-10, C1, COD, Delivered):
        # At 2026-08-10, BOTH OD1 RTO (resolved Aug 5) and OD2 late UPI (resolved Aug 7) ARE known!
        _make_row(
            "OD3",
            1,
            "2026-08-10 10:00:00",
            "C1",
            "Cash on Delivery",
            "Delivered",
            "Delivered",
            shipped_dt="2026-08-11 10:00:00",
            delivered_dt="2026-08-13 10:00:00",
            is_late_delivery=0.0,
        ),
        # OD4 (2026-08-15, C2, COD, Cancelled): pre-shipment cancelled -> excluded from training.
        _make_row(
            "OD4",
            1,
            "2026-08-15 10:00:00",
            "C2",
            "Cash on Delivery",
            "Cancelled",
            "Cancelled",
            shipped_dt="",
            delivered_dt="",
            is_late_delivery="",
        ),
        # OD5 (2026-09-25, C1, COD, RTO): inside last 10 days before max (2026-09-30) -> immature!
        _make_row(
            "OD5",
            1,
            "2026-09-25 10:00:00",
            "C1",
            "Cash on Delivery",
            "RTO (Returned to Origin)",
            "RTO",
            shipped_dt="2026-09-26 10:00:00",
            delivered_dt="",
            is_late_delivery="",
        ),
        # OD6 (2026-09-30, C3, UPI, Delivered): anchor max date for 10-day cutoff.
        _make_row(
            "OD6",
            1,
            "2026-09-30 23:00:00",
            "C3",
            "UPI",
            "Delivered",
            "Delivered",
            shipped_dt="2026-10-01 08:00:00",
            delivered_dt="2026-10-03 12:00:00",
            is_late_delivery=0.0,
        ),
    ]
    _write_cod_csv(raw_csv, _full_headers(), rows)

    result = run_cod_rto_etl(raw_csv, out_parquet, maturity_days=10, hash_salt="cod-test-salt")
    assert result.raw_item_rows == 7
    assert result.order_rows == 6  # collapsed OD1 2 items -> 1 order
    assert result.mature_cod_training_rows == 2  # OD1 and OD3 (OD4 cancelled, OD5 immature)
    assert result.mature_cod_rto_rows == 1  # OD1 only
    assert result.all_cod_rto_rows == 2  # OD1 + immature OD5

    expected_cols = (
        CHECKOUT_ALLOWLIST_COLUMNS + HISTORICAL_FEATURE_COLUMNS + OFFLINE_ONLY_COD_COLUMNS
    )
    assert result.columns == expected_cols
    assert "customer_id" not in result.columns

    conn = duckdb.connect(":memory:")
    try:
        rel = conn.read_parquet(str(out_parquet))
        types = {n: str(t) for n, t in zip(rel.columns, rel.types, strict=True)}
        assert types["is_late_delivery"] == "BOOLEAN"
        out_rows = rel.fetchall()
    finally:
        conn.close()

    idx = {name: i for i, name in enumerate(result.columns)}
    by_id = {r[idx["order_id"]]: r for r in out_rows}

    # OD1: primary_category by highest item_total (Mobiles=1500 > Books=200), y_rto=1.
    od1 = by_id["OD1"]
    assert od1[idx["primary_category"]] == "Mobiles"
    assert od1[idx["unique_categories"]] == 2
    assert od1[idx["has_size_based_item"]] is True
    assert od1[idx["has_seller_fulfilled_item"]] is True
    assert od1[idx["is_late_delivery"]] is None
    assert od1[idx["order_status_canonical"]] == "RTO"
    assert od1[idx["y_rto"]] == 1
    assert od1[idx["cust_prior_orders_cnt"]] == 0
    assert od1[idx["cust_prior_rto_rate_90d"]] is None
    assert len(str(od1[idx["customer_hash"]])) == 64

    # OD2 (Aug 3): checkout sees 1 prior COD order, but OD1 RTO not resolved until Aug 5!
    od2 = by_id["OD2"]
    assert od2[idx["cust_prior_orders_cnt"]] == 1
    assert od2[idx["cust_prior_cod_orders_cnt"]] == 1
    assert od2[idx["cust_prior_prepaid_share"]] == pytest.approx(0.0)
    assert od2[idx["cust_prior_rto_rate_90d"]] is None

    # OD3 (Aug 10): sees 2 prior orders (1 COD, 1 UPI -> 50% prepaid share), RTO=1.0, late=1.0!
    od3 = by_id["OD3"]
    assert od3[idx["cust_prior_orders_cnt"]] == 2
    assert od3[idx["cust_prior_cod_orders_cnt"]] == 1
    assert od3[idx["cust_prior_prepaid_share"]] == pytest.approx(0.5)
    assert od3[idx["cust_prior_rto_rate_90d"]] == pytest.approx(1.0)
    assert od3[idx["cust_prior_late_delivery_rate_90d"]] == pytest.approx(1.0)
    assert od3[idx["is_cod_eligible_for_training"]] is True

    # OD4: pre-shipment cancelled.
    od4 = by_id["OD4"]
    assert od4[idx["is_pre_shipment_cancelled"]] is True
    assert od4[idx["is_cod_eligible_for_training"]] is False

    # OD5: immature late-September COD RTO excluded from training.
    od5 = by_id["OD5"]
    assert od5[idx["y_rto"]] == 1
    assert od5[idx["is_mature_for_training"]] is False
    assert od5[idx["is_cod_eligible_for_training"]] is False


def test_cod_rto_etl_validation_and_cli(tmp_path: Path) -> None:
    """Verify input validation errors and CLI execution."""
    bad_csv = tmp_path / "bad.csv"
    _write_cod_csv(bad_csv, ["order_id"], [["OD1"]])
    with pytest.raises(ValueError, match="missing required columns"):
        run_cod_rto_etl(bad_csv, tmp_path / "bad.parquet")

    good_csv = tmp_path / "good.csv"
    _write_cod_csv(
        good_csv,
        _full_headers(),
        [
            _make_row(
                "OD1",
                1,
                "2026-08-01 10:00:00",
                "C1",
                "Cash on Delivery",
                "Delivered",
                "Delivered",
            )
        ],
    )
    with pytest.raises(ValueError, match="non-negative"):
        run_cod_rto_etl(good_csv, tmp_path / "x.parquet", maturity_days=-1)
    with pytest.raises(ValueError, match="salt"):
        run_cod_rto_etl(good_csv, tmp_path / "x.parquet", hash_salt="")

    cli_out = tmp_path / "cli_cod.parquet"
    main(["--raw-csv", str(good_csv), "--output", str(cli_out), "--maturity-days", "5"])
    assert cli_out.is_file()
