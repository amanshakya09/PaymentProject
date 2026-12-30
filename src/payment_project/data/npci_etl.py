"""Canonical ETL + SRP: Converts read-only NPCI Excel files into normalized Parquet tables."""

from __future__ import annotations

import argparse
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

import duckdb
import openpyxl

from payment_project.data.profiler import (
    NPCI_SUBFOLDERS,
    ParsedNpciSheet,
    _clean_cell_text,
    _extract_series_and_month,
    _month_sort_key,
    _parse_month_number,
    parse_npci_sheet,
)

_REMITTER_ALIASES: dict[str, str] = {
    "sr. no.": "sr_no",
    "sr.no.": "sr_no",
    "srno": "sr_no",
    "upi remitter banks": "bank_name",
    "total volume (in mn)": "total_volume_mn",
    "approved %": "approved_rate",
    "bd %": "bd_rate",
    "td%": "td_rate",
    "td %": "td_rate",
    "total debit reversal count (in mn)": "debit_reversal_count_mn",
    "debit reversal success %": "debit_reversal_sr",
    "udir auto update sr%": "udir_auto_update_sr",
    "udir auto update sr %": "udir_auto_update_sr",
    "udir refund sr%": "udir_refund_sr",
    "udir refund sr %": "udir_refund_sr",
}

_PSP_ALIASES: dict[str, str] = {
    "sr. no.": "sr_no",
    "sr.no.": "sr_no",
    "srno": "sr_no",
    "payee psp": "psp_name",
    "payer_psp": "psp_name",
    "payer psp": "psp_name",
    "total volume (in mn)": "total_volume_mn",
    "total_volume_in_mn": "total_volume_mn",
    "approved %": "approved_rate",
    "approved_percent": "approved_rate",
    "bd %": "bd_rate",
    "bd_percent": "bd_rate",
    "td %": "td_rate",
    "td_percent": "td_rate",
}

_CHARGEBACK_ALIASES: dict[str, str] = {
    "srno": "sr_no",
    "sr. no.": "sr_no",
    "sr.no.": "sr_no",
    "code": "bank_code",
    "beneficiary bank": "bank_name",
    "total txns during the month": "total_txns",
    "total_txns_during_the_month": "total_txns",
    "cb ratio": "cb_ratio",
    "cb_ratio": "cb_ratio",
    "chargebacks received during the month": "cb_received",
    "chargebacks_received_during_the_month": "cb_received",
    "chargebacks accepted during the month": "cb_accepted",
    "chargebacks_accepted_during_the_month": "cb_accepted",
    "re-presentment raised during the month": "representment_raised",
    "representment_raised_during_the_month": "representment_raised",
}

_P2P_P2M_ALIASES: dict[str, str] = {
    "month": "month_label",
    "total - volume (mn)": "total_volume_mn",
    "total - value (cr)": "total_value_cr",
    "p2p - volume (mn)": "p2p_volume_mn",
    "p2p - value (cr)": "p2p_value_cr",
    "p2m - volume (mn)": "p2m_volume_mn",
    "p2m - value (cr)": "p2m_value_cr",
}

_UPI_APPS_ALIASES: dict[str, str] = {
    "sr.no.": "sr_no",
    "sr. no.": "sr_no",
    "srno": "sr_no",
    "application name": "app_name",
    "customer initiated transactions - volume (mn)": "cit_volume_mn",
    "customer initiated transactions - value (cr)": "cit_value_cr",
    "b2c transactions - volume (mn)": "b2c_volume_mn",
    "b2c transactions - value (cr)": "b2c_value_cr",
    "b2b transactions - volume (mn)": "b2b_volume_mn",
    "b2b transactions - value (cr)": "b2b_value_cr",
    "on-us transactions - volume (mn)": "on_us_volume_mn",
    "on-us transactions - value (cr)": "on_us_value_cr",
    "total - volume (mn)": "total_volume_mn",
    "total - value (cr)": "total_value_cr",
}

_UPPER_ACRONYMS: frozenset[str] = frozenset(
    {
        "ABJ",
        "ABR",
        "AFC",
        "AIR",
        "AP",
        "AU",
        "BFI",
        "BHIM",
        "BOB",
        "CITI",
        "CSB",
        "CUB",
        "DBS",
        "DCB",
        "ESAF",
        "HDFC",
        "HSBC",
        "ICICI",
        "IDBI",
        "IDFC",
        "JIO",
        "JK",
        "KVB",
        "NBSL",
        "NEFT",
        "NPCI",
        "PNB",
        "PTY",
        "RBL",
        "RRB",
        "SBI",
        "SCB",
        "SIB",
        "TMB",
        "UCO",
        "UJJIVAN",
        "UPI",
        "YBS",
        "YES",
    }
)
_LOWER_CONNECTORS: frozenset[str] = frozenset({"and", "by", "for", "in", "of", "on", "the", "to"})
_EXACT_ENTITY_OVERRIDES: dict[str, str] = {
    "cheq": "CheQ",
    "famapp by trio": "FamApp by Trio",
    "flipkart upi": "Flipkart UPI",
    "google pay": "Google Pay",
    "icici bank": "ICICI Bank",
    "paytm": "Paytm",
    "phonepe": "PhonePe",
    "phonepe pvt. ltd": "PhonePe Pvt. Ltd",
    "slice small finance bank limited": "slice Small Finance Bank Limited",
    "super.money": "super.money",
    "whatsapp": "WhatsApp",
}

_DASH_RE = re.compile(r"^-+$")


@dataclass(frozen=True)
class NpciEtlResult:
    """Row counts and output file paths produced by NPCI ETL."""

    remitter_rows: int
    psp_rows: int
    chargeback_rows: int
    p2p_p2m_rows: int
    upi_apps_rows: int
    quarantined_files: int
    output_dir: Path


@dataclass(frozen=True)
class _LoadedNpciWorkbook:
    """Parsed primary worksheet and filename metadata for one NPCI Excel file."""

    subfolder: str
    series: str
    month_label: str | None
    report_month: date
    filename: str
    content_hash: str
    sheet: ParsedNpciSheet


def parse_report_month_from_filename(filename: str) -> date:
    """Extract report_month (first day of month) strictly from an NPCI filename."""
    stem = Path(filename).stem
    _, month_label = _extract_series_and_month(stem)
    if not month_label or "-" not in month_label:
        raise ValueError(f"Unable to parse report_month from filename '{filename}'.")
    year_str, _ = month_label.split("-", 1)
    month_num = _parse_month_number(month_label)
    if not year_str.isdigit() or month_num is None:
        raise ValueError(f"Invalid year/month token in filename '{filename}': '{month_label}'.")
    return date(int(year_str), month_num, 1)


def normalize_numeric_value(value: object) -> float | None:
    """Parse an Excel numeric cell, stripping US/Indian commas and mapping '-' to None."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = _clean_cell_text(value)
    if not text or _DASH_RE.fullmatch(text):
        return None
    cleaned = text.replace(",", "")
    return float(cleaned)


def normalize_int_value(value: object) -> int | None:
    """Parse an Excel integer cell, stripping commas and mapping '-' to None."""
    num = normalize_numeric_value(value)
    if num is None:
        return None
    rounded = round(num)
    if abs(num - rounded) > 1e-6:
        raise ValueError(f"Expected integer-valued numeric cell, got {value!r}.")
    return int(rounded)


def normalize_rate_value(value: object) -> float | None:
    """Normalize a percentage string ('87.68%') or decimal float (0.8768) into [0.0, 1.0]."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        rate = float(value)
    else:
        text = _clean_cell_text(value)
        if not text or _DASH_RE.fullmatch(text):
            return None
        if text.endswith("%"):
            rate = float(text[:-1].replace(",", "")) / 100.0
        else:
            rate = float(text.replace(",", ""))
    if rate < 0.0 or rate > 1.0:
        raise ValueError(f"Normalized NPCI rate {rate!r} from {value!r} outside [0.0, 1.0].")
    return rate


def _format_entity_token(token: str, is_first: bool) -> str:
    """Normalize casing for one space-delimited entity token while preserving acronyms."""
    # Handle hyphenated tokens or suffix tags like BANK_AFC / CO-OPERATIVE.
    if "_" in token:
        return "_".join(
            _format_entity_token(part, is_first and idx == 0)
            for idx, part in enumerate(token.split("_"))
        )
    if "-" in token:
        return "-".join(
            _format_entity_token(part, is_first and idx == 0)
            for idx, part in enumerate(token.split("-"))
        )

    stripped_punct = token.strip("().,")
    upper = stripped_punct.upper()
    lower = stripped_punct.lower()
    if upper in _UPPER_ACRONYMS:
        formatted = upper
    elif not is_first and lower in _LOWER_CONNECTORS:
        formatted = lower
    elif lower == "ltd.":
        formatted = "Ltd."
    elif lower == "ltd":
        formatted = "Ltd"
    elif lower == "pvt.":
        formatted = "Pvt."
    elif "." in stripped_punct and not stripped_punct.endswith("."):
        # Preserve brand names with internal dots like super.money.
        formatted = stripped_punct.lower()
    else:
        formatted = stripped_punct.capitalize()

    if token == stripped_punct:
        return formatted
    start = token.find(stripped_punct)
    if start == -1:
        return formatted
    return token[:start] + formatted + token[start + len(stripped_punct) :]


def canonicalize_entity_name(raw: str) -> str:
    """Standardize NPCI bank, PSP, and app names across whitespace, footnote, and case drift."""
    cleaned = raw.replace("\xa0", " ")
    # Remove footnote markers (#, *) and collapse spaces.
    cleaned = re.sub(r"[#*]+", " ", cleaned)
    cleaned = " ".join(cleaned.split()).strip()
    if not cleaned:
        return ""
    override = _EXACT_ENTITY_OVERRIDES.get(cleaned.lower())
    if override is not None:
        return override

    tokens = cleaned.split(" ")
    normalized_tokens = [_format_entity_token(tok, is_first=(idx == 0)) for idx, tok in enumerate(tokens)]
    result = " ".join(normalized_tokens)
    return _EXACT_ENTITY_OVERRIDES.get(result.lower(), result)


def _map_columns(columns: Sequence[str], alias_map: dict[str, str], filename: str) -> dict[str, int]:
    """Map canonical column names to zero-based indices using explicit header aliases."""
    mapping: dict[str, int] = {}
    for idx, col in enumerate(columns):
        canonical = alias_map.get(_clean_cell_text(col).lower())
        if canonical is not None and canonical not in mapping:
            mapping[canonical] = idx
    if not mapping:
        raise ValueError(f"No recognized columns found in '{filename}': {list(columns)}")
    return mapping


def _get_cell(row: Sequence[object], col_map: dict[str, int], field: str) -> object:
    """Safely retrieve a cell by mapped canonical column name or return None if absent."""
    idx = col_map.get(field)
    if idx is None or idx >= len(row):
        return None
    return row[idx]


def _load_first_non_empty_workbook(path: Path, subfolder: str) -> _LoadedNpciWorkbook:
    """Open an NPCI workbook read-only and extract its first non-empty worksheet."""
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        chosen: ParsedNpciSheet | None = None
        for sheet_name in wb.sheetnames:
            parsed = parse_npci_sheet(wb[sheet_name].iter_rows(values_only=True), sheet_name)
            if parsed.profile.data_row_count > 0 or parsed.profile.columns:
                chosen = parsed
                break
        if chosen is None:
            raise ValueError(f"Workbook '{path}' contains no non-empty worksheets.")
    finally:
        wb.close()

    series, month_label = _extract_series_and_month(path.stem)
    report_month = parse_report_month_from_filename(path.name)
    return _LoadedNpciWorkbook(
        subfolder=subfolder,
        series=series,
        month_label=month_label,
        report_month=report_month,
        filename=path.name,
        content_hash=chosen.profile.content_hash,
        sheet=chosen,
    )


def _sort_loaded_key(wb: _LoadedNpciWorkbook) -> tuple[int, int, str]:
    """Chronological + deterministic filename sort key matching profiler duplicate order."""
    # Reuse profiler's month sorting logic via lightweight stub values.
    from payment_project.data.profiler import NpciFileProfile

    stub = NpciFileProfile(
        subfolder=wb.subfolder,
        series=wb.series,
        month_label=wb.month_label,
        filename=wb.filename,
        sheets=(wb.sheet.profile,),
        content_hash=wb.content_hash,
    )
    return _month_sort_key(stub)


def _deduplicate_subfolder(
    workbooks: Sequence[_LoadedNpciWorkbook],
    quarantine_rows: list[tuple[object, ...]],
    detected_at: datetime,
) -> list[_LoadedNpciWorkbook]:
    """Keep the earliest chronological file per normalized SHA-256 and quarantine duplicates."""
    seen: dict[str, str] = {}
    unique: list[_LoadedNpciWorkbook] = []
    for wb in sorted(workbooks, key=_sort_loaded_key):
        if wb.content_hash and wb.content_hash in seen:
            quarantine_rows.append(
                (
                    wb.subfolder,
                    wb.filename,
                    seen[wb.content_hash],
                    wb.content_hash,
                    "duplicate_normalized_content",
                    detected_at,
                )
            )
            continue
        if wb.content_hash:
            seen[wb.content_hash] = wb.filename
        unique.append(wb)
    return unique


def _extract_remitter_rows(workbooks: Sequence[_LoadedNpciWorkbook]) -> list[tuple[object, ...]]:
    """Transform cleaned remitter bank rows into canonical schema tuples."""
    out: list[tuple[object, ...]] = []
    for wb in workbooks:
        col_map = _map_columns(wb.sheet.profile.columns, _REMITTER_ALIASES, wb.filename)
        for row in wb.sheet.data_rows:
            bank_raw = _clean_cell_text(_get_cell(row, col_map, "bank_name"))
            if not bank_raw:
                continue
            out.append(
                (
                    wb.report_month,
                    canonicalize_entity_name(bank_raw),
                    normalize_numeric_value(_get_cell(row, col_map, "total_volume_mn")),
                    normalize_rate_value(_get_cell(row, col_map, "approved_rate")),
                    normalize_rate_value(_get_cell(row, col_map, "bd_rate")),
                    normalize_rate_value(_get_cell(row, col_map, "td_rate")),
                    normalize_numeric_value(_get_cell(row, col_map, "debit_reversal_count_mn")),
                    normalize_rate_value(_get_cell(row, col_map, "debit_reversal_sr")),
                    normalize_rate_value(_get_cell(row, col_map, "udir_auto_update_sr")),
                    normalize_rate_value(_get_cell(row, col_map, "udir_refund_sr")),
                    wb.filename,
                    wb.content_hash,
                )
            )
    return out


def _extract_psp_rows(workbooks: Sequence[_LoadedNpciWorkbook]) -> list[tuple[object, ...]]:
    """Transform cleaned Payee/Payer PSP performance rows into canonical schema tuples."""
    out: list[tuple[object, ...]] = []
    for wb in workbooks:
        lower_name = wb.filename.lower()
        if "payee" in lower_name:
            psp_role = "PAYEE"
        elif "payer" in lower_name:
            psp_role = "PAYER"
        else:
            raise ValueError(f"Cannot determine PAYER/PAYEE role from '{wb.filename}'.")

        col_map = _map_columns(wb.sheet.profile.columns, _PSP_ALIASES, wb.filename)
        for row in wb.sheet.data_rows:
            psp_raw = _clean_cell_text(_get_cell(row, col_map, "psp_name"))
            if not psp_raw:
                continue
            out.append(
                (
                    wb.report_month,
                    psp_role,
                    canonicalize_entity_name(psp_raw),
                    normalize_numeric_value(_get_cell(row, col_map, "total_volume_mn")),
                    normalize_rate_value(_get_cell(row, col_map, "approved_rate")),
                    normalize_rate_value(_get_cell(row, col_map, "bd_rate")),
                    normalize_rate_value(_get_cell(row, col_map, "td_rate")),
                    wb.filename,
                    wb.content_hash,
                )
            )
    return out


def _extract_chargeback_rows(workbooks: Sequence[_LoadedNpciWorkbook]) -> list[tuple[object, ...]]:
    """Transform cleaned UPI chargeback rows into canonical schema tuples."""
    out: list[tuple[object, ...]] = []
    for wb in workbooks:
        col_map = _map_columns(wb.sheet.profile.columns, _CHARGEBACK_ALIASES, wb.filename)
        for row in wb.sheet.data_rows:
            code_raw = _clean_cell_text(_get_cell(row, col_map, "bank_code")).upper()
            bank_raw = _clean_cell_text(_get_cell(row, col_map, "bank_name"))
            if not code_raw or not bank_raw:
                continue
            out.append(
                (
                    wb.report_month,
                    code_raw,
                    canonicalize_entity_name(bank_raw),
                    normalize_int_value(_get_cell(row, col_map, "total_txns")),
                    normalize_rate_value(_get_cell(row, col_map, "cb_ratio")),
                    normalize_int_value(_get_cell(row, col_map, "cb_received")),
                    normalize_int_value(_get_cell(row, col_map, "cb_accepted")),
                    normalize_int_value(_get_cell(row, col_map, "representment_raised")),
                    wb.filename,
                    wb.content_hash,
                )
            )
    return out


def _extract_p2p_p2m_rows(workbooks: Sequence[_LoadedNpciWorkbook]) -> list[tuple[object, ...]]:
    """Transform cleaned P2P vs P2M monthly traffic rows into canonical schema tuples."""
    out: list[tuple[object, ...]] = []
    for wb in workbooks:
        col_map = _map_columns(wb.sheet.profile.columns, _P2P_P2M_ALIASES, wb.filename)
        for row in wb.sheet.data_rows:
            month_raw = _clean_cell_text(_get_cell(row, col_map, "month_label"))
            if not month_raw:
                continue
            out.append(
                (
                    wb.report_month,
                    normalize_numeric_value(_get_cell(row, col_map, "total_volume_mn")),
                    normalize_numeric_value(_get_cell(row, col_map, "total_value_cr")),
                    normalize_numeric_value(_get_cell(row, col_map, "p2p_volume_mn")),
                    normalize_numeric_value(_get_cell(row, col_map, "p2p_value_cr")),
                    normalize_numeric_value(_get_cell(row, col_map, "p2m_volume_mn")),
                    normalize_numeric_value(_get_cell(row, col_map, "p2m_value_cr")),
                    wb.filename,
                    wb.content_hash,
                )
            )
    return out


def _extract_upi_app_rows(workbooks: Sequence[_LoadedNpciWorkbook]) -> list[tuple[object, ...]]:
    """Transform cleaned UPI application volume/value rows into canonical schema tuples."""
    out: list[tuple[object, ...]] = []
    for wb in workbooks:
        col_map = _map_columns(wb.sheet.profile.columns, _UPI_APPS_ALIASES, wb.filename)
        for row in wb.sheet.data_rows:
            app_raw = _clean_cell_text(_get_cell(row, col_map, "app_name"))
            if not app_raw:
                continue
            out.append(
                (
                    wb.report_month,
                    canonicalize_entity_name(app_raw),
                    normalize_numeric_value(_get_cell(row, col_map, "cit_volume_mn")),
                    normalize_numeric_value(_get_cell(row, col_map, "cit_value_cr")),
                    normalize_numeric_value(_get_cell(row, col_map, "b2c_volume_mn")),
                    normalize_numeric_value(_get_cell(row, col_map, "b2c_value_cr")),
                    normalize_numeric_value(_get_cell(row, col_map, "b2b_volume_mn")),
                    normalize_numeric_value(_get_cell(row, col_map, "b2b_value_cr")),
                    normalize_numeric_value(_get_cell(row, col_map, "on_us_volume_mn")),
                    normalize_numeric_value(_get_cell(row, col_map, "on_us_value_cr")),
                    normalize_numeric_value(_get_cell(row, col_map, "total_volume_mn")),
                    normalize_numeric_value(_get_cell(row, col_map, "total_value_cr")),
                    wb.filename,
                    wb.content_hash,
                )
            )
    return out


def _write_parquet_table(
    conn: duckdb.DuckDBPyConnection,
    ddl_sql: str,
    table_name: str,
    insert_sql: str,
    rows: Sequence[tuple[object, ...]],
    output_path: Path,
) -> int:
    """Create an explicitly typed DuckDB temp table, insert rows, and write Parquet."""
    conn.execute(ddl_sql)
    if rows:
        conn.executemany(insert_sql, rows)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    conn.table(table_name).to_parquet(str(output_path))
    return len(rows)


def run_npci_etl(raw_npci_dir: Path, output_dir: Path) -> NpciEtlResult:
    """Execute end-to-end NPCI Excel -> canonical Parquet ETL with duplicate quarantine."""
    detected_at = datetime.now(UTC).replace(tzinfo=None)
    quarantine_rows: list[tuple[object, ...]] = []
    loaded_by_folder: dict[str, list[_LoadedNpciWorkbook]] = {}

    for subfolder in NPCI_SUBFOLDERS:
        subdir = raw_npci_dir / subfolder
        if not subdir.is_dir():
            loaded_by_folder[subfolder] = []
            continue
        raw_wbs = [_load_first_non_empty_workbook(p, subfolder) for p in sorted(subdir.glob("*.xlsx"))]
        loaded_by_folder[subfolder] = _deduplicate_subfolder(raw_wbs, quarantine_rows, detected_at)

    remitter_rows = _extract_remitter_rows(loaded_by_folder["remitter_banks"])
    psp_rows = _extract_psp_rows(loaded_by_folder["psp_performance"])
    chargeback_rows = _extract_chargeback_rows(loaded_by_folder["chargebacks"])

    traffic_wbs = loaded_by_folder["traffic_weights"]
    p2p_wbs = [wb for wb in traffic_wbs if "p2p" in wb.filename.lower()]
    app_wbs = [wb for wb in traffic_wbs if "p2p" not in wb.filename.lower()]
    p2p_rows = _extract_p2p_p2m_rows(p2p_wbs)
    app_rows = _extract_upi_app_rows(app_wbs)

    output_dir.mkdir(parents=True, exist_ok=True)
    conn = duckdb.connect(":memory:")
    try:
        n_remitter = _write_parquet_table(
            conn,
            """
            CREATE TEMP TABLE npci_remitter_banks (
                report_month DATE NOT NULL,
                bank_canonical VARCHAR NOT NULL,
                total_volume_mn DOUBLE NOT NULL,
                approved_rate DOUBLE NOT NULL,
                bd_rate DOUBLE NOT NULL,
                td_rate DOUBLE NOT NULL,
                debit_reversal_count_mn DOUBLE,
                debit_reversal_sr DOUBLE,
                udir_auto_update_sr DOUBLE,
                udir_refund_sr DOUBLE,
                source_file VARCHAR NOT NULL,
                source_sha256 VARCHAR NOT NULL
            )
            """,
            "npci_remitter_banks",
            "INSERT INTO npci_remitter_banks VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            remitter_rows,
            output_dir / "npci_remitter_banks.parquet",
        )
        n_psp = _write_parquet_table(
            conn,
            """
            CREATE TEMP TABLE npci_psp_performance (
                report_month DATE NOT NULL,
                psp_role VARCHAR NOT NULL,
                psp_canonical VARCHAR NOT NULL,
                total_volume_mn DOUBLE NOT NULL,
                approved_rate DOUBLE NOT NULL,
                bd_rate DOUBLE NOT NULL,
                td_rate DOUBLE NOT NULL,
                source_file VARCHAR NOT NULL,
                source_sha256 VARCHAR NOT NULL
            )
            """,
            "npci_psp_performance",
            "INSERT INTO npci_psp_performance VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            psp_rows,
            output_dir / "npci_psp_performance.parquet",
        )
        n_cb = _write_parquet_table(
            conn,
            """
            CREATE TEMP TABLE npci_chargebacks (
                report_month DATE NOT NULL,
                bank_code VARCHAR NOT NULL,
                bank_canonical VARCHAR NOT NULL,
                total_txns BIGINT NOT NULL,
                cb_ratio DOUBLE NOT NULL,
                cb_received BIGINT NOT NULL,
                cb_accepted BIGINT NOT NULL,
                representment_raised BIGINT NOT NULL,
                source_file VARCHAR NOT NULL,
                source_sha256 VARCHAR NOT NULL
            )
            """,
            "npci_chargebacks",
            "INSERT INTO npci_chargebacks VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            chargeback_rows,
            output_dir / "npci_chargebacks.parquet",
        )
        n_p2p = _write_parquet_table(
            conn,
            """
            CREATE TEMP TABLE npci_traffic_p2p_p2m (
                report_month DATE NOT NULL,
                total_volume_mn DOUBLE NOT NULL,
                total_value_cr DOUBLE NOT NULL,
                p2p_volume_mn DOUBLE NOT NULL,
                p2p_value_cr DOUBLE NOT NULL,
                p2m_volume_mn DOUBLE NOT NULL,
                p2m_value_cr DOUBLE NOT NULL,
                source_file VARCHAR NOT NULL,
                source_sha256 VARCHAR NOT NULL
            )
            """,
            "npci_traffic_p2p_p2m",
            "INSERT INTO npci_traffic_p2p_p2m VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            p2p_rows,
            output_dir / "npci_traffic_p2p_p2m.parquet",
        )
        n_apps = _write_parquet_table(
            conn,
            """
            CREATE TEMP TABLE npci_upi_apps (
                report_month DATE NOT NULL,
                app_canonical VARCHAR NOT NULL,
                cit_volume_mn DOUBLE NOT NULL,
                cit_value_cr DOUBLE NOT NULL,
                b2c_volume_mn DOUBLE NOT NULL,
                b2c_value_cr DOUBLE NOT NULL,
                b2b_volume_mn DOUBLE NOT NULL,
                b2b_value_cr DOUBLE NOT NULL,
                on_us_volume_mn DOUBLE,
                on_us_value_cr DOUBLE,
                total_volume_mn DOUBLE NOT NULL,
                total_value_cr DOUBLE NOT NULL,
                source_file VARCHAR NOT NULL,
                source_sha256 VARCHAR NOT NULL
            )
            """,
            "npci_upi_apps",
            "INSERT INTO npci_upi_apps VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            app_rows,
            output_dir / "npci_upi_apps.parquet",
        )
        n_quarantine = _write_parquet_table(
            conn,
            """
            CREATE TEMP TABLE npci_quarantine_manifest (
                subfolder VARCHAR NOT NULL,
                quarantined_file VARCHAR NOT NULL,
                duplicate_of VARCHAR NOT NULL,
                normalized_sha256 VARCHAR NOT NULL,
                reason VARCHAR NOT NULL,
                detected_at TIMESTAMP NOT NULL
            )
            """,
            "npci_quarantine_manifest",
            "INSERT INTO npci_quarantine_manifest VALUES (?, ?, ?, ?, ?, ?)",
            quarantine_rows,
            output_dir / "npci_quarantine_manifest.parquet",
        )
    finally:
        conn.close()

    return NpciEtlResult(
        remitter_rows=n_remitter,
        psp_rows=n_psp,
        chargeback_rows=n_cb,
        p2p_p2m_rows=n_p2p,
        upi_apps_rows=n_apps,
        quarantined_files=n_quarantine,
        output_dir=output_dir,
    )


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for the NPCI ETL pipeline."""
    parser = argparse.ArgumentParser(description="Run canonical NPCI Excel -> Parquet ETL.")
    parser.add_argument(
        "--raw-dir",
        type=Path,
        default=Path("data/raw/npci"),
        help="Path to read-only NPCI raw directory (default: data/raw/npci).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("data/processed/npci"),
        help="Destination Parquet directory (default: data/processed/npci).",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> None:
    """CLI entrypoint for NPCI Excel -> Parquet ETL."""
    args = _parse_args(argv)
    result = run_npci_etl(args.raw_dir, args.output_dir)
    print(
        "NPCI ETL complete: "
        f"remitter={result.remitter_rows}, psp={result.psp_rows}, "
        f"chargebacks={result.chargeback_rows}, p2p_p2m={result.p2p_p2m_rows}, "
        f"upi_apps={result.upi_apps_rows}, quarantined={result.quarantined_files} "
        f"-> {result.output_dir}"
    )


if __name__ == "__main__":
    main()
