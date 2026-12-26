"""CI-safe unit tests for canonical NPCI Excel -> Parquet ETL."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import duckdb
import openpyxl
import pytest

from payment_project.data.npci_etl import (
    canonicalize_entity_name,
    main,
    normalize_int_value,
    normalize_numeric_value,
    normalize_rate_value,
    parse_report_month_from_filename,
    run_npci_etl,
)


def _write_xlsx(path: Path, sheets: dict[str, list[list[object]]]) -> None:
    """Write a synthetic .xlsx workbook for ETL tests."""
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = openpyxl.Workbook()
    first = True
    for name, rows in sheets.items():
        ws = wb.active if first else wb.create_sheet(title=name)
        assert ws is not None
        if first:
            ws.title = name
            first = False
        for row in rows:
            ws.append(row)
    wb.save(path)
    wb.close()


def test_npci_normalization_and_filename_month_helpers() -> None:
    """Verify strict filename date parsing, comma/dash/rate normalization, and entity casing."""
    assert parse_report_month_from_filename("Ecosystem-Statistics-UPI-2026-Aug.xlsx") == date(
        2026, 8, 1
    )
    with pytest.raises(ValueError, match="report_month"):
        parse_report_month_from_filename("no_date_here.xlsx")

    assert normalize_numeric_value("29,82,355.95") == pytest.approx(2982355.95)
    assert normalize_numeric_value("-") is None
    assert normalize_numeric_value(None) is None
    assert normalize_int_value("1,250") == 1250
    assert normalize_int_value("-") is None
    with pytest.raises(ValueError, match="integer-valued"):
        normalize_int_value(12.34)

    assert normalize_rate_value("87.68%") == pytest.approx(0.8768)
    assert normalize_rate_value("08.51%") == pytest.approx(0.0851)
    assert normalize_rate_value(0.8768) == pytest.approx(0.8768)
    assert normalize_rate_value("-") is None
    with pytest.raises(ValueError, match="outside"):
        normalize_rate_value(1.25)

    assert canonicalize_entity_name("PhonePe #") == "PhonePe"
    assert canonicalize_entity_name("Google  Pay #") == "Google Pay"
    assert canonicalize_entity_name("State Bank Of India") == "State Bank of India"
    assert canonicalize_entity_name("STATE BANK OF INDIA") == "State Bank of India"
    assert canonicalize_entity_name("Hdfc Bank Ltd.") == "HDFC Bank Ltd."
    assert canonicalize_entity_name("CheQ #") == "CheQ"
    assert canonicalize_entity_name("Cheq") == "CheQ"
    assert canonicalize_entity_name("super.money #") == "super.money"
    assert (
        canonicalize_entity_name("NPCI\xa0BHIM Services Ltd\xa0(NBSL)")
        == "NPCI BHIM Services Ltd (NBSL)"
    )


def test_run_npci_etl_quarantine_schema_drift_and_parquet_outputs(tmp_path: Path) -> None:
    """Verify full NPCI ETL across drifted schemas, duplicates, banner mismatch, and Parquet."""
    raw_npci = tmp_path / "raw" / "npci"
    out_dir = tmp_path / "processed" / "npci"

    # 1. remitter_banks: May (8 cols, comma/dash), Aug (Jul banner mismatch), Sep (10 cols UDIR).
    _write_xlsx(
        raw_npci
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
                    "BD %",
                    "TD%",
                    "Total Debit Reversal Count (In Mn)",
                    "Debit Reversal Success %",
                ],
                ["1", "State Bank Of India", "6,439.49", "91.18%", "8.65%", "0.17%", "-", "97.96%"],
            ]
        },
    )
    _write_xlsx(
        raw_npci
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
                    "BD %",
                    "TD%",
                    "Total Debit Reversal Count (In Mn)",
                    "Debit Reversal Success %",
                ],
                [1, "State Bank of India", 6845.84, "90.78%", "9.11%", "0.10%", 18.32, "96.60%"],
            ]
        },
    )
    _write_xlsx(
        raw_npci
        / "remitter_banks"
        / "Ecosystem-Statistics-UPI-Top-50-member-performance-2026-Sep-Remitter.xlsx",
        {
            "Sheet20": [
                ["UPI Remitter Members (Sep'26)"],
                [
                    "Sr. No.",
                    "UPI Remitter Banks",
                    "Total Volume (In Mn)",
                    "Approved %",
                    "BD %",
                    "TD%",
                    "Total Debit Reversal Count (In Mn)",
                    "Debit Reversal Success %",
                    "UDIR Auto Update SR%",
                    "UDIR Refund SR%",
                ],
                [
                    1,
                    "HDFC Bank Ltd.",
                    1737.56,
                    "93.07%",
                    "6.92%",
                    "0.01%",
                    3.34,
                    "98.32%",
                    "97.35%",
                    "96.25%",
                ],
            ]
        },
    )

    # 2. psp_performance: May Payee (decimal floats), Oct Payee vs Oct Payer duplicate.
    _write_xlsx(
        raw_npci
        / "psp_performance"
        / "Ecosystem-Statistics-UPI-Top-15-psps-2026-May-Payee-PSP-Performance.xlsx",
        {
            "Sheet7": [
                ["UPI Payee PSP Performance (May'26)"],
                ["Sr. No.", "Payee PSP", "Total Volume (In Mn)", "Approved %", "BD %", "TD %"],
                [1, "Yes Bank Ltd.", 13558.39, 0.8768, 0.1225, 0.0007],
            ]
        },
    )
    _write_xlsx(
        raw_npci
        / "psp_performance"
        / "Ecosystem-Statistics-UPI-Top-15-psps-2026-Oct-Payee-PSP-Performance.xlsx",
        {
            "Sheet7": [
                ["UPI Payee PSP Performance (Oct'26)"],
                ["Sr. No.", "Payee PSP", "Total Volume (In Mn)", "Approved %", "BD %", "TD %"],
                [1, "Yes Bank Ltd.", 14861.44, "87.03%", "12.81%", "0.16%"],
            ]
        },
    )
    _write_xlsx(
        raw_npci
        / "psp_performance"
        / "Ecosystem-Statistics-UPI-Top-15-psps-2026-Oct-Payer-PSP-Performance.xlsx",
        {
            "Sheet6": [
                ["UPI Payer PSP Performance (Oct'26)"],
                [
                    "Sr. No.",
                    "payer_psp",
                    "total_volume_in_mn",
                    "approved_percent",
                    "bd_percent",
                    "td_percent",
                ],
                [1, "Yes Bank Ltd.", 14861.44, "87.03%", "12.81%", "0.16%"],
            ]
        },
    )

    # 3. chargebacks: May vs Oct duplicate, plus June snake_case schema drift.
    cb_may_rows: list[list[object]] = [
        [
            "SrNo",
            "Code",
            "Beneficiary Bank",
            "Total Txns during the month",
            "CB Ratio",
            "Chargebacks Received during the month",
            "Chargebacks Accepted during the month",
            "Re-presentment Raised during the month",
        ],
        [1, "YES", "YES BANK PHONEPE", 4985457593, "0.000%", 18411, 1995, 16416],
    ]
    _write_xlsx(
        raw_npci / "chargebacks" / "Ecosystem-Statistics-UPI-Chargeback-2026-May.xlsx",
        {"Sheet15": cb_may_rows},
    )
    _write_xlsx(
        raw_npci / "chargebacks" / "Ecosystem-Statistics-UPI-Chargeback-2026-Oct.xlsx",
        {"Sheet15": cb_may_rows},
    )
    _write_xlsx(
        raw_npci / "chargebacks" / "Ecosystem-Statistics-UPI-Chargeback-2026-Jun.xlsx",
        {
            "Sheet15": [
                [
                    "SrNo",
                    "Code",
                    "Beneficiary Bank",
                    "total_txns_during_the_month",
                    "cb_ratio",
                    "chargebacks_received_during_the_month",
                    "chargebacks_accepted_during_the_month",
                    "representment_raised_during_the_month",
                ],
                [1, "SBI", "State Bank of India", 2172871556, "0.001%", 7066, 1605, 5461],
            ]
        },
    )

    # 4. traffic_weights: P2P/P2M Indian commas + UPI Apps Aug (Sheet12) vs Oct (Sheet1).
    _write_xlsx(
        raw_npci
        / "traffic_weights"
        / "Ecosystem-Statistics-UPI-P2p-and-p2m-transactions-2026-May.xlsx",
        {
            "Sheet3": [
                ["UPI P2P and P2M Transactions"],
                ["Month", "Total", None, "P2P", None, "P2M", None],
                [
                    None,
                    "Volume (Mn)",
                    "Value (Cr)",
                    "Volume (Mn)",
                    "Value (Cr)",
                    "Volume (Mn)",
                    "Value (Cr)",
                ],
                [
                    "May-26",
                    "23,201.93",
                    "29,90,424.21",
                    "8,480.63",
                    "21,17,966.16",
                    "14,721.30",
                    "8,72,458.05",
                ],
            ]
        },
    )
    _write_xlsx(
        raw_npci / "traffic_weights" / "Ecosystem-Statistics-UPI-Upi-applications-2026-Aug.xlsx",
        {
            "Sheet12": [
                ["UPI Apps (August'26)"],
                [
                    "Sr.No.",
                    "Application Name",
                    "Customer Initiated Transactions",
                    None,
                    "B2C Transactions",
                    None,
                    "B2B Transactions",
                    None,
                    "On-us Transactions",
                    None,
                    "Total",
                    None,
                ],
                [
                    None,
                    None,
                    "Volume (Mn)",
                    "Value (Cr)",
                    "Volume (Mn)",
                    "Value (Cr)",
                    "Volume (Mn)",
                    "Value (Cr)",
                    "Volume (Mn)",
                    "Value (Cr)",
                    "Volume (Mn)",
                    "Value (Cr)",
                ],
                [
                    1,
                    "PhonePe #",
                    11185.1,
                    1426253.67,
                    "0.00",
                    "0.00",
                    "0.00",
                    "0.00",
                    0,
                    0,
                    11185.1,
                    1426253.67,
                ],
            ]
        },
    )
    _write_xlsx(
        raw_npci / "traffic_weights" / "Ecosystem-Statistics-UPI-Upi-applications-2026-Oct.xlsx",
        {
            "EmptyLeading": [],
            "Sheet1": [
                ["UPI Apps (October'26)"],
                [
                    "Sr.No.",
                    "Application Name",
                    "Customer Initiated Transactions",
                    None,
                    "B2C Transactions",
                    None,
                    "B2B Transactions",
                    None,
                    "Total",
                    None,
                ],
                [
                    None,
                    None,
                    "Volume (Mn)",
                    "Value (Cr)",
                    "Volume (Mn)",
                    "Value (Cr)",
                    "Volume (Mn)",
                    "Value (Cr)",
                    "Volume (Mn)",
                    "Value (Cr)",
                ],
                [1, "PhonePe #", 11476.5, 1493906.99, 0, 0, 0, 0, 11476.5, 1493906.99],
            ],
        },
    )

    result = run_npci_etl(raw_npci, out_dir)
    assert result.remitter_rows == 3
    assert result.psp_rows == 2  # Oct-Payer quarantined
    assert result.chargeback_rows == 2  # Oct chargeback quarantined
    assert result.p2p_p2m_rows == 1
    assert result.upi_apps_rows == 2
    assert result.quarantined_files == 2

    conn = duckdb.connect(":memory:")
    try:
        rem = conn.read_parquet(str(out_dir / "npci_remitter_banks.parquet")).fetchall()
        rem_by_month = {r[0]: r for r in rem}
        assert date(2026, 8, 1) in rem_by_month  # Parsed from filename, not Jul banner!
        assert rem_by_month[date(2026, 5, 1)][1] == "State Bank of India"
        assert rem_by_month[date(2026, 5, 1)][3] == pytest.approx(0.9118)
        assert rem_by_month[date(2026, 5, 1)][6] is None  # '-' dash -> NULL
        assert rem_by_month[date(2026, 9, 1)][8] == pytest.approx(0.9735)

        psp = conn.read_parquet(str(out_dir / "npci_psp_performance.parquet")).fetchall()
        assert len(psp) == 2
        assert all(r[1] == "PAYEE" for r in psp)
        assert psp[0][4] == pytest.approx(0.8768)

        cb = conn.read_parquet(str(out_dir / "npci_chargebacks.parquet")).fetchall()
        assert {r[0] for r in cb} == {date(2026, 5, 1), date(2026, 6, 1)}

        p2p = conn.read_parquet(str(out_dir / "npci_traffic_p2p_p2m.parquet")).fetchall()
        assert p2p[0][2] == pytest.approx(2990424.21)

        apps = conn.read_parquet(str(out_dir / "npci_upi_apps.parquet")).fetchall()
        apps_by_month = {r[0]: r for r in apps}
        assert apps_by_month[date(2026, 8, 1)][1] == "PhonePe"
        assert apps_by_month[date(2026, 8, 1)][8] == pytest.approx(0.0)
        assert apps_by_month[date(2026, 10, 1)][8] is None  # On-us dropped in Oct

        quarantine = conn.read_parquet(str(out_dir / "npci_quarantine_manifest.parquet")).fetchall()
        q_files = {(r[0], r[1], r[2]) for r in quarantine}
        assert (
            "chargebacks",
            "Ecosystem-Statistics-UPI-Chargeback-2026-Oct.xlsx",
            "Ecosystem-Statistics-UPI-Chargeback-2026-May.xlsx",
        ) in q_files
        assert (
            "psp_performance",
            "Ecosystem-Statistics-UPI-Top-15-psps-2026-Oct-Payer-PSP-Performance.xlsx",
            "Ecosystem-Statistics-UPI-Top-15-psps-2026-Oct-Payee-PSP-Performance.xlsx",
        ) in q_files
    finally:
        conn.close()


def test_run_npci_etl_empty_dirs_and_cli(tmp_path: Path) -> None:
    """Verify empty NPCI root writes empty typed Parquet tables via CLI."""
    empty_raw = tmp_path / "empty_npci"
    out_dir = tmp_path / "empty_out"
    main(["--raw-dir", str(empty_raw), "--output-dir", str(out_dir)])
    assert (out_dir / "npci_remitter_banks.parquet").is_file()
    assert (out_dir / "npci_quarantine_manifest.parquet").is_file()
