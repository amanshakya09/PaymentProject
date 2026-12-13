"""CI-safe unit tests for the read-only raw data profiler using synthetic tmp_path fixtures."""

from __future__ import annotations

import csv
from pathlib import Path

import openpyxl
import pytest

from payment_project.data.profiler import (
    LEAKY_PAYSIM_COLUMNS,
    DataProfileReport,
    main,
    profile_cod_rto_csv,
    profile_npci_directory,
    profile_npci_workbook,
    profile_paysim_csv,
    profile_raw_data,
    render_markdown_report,
    write_data_profile_report,
)


def _create_workbook(
    path: Path,
    sheets: dict[str, list[list[object]]],
) -> None:
    """Create a synthetic .xlsx workbook with specified sheet names and rows."""
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = openpyxl.Workbook()
    first = True
    for sheet_name, rows in sheets.items():
        ws = wb.active if first else wb.create_sheet(title=sheet_name)
        assert ws is not None
        if first:
            ws.title = sheet_name
            first = False
        for row in rows:
            ws.append(row)
    wb.save(path)
    wb.close()


def _create_csv(path: Path, headers: list[str], rows: list[list[object]]) -> None:
    """Create a synthetic UTF-8 CSV file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(headers)
        writer.writerows(rows)


def test_npci_header_detection_banner_merged_and_empty_sheets(tmp_path: Path) -> None:
    """Verify banner skipping, two-row merged headers, multi-banner, and empty sheets."""
    xlsx_path = tmp_path / "Ecosystem-Statistics-UPI-Upi-applications-2026-Aug.xlsx"
    _create_workbook(
        xlsx_path,
        {
            "Sheet12": [
                ["UPI Apps (August'26)"],
                ["Sr.No.", "Application Name", "Customer Initiated", None, "Total", None],
                [None, None, "Volume (Mn)", "Value (Cr)", "Volume (Mn)", "Value (Cr)"],
                [1, "PhonePe", 100.5, 200.25, 100.5, 200.25],
                [2, "Google Pay", 80.0, 150.0, 80.0, 150.0],
                [None, None, None, None, None, None],
            ],
            "MultiBanner": [
                ["Main Report Title"],
                ["Units: INR Crore"],
                ["Code", "Bank Name", "Approved %"],
                ["SBI", "State Bank of India", "91.50%"],
            ],
            "EmptySheet": [],
        },
    )

    profile = profile_npci_workbook(xlsx_path, subfolder="traffic_weights")
    assert profile.series == "Ecosystem-Statistics-UPI-Upi-applications"
    assert profile.month_label == "2026-Aug"
    assert len(profile.sheets) == 3

    merged = profile.sheets[0]
    assert merged.sheet_name == "Sheet12"
    assert merged.header_row_index == 2
    assert merged.sub_header_row_index == 3
    assert merged.data_row_count == 2
    assert merged.title_banner == "UPI Apps (August'26)"
    assert merged.columns == (
        "Sr.No.",
        "Application Name",
        "Customer Initiated - Volume (Mn)",
        "Customer Initiated - Value (Cr)",
        "Total - Volume (Mn)",
        "Total - Value (Cr)",
    )

    multi = profile.sheets[1]
    assert multi.header_row_index == 3
    assert multi.sub_header_row_index is None
    assert multi.columns == ("Code", "Bank Name", "Approved %")
    assert multi.data_row_count == 1
    assert multi.title_banner == "Main Report Title | Units: INR Crore"

    empty = profile.sheets[2]
    assert empty.header_row_index == 0
    assert empty.columns == ()
    assert empty.data_row_count == 0


def test_npci_schema_drift_missing_sheet_and_row_count_anomaly(tmp_path: Path) -> None:
    """Detect sheet rename, column mismatch, header shift, and anomalous row counts."""
    npci_dir = tmp_path / "npci"

    # Two consistent months (Aug, Sep) vs drifted Oct (Sheet1, dropped column, low row count).
    baseline_rows: list[list[object]] = [
        ["UPI Apps"],
        ["Sr.No.", "App", "On-us Transactions", None, "Total", None],
        [None, None, "Volume (Mn)", "Value (Cr)", "Volume (Mn)", "Value (Cr)"],
        [1, "AppA", 10.0, 100.0, 10.0, 100.0],
        [2, "AppB", 9.0, 90.0, 9.0, 90.0],
        [3, "AppC", 8.0, 80.0, 8.0, 80.0],
        [4, "AppD", 7.0, 70.0, 7.0, 70.0],
    ]
    _create_workbook(
        npci_dir / "traffic_weights" / "Ecosystem-Statistics-UPI-Upi-applications-2026-Aug.xlsx",
        {"Sheet12": baseline_rows},
    )
    _create_workbook(
        npci_dir / "traffic_weights" / "Ecosystem-Statistics-UPI-Upi-applications-2026-Sep.xlsx",
        {"Sheet12": baseline_rows},
    )
    _create_workbook(
        npci_dir / "traffic_weights" / "Ecosystem-Statistics-UPI-Upi-applications-2026-Oct.xlsx",
        {
            "Sheet1": [
                ["UPI Apps (October'26)"],
                ["Sr.No.", "App", "Total", None],
                [None, None, "Volume (Mn)", "Value (Cr)"],
                [1, "AppA", 11.0, 110.0],
            ]
        },
    )

    # Chargebacks with header-row shift and column-naming drift in June.
    _create_workbook(
        npci_dir / "chargebacks" / "Ecosystem-Statistics-UPI-Chargeback-2026-May.xlsx",
        {"Sheet15": [["SrNo", "Code", "CB Ratio"], [1, "YES", "0.001%"]]},
    )
    _create_workbook(
        npci_dir / "chargebacks" / "Ecosystem-Statistics-UPI-Chargeback-2026-Jul.xlsx",
        {"Sheet15": [["SrNo", "Code", "CB Ratio"], [1, "YES", "0.001%"]]},
    )
    _create_workbook(
        npci_dir / "chargebacks" / "Ecosystem-Statistics-UPI-Chargeback-2026-Jun.xlsx",
        {"Sheet15": [["Banner"], ["SrNo", "Code", "cb_ratio"], [1, "YES", "0.001%"]]},
    )

    summaries = profile_npci_directory(npci_dir)
    by_folder = {s.subfolder: s for s in summaries}

    assert by_folder["remitter_banks"].files == ()
    assert by_folder["psp_performance"].files == ()

    tw_anomalies = by_folder["traffic_weights"].anomalies
    tw_kinds = {(a.filename, a.kind) for a in tw_anomalies}
    assert ("Ecosystem-Statistics-UPI-Upi-applications-2026-Oct.xlsx", "sheet_mismatch") in tw_kinds
    assert (
        "Ecosystem-Statistics-UPI-Upi-applications-2026-Oct.xlsx",
        "column_mismatch",
    ) in tw_kinds
    assert (
        "Ecosystem-Statistics-UPI-Upi-applications-2026-Oct.xlsx",
        "row_count_anomaly",
    ) in tw_kinds

    cb_anomalies = by_folder["chargebacks"].anomalies
    cb_kinds = {(a.filename, a.kind) for a in cb_anomalies}
    assert ("Ecosystem-Statistics-UPI-Chargeback-2026-Jun.xlsx", "header_row_mismatch") in cb_kinds
    assert ("Ecosystem-Statistics-UPI-Chargeback-2026-Jun.xlsx", "column_mismatch") in cb_kinds


def test_profile_paysim_csv_summary_and_leaky_columns(tmp_path: Path) -> None:
    """Verify PaySim stats, null counts, fraud breakdown, and leaky column detection."""
    csv_path = tmp_path / "paysim_sample.csv"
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
        [1, "PAYMENT", 500.0, "C1", 1000.0, 500.0, "M1", 0.0, 0.0, 0, 0],
        [2, "TRANSFER", 1200.0, "C2", 1200.0, 0.0, "C3", 0.0, 0.0, 1, 0],
        [5, "CASH_OUT", 1200.0, "C3", 1200.0, 0.0, "C4", 0.0, 1200.0, 1, 0],
        [5, "CASH_OUT", 200.0, "C5", 500.0, 300.0, "", 100.0, 300.0, 0, 0],
    ]
    _create_csv(csv_path, headers, rows)

    profile = profile_paysim_csv(csv_path)
    assert profile.row_count == 4
    assert profile.step_min == 1
    assert profile.step_max == 5
    assert profile.fraud_count == 2
    assert profile.fraud_rate_pct == pytest.approx(50.0)
    assert profile.leaky_columns_present == LEAKY_PAYSIM_COLUMNS
    assert profile.leaky_columns_missing == ()

    nulls = {c.name: c.null_count for c in profile.columns}
    assert nulls["nameDest"] == 1
    assert nulls["amount"] == 0

    by_type = {item.tx_type: item for item in profile.type_breakdown}
    assert by_type["CASH_OUT"].row_count == 2
    assert by_type["CASH_OUT"].fraud_count == 1
    assert by_type["CASH_OUT"].fraud_rate_pct == pytest.approx(50.0)
    assert by_type["TRANSFER"].fraud_count == 1
    assert by_type["PAYMENT"].fraud_count == 0

    empty_csv = tmp_path / "paysim_empty.csv"
    _create_csv(empty_csv, headers, [])
    empty_profile = profile_paysim_csv(empty_csv)
    assert empty_profile.row_count == 0
    assert empty_profile.fraud_count == 0
    assert empty_profile.step_min is None


def test_profile_cod_rto_csv_summary_and_payment_breakdown(tmp_path: Path) -> None:
    """Verify COD/RTO schema, date bounds, categoricals, and return/RTO breakdowns."""
    csv_path = tmp_path / "india_ecommerce_orders_returns.csv"
    headers = [
        "order_id",
        "customer_id",
        "order_datetime",
        "payment_method",
        "item_status",
        "is_returned",
        "return_reason",
    ]
    rows: list[list[object]] = [
        ["OD1", "C1", "2024-01-01 10:00:00", "Cash on Delivery", "RTO", False, ""],
        [
            "OD1",
            "C1",
            "2024-01-01 10:00:00",
            "Cash on Delivery",
            "Returned",
            True,
            "Size too small",
        ],
        ["OD2", "C2", "2024-03-15 12:30:00", "Cash on Delivery", "Delivered", False, ""],
        ["OD3", "C3", "2024-06-20 09:15:00", "UPI", "Delivered", False, ""],
        ["OD4", "C2", "2024-12-31 23:59:00", "UPI", "Returned", True, "Damaged"],
    ]
    _create_csv(csv_path, headers, rows)

    profile = profile_cod_rto_csv(csv_path)
    assert profile.row_count == 5
    assert profile.distinct_orders == 4
    assert profile.distinct_customers == 3
    assert profile.overall_return_count == 2
    assert profile.overall_return_rate_pct == pytest.approx(40.0)
    assert profile.overall_rto_count == 1
    assert profile.overall_rto_rate_pct == pytest.approx(20.0)

    nulls = {c.name: c.null_count for c in profile.columns}
    assert nulls["return_reason"] == 3

    date_map = {d.column_name: d for d in profile.date_ranges}
    assert date_map["order_datetime"].min_value == "2024-01-01 10:00:00"
    assert date_map["order_datetime"].max_value == "2024-12-31 23:59:00"

    cat_names = {c.column_name for c in profile.categorical_summaries}
    assert "payment_method" in cat_names
    assert "item_status" in cat_names
    assert "order_id" not in cat_names
    assert "customer_id" not in cat_names

    pm_map = {p.payment_method: p for p in profile.payment_breakdowns}
    assert pm_map["Cash on Delivery"].total_rows == 3
    assert pm_map["Cash on Delivery"].returned_count == 1
    assert pm_map["Cash on Delivery"].rto_count == 1
    assert pm_map["Cash on Delivery"].rto_rate_pct == pytest.approx(100.0 / 3.0)
    assert pm_map["UPI"].total_rows == 2
    assert pm_map["UPI"].returned_count == 1
    assert pm_map["UPI"].rto_count == 0


def test_end_to_end_markdown_report_and_cli_entrypoint(tmp_path: Path) -> None:
    """Test full raw directory profiling, Markdown rendering, and CLI entrypoint."""
    raw_dir = tmp_path / "raw"
    _create_workbook(
        raw_dir / "npci" / "remitter_banks" / "remitter_2026-May.xlsx",
        {"Sheet20": [["UPI Remitter"], ["Sr. No.", "Bank"], [1, "SBI"]]},
    )
    _create_csv(
        raw_dir / "paysim" / "PS_sample.csv",
        [
            "step",
            "type",
            "amount",
            "oldbalanceOrg",
            "newbalanceOrig",
            "oldbalanceDest",
            "newbalanceDest",
            "isFraud",
        ],
        [[1, "TRANSFER", 100.0, 100.0, 0.0, 0.0, 0.0, 1]],
    )
    _create_csv(
        raw_dir / "cod_rto" / "orders.csv",
        ["order_id", "payment_method", "item_status", "is_returned"],
        [["OD1", "Cash on Delivery", "RTO", False]],
    )

    out_md = tmp_path / "docs" / "data_profile.md"
    report = write_data_profile_report(raw_dir, out_md)
    assert out_md.is_file()
    content = out_md.read_text(encoding="utf-8")
    assert "# PaymentProject Raw Data Profile" in content
    assert "DROP_BEFORE_TRAINING" in content
    assert "Return & RTO Rate by Payment Method" in content
    assert isinstance(report, DataProfileReport)

    # Verify CLI entrypoint writes output when invoked with explicit flags.
    cli_out = tmp_path / "docs" / "cli_profile.md"
    main(["--raw-dir", str(raw_dir), "--output", str(cli_out)])
    assert cli_out.is_file()

    # Verify empty report renders cleanly without crashing.
    empty_md = render_markdown_report(profile_raw_data(tmp_path / "nonexistent"))
    assert "_No PaySim CSV file found._" in empty_md
    assert "_No COD/RTO CSV file found._" in empty_md
