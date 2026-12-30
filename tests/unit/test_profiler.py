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


def test_npci_duplicate_content_banner_mismatch_and_hygiene(tmp_path: Path) -> None:
    """Detect normalized cross-series duplicates, banner typos, pct drift, and entity variants."""
    npci_dir = tmp_path / "npci"

    # Cross-series duplicate: different header casing, leading-zero %, and decimal float vs %.
    _create_workbook(
        npci_dir
        / "psp_performance"
        / "Ecosystem-Statistics-UPI-Top-15-psps-2026-Oct-Payee-PSP-Performance.xlsx",
        {
            "Sheet7": [
                ["UPI Payee PSP Performance (Oct'26)"],
                ["Sr. No.", "Payee PSP", "Total Volume (In Mn)", "Approved %", "BD %"],
                [1, "Axis Bank Ltd.", 5194.14, "91.33%", "8.51%"],
                [2, "NPCI\xa0BHIM Services Ltd", 75.1, "96.09%", "3.85%"],
            ]
        },
    )
    _create_workbook(
        npci_dir
        / "psp_performance"
        / "Ecosystem-Statistics-UPI-Top-15-psps-2026-Oct-Payer-PSP-Performance.xlsx",
        {
            "Sheet6": [
                ["UPI Payer PSP Performance (Oct'26)"],
                ["Sr. No.", "payer_psp", "total_volume_in_mn", "approved_percent", "bd_percent"],
                [1, "Axis Bank Ltd.", 5194.14, "91.33%", "08.51%"],
                [2, "NPCI BHIM Services Ltd", 75.1, 0.9609, "03.85%"],
            ]
        },
    )

    # Remitter banner month mismatch + comma numeric string + dash + entity variant + pct drift.
    _create_workbook(
        npci_dir
        / "remitter_banks"
        / "Ecosystem-Statistics-UPI-Top-50-member-performance-2026-May-Remitter.xlsx",
        {
            "Sheet20": [
                ["UPI Remitter Members (May'26)"],
                [
                    "Sr. No.",
                    "UPI Remitter Banks",
                    "Total Volume (In Mn)",
                    "Approved %",
                    "Reversals",
                ],
                ["1", "State Bank Of India", "6,439.49", 0.9118, "-"],
                ["2", "PhonePe", "100.00", 0.9500, "1.20"],
            ]
        },
    )
    _create_workbook(
        npci_dir
        / "remitter_banks"
        / "Ecosystem-Statistics-UPI-Top-50-member-performance-2026-Jul-Remitter.xlsx",
        {
            "Sheet20": [
                ["UPI Remitter Members (Jul'26)"],
                [
                    "Sr. No.",
                    "UPI Remitter Banks",
                    "Total Volume (In Mn)",
                    "Approved %",
                    "Reversals",
                ],
                [1, "State Bank of India", 6622.02, "90.29%", 21.13],
                [2, "PhonePe #", 105.00, "95.10%", 1.10],
            ]
        },
    )
    _create_workbook(
        npci_dir
        / "remitter_banks"
        / "Ecosystem-Statistics-UPI-Top-50-member-performance-2026-Aug-Remitter.xlsx",
        {
            "Sheet20": [
                ["UPI Remitter Members (Jul'26)"],
                [
                    "Sr. No.",
                    "UPI Remitter Banks",
                    "Total Volume (In Mn)",
                    "Approved %",
                    "Reversals",
                ],
                [1, "State Bank of India", 6845.84, "90.78%", 18.32],
                [2, "Google  Pay", 80.00, "94.00%", 0.50],
            ]
        },
    )

    by_folder = {s.subfolder: s for s in profile_npci_directory(npci_dir)}

    psp_anomalies = by_folder["psp_performance"].anomalies
    assert any(a.kind == "duplicate_content" for a in psp_anomalies)
    assert any(a.kind == "mixed_pct_format" for a in psp_anomalies)
    assert any(a.kind == "cell_hygiene" and "nbsp_cells=1" in a.detail for a in psp_anomalies)

    rem_summary = by_folder["remitter_banks"]
    banner_flags = [a for a in rem_summary.anomalies if a.kind == "banner_month_mismatch"]
    assert len(banner_flags) == 1
    assert "2026-Aug" in banner_flags[0].detail
    assert "Jul'26" in banner_flags[0].detail

    assert any(
        a.kind == "mixed_pct_format" and "2026-May" in a.filename for a in rem_summary.anomalies
    )
    assert any(
        a.kind == "cell_hygiene"
        and "comma_numeric_strings=1" in a.detail
        and "dash_placeholders=1" in a.detail
        for a in rem_summary.anomalies
    )
    assert any(
        a.kind == "cell_hygiene" and "double_space_entities=1" in a.detail
        for a in rem_summary.anomalies
    )

    variant_keys = {ev.canonical_key: ev.variants for ev in rem_summary.entity_variants}
    assert variant_keys["phonepe"] == ("PhonePe", "PhonePe #")
    assert variant_keys["state bank of india"] == ("State Bank Of India", "State Bank of India")


def test_profile_paysim_csv_deep_checks_and_classification(tmp_path: Path) -> None:
    """Verify PaySim stats, isFlaggedFraud overlap, amount==0.0 counts, and 5-way labels."""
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
        [2, "TRANSFER", 0.0, "C2", 0.0, 0.0, "C3", 0.0, 0.0, 1, 1],
        [5, "CASH_OUT", 1200.0, "C3", 1200.0, 0.0, "C4", 0.0, 1200.0, 1, 0],
        [5, "CASH_OUT", 0.0, "C5", 500.0, 500.0, "", 100.0, 100.0, 0, 0],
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
    assert profile.flagged_fraud_count == 1
    assert profile.flagged_fraud_overlap_count == 1
    assert profile.zero_amount_count == 2
    assert profile.zero_amount_fraud_count == 1

    nulls = {c.name: c.null_count for c in profile.columns}
    assert nulls["nameDest"] == 1
    assert nulls["amount"] == 0

    by_type = {item.tx_type: item for item in profile.type_breakdown}
    assert by_type["CASH_OUT"].row_count == 2
    assert by_type["CASH_OUT"].fraud_count == 1
    assert by_type["CASH_OUT"].fraud_rate_pct == pytest.approx(50.0)
    assert by_type["TRANSFER"].fraud_count == 1
    assert by_type["PAYMENT"].fraud_count == 0

    report_md = render_markdown_report(
        DataProfileReport(npci_subfolders=(), paysim=profile, cod_rto=None)
    )
    assert "`DROP_LEAKY_BALANCE`" in report_md
    assert "`DROP_RULE_FLAG`" in report_md
    assert "`ENTITY_ID`" in report_md
    assert "`TARGET`" in report_md
    assert "`BEHAVIORAL_FEATURE`" in report_md

    empty_csv = tmp_path / "paysim_empty.csv"
    _create_csv(empty_csv, headers, [])
    empty_profile = profile_paysim_csv(empty_csv)
    assert empty_profile.row_count == 0
    assert empty_profile.fraud_count == 0
    assert empty_profile.flagged_fraud_count == 0
    assert empty_profile.zero_amount_count == 0
    assert empty_profile.step_min is None


def test_profile_cod_rto_deep_checks_crosstab_and_right_censoring(tmp_path: Path) -> None:
    """Verify order grain, cross-tab, right-censoring, full categoricals, and type warnings."""
    csv_path = tmp_path / "india_ecommerce_orders_returns.csv"
    headers = [
        "order_id",
        "customer_id",
        "order_datetime",
        "shipped_datetime",
        "delivered_datetime",
        "return_requested_date",
        "is_late_delivery",
        "payment_method",
        "order_status",
        "item_status",
        "is_returned",
        "return_status",
        "return_reason",
    ]
    rows: list[list[object]] = [
        [
            "OD1",
            "C1",
            "2024-01-01 10:00:00",
            "2024-01-02 10:00:00",
            "",
            "",
            "",
            "Cash on Delivery",
            "RTO (Returned to Origin)",
            "RTO",
            False,
            "",
            "",
        ],
        [
            "OD1",
            "C1",
            "2024-01-01 10:00:00",
            "2024-01-02 10:00:00",
            "2024-01-04 10:00:00",
            "2024-01-06",
            0.0,
            "Cash on Delivery",
            "Partially Returned",
            "Returned",
            True,
            "Approved",
            "Size too small",
        ],
        [
            "OD2",
            "C2",
            "2024-03-15 12:30:00",
            "2024-03-16 12:30:00",
            "2024-03-18 12:30:00",
            "2024-03-20",
            1.0,
            "UPI",
            "Returned",
            "Returned",
            True,
            "Rejected",
            "Damaged",
        ],
        [
            "OD3",
            "C3",
            "2024-06-20 09:15:00",
            "2024-06-21 09:15:00",
            "2024-06-23 09:15:00",
            "",
            0.0,
            "EMI",
            "Delivered",
            "Delivered",
            False,
            "",
            "",
        ],
        [
            "OD4",
            "C2",
            "2024-09-30 23:50:00",
            "2024-10-01 08:00:00",
            "2024-10-07 20:00:00",
            "",
            1.0,
            "Wallet",
            "Delivered",
            "Delivered",
            False,
            "",
            "",
        ],
        [
            "OD5",
            "C4",
            "2024-09-29 10:00:00",
            "2024-09-30 10:00:00",
            "2024-10-02 10:00:00",
            "",
            0.0,
            "Credit Card",
            "Delivered",
            "Delivered",
            False,
            "",
            "",
        ],
        [
            "OD6",
            "C5",
            "2024-09-28 10:00:00",
            "2024-09-29 10:00:00",
            "2024-10-01 10:00:00",
            "",
            0.0,
            "Debit Card",
            "Delivered",
            "Delivered",
            False,
            "",
            "",
        ],
        [
            "OD7",
            "C6",
            "2024-09-27 10:00:00",
            "2024-09-28 10:00:00",
            "2024-09-30 10:00:00",
            "",
            0.0,
            "Pay Later",
            "Delivered",
            "Delivered",
            False,
            "",
            "",
        ],
    ]
    _create_csv(csv_path, headers, rows)

    profile = profile_cod_rto_csv(csv_path, top_k=3, full_display_threshold=20)
    assert profile.row_count == 8
    assert profile.distinct_orders == 7
    assert profile.distinct_customers == 6
    assert profile.overall_return_count == 2
    assert profile.overall_return_rate_pct == pytest.approx(25.0)
    assert profile.overall_rto_count == 1
    assert profile.overall_rto_rate_pct == pytest.approx(12.5)

    # Full distinct values displayed for <= 20 cardinality (all 7 payment methods, including EMI).
    cat_map = {c.column_name: c for c in profile.categorical_summaries}
    pm_values = dict(cat_map["payment_method"].top_values)
    assert cat_map["payment_method"].distinct_count == 7
    assert cat_map["payment_method"].truncated is False
    assert "EMI" in pm_values
    assert "order_id" not in cat_map
    assert "customer_id" not in cat_map

    # Order-level status breakdown.
    ord_status = dict(profile.order_status_breakdown)
    assert ord_status["Delivered"] == 5
    assert ord_status["RTO (Returned to Origin)"] == 1

    # Cross-tab proves is_returned=False on RTO and mixes Approved/Rejected on returned rows.
    xtab = {
        (r.order_status, r.is_returned, r.return_status): r.row_count
        for r in profile.status_return_crosstab
    }
    assert xtab[("RTO (Returned to Origin)", "False", "NULL")] == 1
    assert xtab[("Partially Returned", "True", "Approved")] == 1
    assert xtab[("Returned", "True", "Rejected")] == 1

    # Right-censoring and unexpected type warning detected.
    assert profile.right_censoring_warning is not None
    assert "2024-10-07 20:00:00" in profile.right_censoring_warning
    assert any("is_late_delivery" in w and "DOUBLE" in w for w in profile.type_warnings)
    assert "is_late_delivery" in profile.post_checkout_columns
    assert "return_status" in profile.post_checkout_columns

    # Truncation engages when distinct_count > full_display_threshold.
    trunc_profile = profile_cod_rto_csv(csv_path, top_k=3, full_display_threshold=5)
    trunc_pm = {c.column_name: c for c in trunc_profile.categorical_summaries}["payment_method"]
    assert trunc_pm.truncated is True
    assert len(trunc_pm.top_values) == 3

    pm_map = {p.payment_method: p for p in profile.payment_breakdowns}
    assert pm_map["Cash on Delivery"].total_rows == 2
    assert pm_map["Cash on Delivery"].returned_count == 1
    assert pm_map["Cash on Delivery"].rto_count == 1
    assert pm_map["Cash on Delivery"].rto_rate_pct == pytest.approx(50.0)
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
            "isFlaggedFraud",
        ],
        [[1, "TRANSFER", 100.0, 100.0, 0.0, 0.0, 0.0, 1, 0]],
    )
    _create_csv(
        raw_dir / "cod_rto" / "orders.csv",
        ["order_id", "payment_method", "order_status", "item_status", "is_returned"],
        [["OD1", "Cash on Delivery", "RTO (Returned to Origin)", "RTO", False]],
    )

    out_md = tmp_path / "docs" / "data_profile.md"
    report = write_data_profile_report(raw_dir, out_md)
    assert out_md.is_file()
    content = out_md.read_text(encoding="utf-8")
    assert "# PaymentProject Raw Data Profile" in content
    assert "DROP_LEAKY_BALANCE" in content
    assert "DROP_RULE_FLAG" in content
    assert "EXCLUDE_FROM_CHECKOUT_INFERENCE" in content
    assert "Cross-Tab: `order_status` x `is_returned`" in content
    assert "Return & RTO Rate by Payment Method" in content
    assert isinstance(report, DataProfileReport)

    cli_out = tmp_path / "docs" / "cli_profile.md"
    main(["--raw-dir", str(raw_dir), "--output", str(cli_out)])
    assert cli_out.is_file()

    empty_md = render_markdown_report(profile_raw_data(tmp_path / "nonexistent"))
    assert "_No PaySim CSV file found._" in empty_md
    assert "_No COD/RTO CSV file found._" in empty_md
