"""Data Profiler + SRP: Audits read-only NPCI Excel, PaySim CSV, and COD/RTO CSV datasets."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import statistics
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

import duckdb
import openpyxl
from duckdb import ColumnExpression, ConstantExpression, FunctionExpression

NPCI_SUBFOLDERS: tuple[str, ...] = (
    "remitter_banks",
    "psp_performance",
    "chargebacks",
    "traffic_weights",
)
LEAKY_PAYSIM_COLUMNS: tuple[str, ...] = (
    "oldbalanceOrg",
    "newbalanceOrig",
    "oldbalanceDest",
    "newbalanceDest",
)
PAYSIM_RULE_FLAG_COLUMNS: tuple[str, ...] = ("isFlaggedFraud",)
PAYSIM_ENTITY_ID_COLUMNS: tuple[str, ...] = ("nameOrig", "nameDest")
PAYSIM_TARGET_COLUMNS: tuple[str, ...] = ("isFraud",)
PAYSIM_BEHAVIORAL_COLUMNS: tuple[str, ...] = ("step", "type", "amount")

POST_CHECKOUT_COD_COLUMNS: frozenset[str] = frozenset(
    {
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
    }
)

_MONTH_ORDER: dict[str, int] = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}
_NUMERIC_TEXT_RE = re.compile(r"^[+-]?\d[\d,]*(\.\d+)?%?$|^-+$")
_COMMA_NUMBER_RE = re.compile(r"^[+-]?\d{1,3}(?:,\d{2,3})+(?:\.\d+)?$")
_PCT_TEXT_RE = re.compile(r"^([+-]?\d[\d,]*(?:\.\d+)?)%$")
_DASH_PLACEHOLDER_RE = re.compile(r"^-+$")
_YEAR_MONTH_TOKEN_RE = re.compile(
    r"[-_](20\d{2})[-_](Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec|\d{2})\b",
    re.IGNORECASE,
)
_MONTH_YEAR_TOKEN_RE = re.compile(
    r"[-_](Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[-_]?(20\d{2})\b",
    re.IGNORECASE,
)
_BANNER_MONTH_RE = re.compile(
    r"\b(January|February|March|April|May|June|July|August|September|Sept|"
    r"October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"
    r"['\u2019\s-]*(?:20)?(\d{2})?\b",
    re.IGNORECASE,
)
_DATE_DTYPES = frozenset(
    {"DATE", "TIMESTAMP", "TIMESTAMP_NS", "TIMESTAMPTZ", "TIMESTAMP WITH TIME ZONE"}
)
_CATEGORICAL_DTYPES = frozenset({"VARCHAR", "BOOLEAN"})
_PCT_HEADER_KEYWORDS: tuple[str, ...] = ("%", "percent", "ratio")
_ENTITY_HEADER_KEYWORDS: tuple[str, ...] = (
    "remitter bank",
    "beneficiary bank",
    "payee psp",
    "payer psp",
    "payer_psp",
    "application name",
    "bank",
)
_DEFAULT_FULL_CATEGORICAL_THRESHOLD = 20


@dataclass(frozen=True)
class CellHygieneStats:
    """Cell-level formatting and character hygiene metrics for an NPCI worksheet."""

    pct_float_count: int = 0
    pct_string_count: int = 0
    comma_numeric_string_count: int = 0
    dash_placeholder_count: int = 0
    nbsp_cell_count: int = 0
    double_space_entity_count: int = 0


@dataclass(frozen=True)
class NpciSheetProfile:
    """Profile metadata for a single worksheet inside an NPCI Excel workbook."""

    sheet_name: str
    header_row_index: int
    sub_header_row_index: int | None
    columns: tuple[str, ...]
    data_row_count: int
    title_banner: str | None = None
    content_hash: str = ""
    hygiene: CellHygieneStats = CellHygieneStats()
    entity_values: tuple[str, ...] = ()


@dataclass(frozen=True)
class ParsedNpciSheet:
    """Combined sheet profile and extracted non-empty data rows from one streaming pass."""

    profile: NpciSheetProfile
    data_rows: tuple[tuple[object, ...], ...]


@dataclass(frozen=True)
class NpciFileProfile:
    """Profile metadata for a single NPCI Excel workbook."""

    subfolder: str
    series: str
    month_label: str | None
    filename: str
    sheets: tuple[NpciSheetProfile, ...]
    content_hash: str = ""


@dataclass(frozen=True)
class NpciAnomaly:
    """Schema, sheet, duplicate, banner, hygiene, or row-count anomaly for NPCI reports."""

    subfolder: str
    series: str
    filename: str
    kind: str
    detail: str


@dataclass(frozen=True)
class NpciEntityVariant:
    """Group of raw entity spellings that collapse to the same normalized key."""

    canonical_key: str
    variants: tuple[str, ...]


@dataclass(frozen=True)
class NpciSubfolderSummary:
    """Aggregated NPCI profiles, anomalies, and entity variants for one subfolder."""

    subfolder: str
    files: tuple[NpciFileProfile, ...]
    anomalies: tuple[NpciAnomaly, ...]
    entity_variants: tuple[NpciEntityVariant, ...] = ()


@dataclass(frozen=True)
class ColumnStats:
    """Column name, DuckDB type, and null count for a tabular CSV dataset."""

    name: str
    dtype: str
    null_count: int


@dataclass(frozen=True)
class PaySimTypeBreakdown:
    """Transaction volume and fraud breakdown for a single PaySim transaction type."""

    tx_type: str
    row_count: int
    share_pct: float
    fraud_count: int
    fraud_rate_pct: float


@dataclass(frozen=True)
class PaySimProfile:
    """Streaming DuckDB profile of the PaySim fraud dataset."""

    file_path: str
    row_count: int
    columns: tuple[ColumnStats, ...]
    step_min: int | None
    step_max: int | None
    fraud_count: int
    fraud_rate_pct: float
    type_breakdown: tuple[PaySimTypeBreakdown, ...]
    leaky_columns_present: tuple[str, ...]
    leaky_columns_missing: tuple[str, ...]
    flagged_fraud_count: int = 0
    flagged_fraud_overlap_count: int = 0
    zero_amount_count: int = 0
    zero_amount_fraud_count: int = 0


@dataclass(frozen=True)
class CategoricalColumnSummary:
    """Cardinality and value counts for a categorical, status, payment, or return column."""

    column_name: str
    distinct_count: int
    top_values: tuple[tuple[str, int], ...]
    truncated: bool = False


@dataclass(frozen=True)
class DateRangeSummary:
    """Minimum and maximum timestamp/date bounds for a temporal column."""

    column_name: str
    dtype: str
    min_value: str | None
    max_value: str | None


@dataclass(frozen=True)
class PaymentReturnBreakdown:
    """Return and RTO counts/rates grouped by payment method."""

    payment_method: str
    total_rows: int
    returned_count: int
    returned_rate_pct: float
    rto_count: int | None
    rto_rate_pct: float | None


@dataclass(frozen=True)
class StatusReturnCrossTabRow:
    """Row in the order_status x is_returned x return_status cross-tab."""

    order_status: str
    is_returned: str
    return_status: str | None
    row_count: int


@dataclass(frozen=True)
class CodRtoProfile:
    """Streaming DuckDB profile of the India e-commerce orders and returns dataset."""

    file_path: str
    row_count: int
    distinct_orders: int | None
    distinct_customers: int | None
    columns: tuple[ColumnStats, ...]
    date_ranges: tuple[DateRangeSummary, ...]
    categorical_summaries: tuple[CategoricalColumnSummary, ...]
    overall_return_count: int | None
    overall_return_rate_pct: float | None
    overall_rto_count: int | None
    overall_rto_rate_pct: float | None
    payment_breakdowns: tuple[PaymentReturnBreakdown, ...]
    order_status_breakdown: tuple[tuple[str, int], ...] = ()
    status_return_crosstab: tuple[StatusReturnCrossTabRow, ...] = ()
    right_censoring_warning: str | None = None
    type_warnings: tuple[str, ...] = ()
    post_checkout_columns: tuple[str, ...] = ()


@dataclass(frozen=True)
class DataProfileReport:
    """Complete dataset profile covering NPCI, PaySim, and COD/RTO datasets."""

    npci_subfolders: tuple[NpciSubfolderSummary, ...]
    paysim: PaySimProfile | None
    cod_rto: CodRtoProfile | None


def _clean_cell_text(value: object) -> str:
    """Normalize whitespace and non-breaking spaces in header or banner text."""
    if value is None:
        return ""
    return " ".join(str(value).split())


def _is_empty_cell(value: object) -> bool:
    """Return True if a worksheet cell is None or blank whitespace."""
    return value is None or _clean_cell_text(value) == ""


def _is_numeric_like(value: object) -> bool:
    """Return True if a cell holds a numeric or formatted-numeric/percentage value."""
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return True
    if isinstance(value, str):
        text = _clean_cell_text(value)
        return bool(text and _NUMERIC_TEXT_RE.fullmatch(text))
    return False


def _trim_row(row: Sequence[object]) -> list[object]:
    """Trim trailing empty cells from an openpyxl row tuple."""
    end = len(row)
    while end > 0 and _is_empty_cell(row[end - 1]):
        end -= 1
    return list(row[:end])


def _looks_like_sub_header(header_row: Sequence[object], candidate_row: Sequence[object]) -> bool:
    """Detect whether candidate_row is the second level of a merged two-row NPCI header."""
    trimmed = _trim_row(candidate_row)
    non_empty = [cell for cell in trimmed if not _is_empty_cell(cell)]
    if not non_empty:
        return False
    if any(_is_numeric_like(cell) for cell in non_empty):
        return False

    # Sub-headers leave leading ID columns blank or fill blank slots under merged parent headers.
    has_leading_blank = _is_empty_cell(trimmed[0])
    fills_parent_gap = any(
        idx < len(header_row)
        and _is_empty_cell(header_row[idx])
        and not _is_empty_cell(trimmed[idx])
        for idx in range(len(trimmed))
    )
    return has_leading_blank or fills_parent_gap


def _combine_header_rows(
    header_row: Sequence[object],
    sub_header_row: Sequence[object] | None,
) -> tuple[str, ...]:
    """Build exact column names from a single-row or two-row merged header."""
    if sub_header_row is None:
        return tuple(_clean_cell_text(c) for c in _trim_row(header_row) if not _is_empty_cell(c))

    width = max(len(_trim_row(header_row)), len(_trim_row(sub_header_row)))
    combined: list[str] = []
    current_group = ""
    for idx in range(width):
        top = _clean_cell_text(header_row[idx]) if idx < len(header_row) else ""
        sub = _clean_cell_text(sub_header_row[idx]) if idx < len(sub_header_row) else ""
        if top:
            current_group = top
        # Forward-fill merged group labels only across columns that have a child sub-header.
        parent = top if top else (current_group if sub else "")
        if parent and sub:
            combined.append(f"{parent} - {sub}")
        elif parent or sub:
            combined.append(parent or sub)
    return tuple(combined)


def _format_decimal_canonical(dec: Decimal) -> str:
    """Format a Decimal without exponent or redundant trailing zeros for stable hashing."""
    normalized = dec.normalize()
    if normalized == 0:
        return "0"
    rendered = format(normalized, "f")
    if "." in rendered:
        rendered = rendered.rstrip("0").rstrip(".")
    return rendered


def _normalize_cell_for_hash(value: object) -> str:
    """Normalize cell values so casing and leading-zero '%' differences hash identically."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return f"bool:{int(value)}"
    if isinstance(value, (int, float)):
        try:
            return _format_decimal_canonical(Decimal(str(value)))
        except InvalidOperation:
            return str(value)
    text = _clean_cell_text(value)
    if not text:
        return ""
    pct_match = _PCT_TEXT_RE.fullmatch(text)
    if pct_match:
        raw_num = pct_match.group(1).replace(",", "")
        try:
            return _format_decimal_canonical(Decimal(raw_num) / Decimal(100))
        except InvalidOperation:
            return text.lower()
    if _COMMA_NUMBER_RE.fullmatch(text):
        try:
            return _format_decimal_canonical(Decimal(text.replace(",", "")))
        except InvalidOperation:
            return text.lower()
    try:
        if _NUMERIC_TEXT_RE.fullmatch(text) and not _DASH_PLACEHOLDER_RE.fullmatch(text):
            return _format_decimal_canonical(Decimal(text))
    except InvalidOperation:
        pass
    return text.lower()


def _detect_pct_col_indices(columns: Sequence[str]) -> frozenset[int]:
    """Identify column indices whose headers denote percentage or ratio metrics."""
    indices: set[int] = set()
    for idx, col in enumerate(columns):
        lower = col.lower()
        if any(keyword in lower for keyword in _PCT_HEADER_KEYWORDS):
            indices.add(idx)
    return frozenset(indices)


def _detect_entity_col_index(columns: Sequence[str]) -> int | None:
    """Locate the primary bank/PSP/app entity name column index if present."""
    for idx, col in enumerate(columns):
        lower = col.lower()
        if any(keyword in lower for keyword in _ENTITY_HEADER_KEYWORDS):
            return idx
    return None


def _canonical_entity_key(raw: str) -> str:
    """Normalize an entity name by stripping whitespace, footnote marks, and case."""
    cleaned = raw.replace("\xa0", " ").replace("#", "").replace("*", "")
    return " ".join(cleaned.split()).lower()


def _count_nbsp_in_row(row: Sequence[object]) -> int:
    """Count cells containing non-breaking space characters in a worksheet row."""
    return sum(1 for cell in row if isinstance(cell, str) and "\xa0" in cell)


def parse_npci_sheet(rows: Iterable[Sequence[object]], sheet_name: str) -> ParsedNpciSheet:
    """Parse header, normalized hash, hygiene stats, and data rows in one read-only pass."""
    banner_parts: list[str] = []
    header_row_index = 0
    sub_header_row_index: int | None = None
    header_raw: list[object] = []
    sub_header_raw: list[object] | None = None
    data_rows: list[list[object]] = []
    awaiting_sub_header = False
    nbsp_count = 0

    for excel_row_idx, raw_row in enumerate(rows, start=1):
        trimmed = _trim_row(raw_row)
        if not trimmed:
            continue
        nbsp_count += _count_nbsp_in_row(trimmed)

        if header_row_index == 0:
            non_empty = [c for c in trimmed if not _is_empty_cell(c)]
            if len(non_empty) == 1:
                banner_parts.append(_clean_cell_text(non_empty[0]))
                continue
            if len(non_empty) >= 2 and not any(_is_numeric_like(c) for c in non_empty):
                header_row_index = excel_row_idx
                header_raw = trimmed
                awaiting_sub_header = True
                continue
            header_row_index = excel_row_idx
            header_raw = trimmed
            continue

        if awaiting_sub_header:
            awaiting_sub_header = False
            if excel_row_idx == header_row_index + 1 and _looks_like_sub_header(
                header_raw, trimmed
            ):
                sub_header_row_index = excel_row_idx
                sub_header_raw = trimmed
                continue

        data_rows.append(trimmed)

    columns = _combine_header_rows(header_raw, sub_header_raw) if header_row_index > 0 else ()
    pct_indices = _detect_pct_col_indices(columns)
    entity_idx = _detect_entity_col_index(columns)

    pct_float_count = 0
    pct_string_count = 0
    comma_num_count = 0
    dash_count = 0
    double_space_entity_count = 0
    entity_values_seen: list[str] = []
    normalized_rows: list[list[str]] = []

    for row in data_rows:
        norm_row: list[str] = []
        for col_idx, cell in enumerate(row):
            norm_row.append(_normalize_cell_for_hash(cell))
            if col_idx in pct_indices:
                if isinstance(cell, float) and not isinstance(cell, bool):
                    pct_float_count += 1
                elif isinstance(cell, str) and _PCT_TEXT_RE.fullmatch(_clean_cell_text(cell)):
                    pct_string_count += 1
            if isinstance(cell, str):
                text = _clean_cell_text(cell)
                if _COMMA_NUMBER_RE.fullmatch(text):
                    comma_num_count += 1
                elif _DASH_PLACEHOLDER_RE.fullmatch(text):
                    dash_count += 1
        while norm_row and norm_row[-1] == "":
            norm_row.pop()
        normalized_rows.append(norm_row)

        if entity_idx is not None and entity_idx < len(row):
            raw_entity = row[entity_idx]
            if isinstance(raw_entity, str) and raw_entity.strip():
                if "  " in raw_entity.replace("\xa0", " ").strip():
                    double_space_entity_count += 1
                entity_values_seen.append(_clean_cell_text(raw_entity))

    content_hash = ""
    if normalized_rows:
        payload = json.dumps(normalized_rows, ensure_ascii=False, separators=(",", ":"))
        content_hash = hashlib.sha256(payload.encode("utf-8")).hexdigest()

    hygiene = CellHygieneStats(
        pct_float_count=pct_float_count,
        pct_string_count=pct_string_count,
        comma_numeric_string_count=comma_num_count,
        dash_placeholder_count=dash_count,
        nbsp_cell_count=nbsp_count,
        double_space_entity_count=double_space_entity_count,
    )
    title_banner = " | ".join(banner_parts) if banner_parts else None
    profile = NpciSheetProfile(
        sheet_name=sheet_name,
        header_row_index=header_row_index,
        sub_header_row_index=sub_header_row_index,
        columns=columns,
        data_row_count=len(data_rows),
        title_banner=title_banner,
        content_hash=content_hash,
        hygiene=hygiene,
        entity_values=tuple(dict.fromkeys(entity_values_seen)),
    )
    return ParsedNpciSheet(
        profile=profile,
        data_rows=tuple(tuple(row) for row in data_rows),
    )


def _profile_excel_sheet(rows: Iterable[Sequence[object]], sheet_name: str) -> NpciSheetProfile:
    """Profile a single openpyxl worksheet's row stream in one read-only pass."""
    return parse_npci_sheet(rows, sheet_name).profile


def _extract_series_and_month(stem: str) -> tuple[str, str | None]:
    """Derive a normalized report series key and YYYY-Mon label from an NPCI filename stem."""
    match = _YEAR_MONTH_TOKEN_RE.search(stem)
    if match:
        year, mon = match.group(1), match.group(2).capitalize()
        series = (stem[: match.start()] + stem[match.end() :]).strip("-_")
        return series or stem, f"{year}-{mon}"

    match_alt = _MONTH_YEAR_TOKEN_RE.search(stem)
    if match_alt:
        mon, year = match_alt.group(1).capitalize(), match_alt.group(2)
        series = (stem[: match_alt.start()] + stem[match_alt.end() :]).strip("-_")
        return series or stem, f"{year}-{mon}"

    return stem, None


def _parse_month_number(label: str | None) -> int | None:
    """Extract numeric month (1..12) from a YYYY-Mon label."""
    if not label or "-" not in label:
        return None
    mon_part = label.split("-", 1)[1].lower()
    if mon_part.isdigit():
        num = int(mon_part)
        return num if 1 <= num <= 12 else None
    return _MONTH_ORDER.get(mon_part) or _MONTH_ORDER.get(mon_part[:3])


def _extract_banner_month(banner: str | None) -> tuple[int, str] | None:
    """Extract (month_number, raw_match) from an NPCI title banner if present."""
    if not banner:
        return None
    match = _BANNER_MONTH_RE.search(banner)
    if not match:
        return None
    month_name = match.group(1).lower()
    month_num = _MONTH_ORDER.get(month_name) or _MONTH_ORDER.get(month_name[:3])
    if month_num is None:
        return None
    return month_num, match.group(0)


def _month_sort_key(file_profile: NpciFileProfile) -> tuple[int, int, str]:
    """Sort monthly NPCI files chronologically when month tokens exist."""
    label = file_profile.month_label or ""
    parts = label.split("-")
    if len(parts) == 2 and parts[0].isdigit():
        year = int(parts[0])
        mon = _parse_month_number(label) or 99
        return (year, mon, file_profile.filename)
    return (9999, 99, file_profile.filename)


def profile_npci_workbook(path: Path, subfolder: str) -> NpciFileProfile:
    """Open an NPCI .xlsx workbook in read-only mode and profile all worksheets."""
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        sheets = tuple(
            _profile_excel_sheet(wb[name].iter_rows(values_only=True), name)
            for name in wb.sheetnames
        )
    finally:
        wb.close()
    series, month_label = _extract_series_and_month(path.stem)
    non_empty_hashes = [s.content_hash for s in sheets if s.content_hash]
    workbook_hash = (
        hashlib.sha256("|".join(non_empty_hashes).encode("utf-8")).hexdigest()
        if non_empty_hashes
        else ""
    )
    return NpciFileProfile(
        subfolder=subfolder,
        series=series,
        month_label=month_label,
        filename=path.name,
        sheets=sheets,
        content_hash=workbook_hash,
    )


def _select_series_baseline(series_files: Sequence[NpciFileProfile]) -> NpciFileProfile:
    """Choose the majority (sheet_names, columns, header_row) baseline, tie-breaking earliest."""
    signatures = [
        (
            tuple(s.sheet_name for s in f.sheets),
            tuple((s.header_row_index, s.sub_header_row_index, s.columns) for s in f.sheets),
        )
        for f in series_files
    ]
    counts = Counter(signatures)
    best_sig = max(counts, key=lambda sig: counts[sig])
    for file_prof, sig in zip(series_files, signatures, strict=True):
        if sig == best_sig:
            return file_prof
    return series_files[0]


def _detect_series_anomalies(
    subfolder: str,
    series: str,
    series_files: Sequence[NpciFileProfile],
) -> list[NpciAnomaly]:
    """Compare monthly workbooks inside a single NPCI series for schema, banner, or format drift."""
    anomalies: list[NpciAnomaly] = []
    if not series_files:
        return anomalies

    baseline = _select_series_baseline(series_files)
    baseline_sheet_names = tuple(s.sheet_name for s in baseline.sheets)
    baseline_primary = baseline.sheets[0] if baseline.sheets else None

    row_counts = [sum(s.data_row_count for s in f.sheets) for f in series_files]
    median_rows = statistics.median(row_counts) if row_counts else 0.0

    # Track percentage representation across the series to spot float-vs-string drift.
    pct_modes: dict[str, str] = {}
    for file_prof in series_files:
        tot_float = sum(s.hygiene.pct_float_count for s in file_prof.sheets)
        tot_str = sum(s.hygiene.pct_string_count for s in file_prof.sheets)
        if tot_float > 0 and tot_str > 0:
            pct_modes[file_prof.filename] = "mixed"
        elif tot_float > 0:
            pct_modes[file_prof.filename] = "decimal_float"
        elif tot_str > 0:
            pct_modes[file_prof.filename] = "percent_string"
    distinct_pct_modes = set(pct_modes.values())
    majority_pct_mode: str | None = None
    if len(distinct_pct_modes) > 1 or "mixed" in distinct_pct_modes:
        mode_counts = Counter(m for m in pct_modes.values() if m != "mixed")
        majority_pct_mode = mode_counts.most_common(1)[0][0] if mode_counts else "percent_string"

    for file_prof, total_rows in zip(series_files, row_counts, strict=True):
        if not file_prof.sheets:
            anomalies.append(
                NpciAnomaly(
                    subfolder=subfolder,
                    series=series,
                    filename=file_prof.filename,
                    kind="missing_sheets",
                    detail="Workbook has zero sheets.",
                )
            )
            continue

        file_sheet_names = tuple(s.sheet_name for s in file_prof.sheets)
        if file_sheet_names != baseline_sheet_names:
            missing_sheets = [s for s in baseline_sheet_names if s not in file_sheet_names]
            extra_sheets = [s for s in file_sheet_names if s not in baseline_sheet_names]
            anomalies.append(
                NpciAnomaly(
                    subfolder=subfolder,
                    series=series,
                    filename=file_prof.filename,
                    kind="sheet_mismatch",
                    detail=(
                        f"Expected sheets {list(baseline_sheet_names)}, found "
                        f"{list(file_sheet_names)} (missing={missing_sheets}, "
                        f"extra={extra_sheets})."
                    ),
                )
            )

        primary = file_prof.sheets[0]
        if baseline_primary is not None:
            if (primary.header_row_index, primary.sub_header_row_index) != (
                baseline_primary.header_row_index,
                baseline_primary.sub_header_row_index,
            ):
                anomalies.append(
                    NpciAnomaly(
                        subfolder=subfolder,
                        series=series,
                        filename=file_prof.filename,
                        kind="header_row_mismatch",
                        detail=(
                            f"Header row ({primary.header_row_index}, "
                            f"sub={primary.sub_header_row_index}) differs from baseline "
                            f"({baseline_primary.header_row_index}, "
                            f"sub={baseline_primary.sub_header_row_index})."
                        ),
                    )
                )

            if primary.columns != baseline_primary.columns:
                missing_cols = [c for c in baseline_primary.columns if c not in primary.columns]
                added_cols = [c for c in primary.columns if c not in baseline_primary.columns]
                anomalies.append(
                    NpciAnomaly(
                        subfolder=subfolder,
                        series=series,
                        filename=file_prof.filename,
                        kind="column_mismatch",
                        detail=(
                            f"Column schema differs ({len(primary.columns)} cols vs baseline "
                            f"{len(baseline_primary.columns)}): missing={missing_cols}, "
                            f"added={added_cols}."
                        ),
                    )
                )

        if total_rows == 0 or (
            median_rows > 0 and abs(total_rows - median_rows) / median_rows > 0.25
        ):
            anomalies.append(
                NpciAnomaly(
                    subfolder=subfolder,
                    series=series,
                    filename=file_prof.filename,
                    kind="row_count_anomaly",
                    detail=(
                        f"Total data rows={total_rows} deviates from series "
                        f"median={median_rows:.1f}."
                    ),
                )
            )

        expected_mon = _parse_month_number(file_prof.month_label)
        banner_mon = _extract_banner_month(primary.title_banner)
        if expected_mon is not None and banner_mon is not None and banner_mon[0] != expected_mon:
            anomalies.append(
                NpciAnomaly(
                    subfolder=subfolder,
                    series=series,
                    filename=file_prof.filename,
                    kind="banner_month_mismatch",
                    detail=(
                        f"Filename indicates {file_prof.month_label} but Row 1 banner says "
                        f"'{banner_mon[1]}' (full banner: '{primary.title_banner}')."
                    ),
                )
            )

        file_pct_mode = pct_modes.get(file_prof.filename)
        if majority_pct_mode is not None and file_pct_mode in {"mixed", "decimal_float"}:
            if file_pct_mode != majority_pct_mode or file_pct_mode == "mixed":
                anomalies.append(
                    NpciAnomaly(
                        subfolder=subfolder,
                        series=series,
                        filename=file_prof.filename,
                        kind="mixed_pct_format",
                        detail=(
                            f"Percentage columns use '{file_pct_mode}' while series majority uses "
                            f"'{majority_pct_mode}'."
                        ),
                    )
                )

        tot_comma = sum(s.hygiene.comma_numeric_string_count for s in file_prof.sheets)
        tot_dash = sum(s.hygiene.dash_placeholder_count for s in file_prof.sheets)
        tot_nbsp = sum(s.hygiene.nbsp_cell_count for s in file_prof.sheets)
        tot_dbl_sp = sum(s.hygiene.double_space_entity_count for s in file_prof.sheets)
        if tot_comma > 0 or tot_dash > 0 or tot_nbsp > 0 or tot_dbl_sp > 0:
            parts: list[str] = []
            if tot_comma > 0:
                parts.append(f"comma_numeric_strings={tot_comma}")
            if tot_dash > 0:
                parts.append(f"dash_placeholders={tot_dash}")
            if tot_nbsp > 0:
                parts.append(f"nbsp_cells={tot_nbsp}")
            if tot_dbl_sp > 0:
                parts.append(f"double_space_entities={tot_dbl_sp}")
            anomalies.append(
                NpciAnomaly(
                    subfolder=subfolder,
                    series=series,
                    filename=file_prof.filename,
                    kind="cell_hygiene",
                    detail="Formatting hygiene flags: " + ", ".join(parts) + ".",
                )
            )

    return anomalies


def _detect_subfolder_duplicates(
    subfolder: str,
    files: Sequence[NpciFileProfile],
) -> list[NpciAnomaly]:
    """Flag files within the same NPCI subfolder sharing identical normalized row hashes."""
    by_hash: dict[str, list[NpciFileProfile]] = {}
    for fp in files:
        if fp.content_hash:
            by_hash.setdefault(fp.content_hash, []).append(fp)

    anomalies: list[NpciAnomaly] = []
    for digest, group in by_hash.items():
        if len(group) < 2:
            continue
        names = [f.filename for f in group]
        anomalies.append(
            NpciAnomaly(
                subfolder=subfolder,
                series=", ".join(sorted({f.series for f in group})),
                filename=", ".join(names),
                kind="duplicate_content",
                detail=(
                    f"Identical normalized row values across {len(group)} files "
                    f"(sha256={digest[:12]}...): {names}."
                ),
            )
        )
    return anomalies


def _detect_entity_variants(files: Sequence[NpciFileProfile]) -> tuple[NpciEntityVariant, ...]:
    """Collect entity spellings that collapse to the same normalized key across a subfolder."""
    grouped: dict[str, set[str]] = {}
    for fp in files:
        for sheet in fp.sheets:
            for entity in sheet.entity_values:
                key = _canonical_entity_key(entity)
                if key:
                    grouped.setdefault(key, set()).add(entity)
    variants = [
        NpciEntityVariant(canonical_key=key, variants=tuple(sorted(spellings)))
        for key, spellings in sorted(grouped.items())
        if len(spellings) > 1
    ]
    return tuple(variants)


def profile_npci_directory(npci_dir: Path) -> tuple[NpciSubfolderSummary, ...]:
    """Scan all 4 NPCI subfolders, profile every .xlsx workbook, and run deep audits."""
    summaries: list[NpciSubfolderSummary] = []
    for subfolder in NPCI_SUBFOLDERS:
        subdir = npci_dir / subfolder
        if not subdir.is_dir():
            summaries.append(NpciSubfolderSummary(subfolder=subfolder, files=(), anomalies=()))
            continue

        xlsx_paths = sorted(subdir.glob("*.xlsx"))
        file_profiles = [profile_npci_workbook(path, subfolder) for path in xlsx_paths]
        grouped: dict[str, list[NpciFileProfile]] = {}
        for fp in file_profiles:
            grouped.setdefault(fp.series, []).append(fp)

        ordered_files: list[NpciFileProfile] = []
        anomalies: list[NpciAnomaly] = []
        for series in sorted(grouped):
            series_files = sorted(grouped[series], key=_month_sort_key)
            ordered_files.extend(series_files)
            anomalies.extend(_detect_series_anomalies(subfolder, series, series_files))

        anomalies.extend(_detect_subfolder_duplicates(subfolder, ordered_files))
        entity_variants = _detect_entity_variants(ordered_files)
        summaries.append(
            NpciSubfolderSummary(
                subfolder=subfolder,
                files=tuple(ordered_files),
                anomalies=tuple(anomalies),
                entity_variants=entity_variants,
            )
        )
    return tuple(summaries)


def _quote_ident(name: str) -> str:
    """Safely double-quote a DuckDB column identifier for sort/group parameters."""
    return '"' + name.replace('"', '""') + '"'


def _collect_column_null_counts(
    rel: duckdb.DuckDBPyRelation,
    row_count: int,
) -> tuple[ColumnStats, ...]:
    """Compute non-null counts in one DuckDB streaming aggregation and derive null counts."""
    col_names = list(rel.columns)
    col_types = [str(dtype) for dtype in rel.types]
    if row_count == 0 or not col_names:
        return tuple(
            ColumnStats(name=n, dtype=t, null_count=0)
            for n, t in zip(col_names, col_types, strict=True)
        )

    aggrs = [
        FunctionExpression("count", ColumnExpression(name)).alias(f"nn_{idx}")
        for idx, name in enumerate(col_names)
    ]
    non_null_row = rel.aggregate(aggrs).fetchall()[0]
    return tuple(
        ColumnStats(name=name, dtype=dtype, null_count=int(row_count - int(non_null)))
        for name, dtype, non_null in zip(col_names, col_types, non_null_row, strict=True)
    )


def _classify_paysim_column(name: str) -> str:
    """Assign each PaySim column to its strict modeling disposition category."""
    if name in LEAKY_PAYSIM_COLUMNS:
        return "DROP_LEAKY_BALANCE"
    if name in PAYSIM_RULE_FLAG_COLUMNS:
        return "DROP_RULE_FLAG"
    if name in PAYSIM_ENTITY_ID_COLUMNS:
        return "ENTITY_ID"
    if name in PAYSIM_TARGET_COLUMNS:
        return "TARGET"
    if name in PAYSIM_BEHAVIORAL_COLUMNS:
        return "BEHAVIORAL_FEATURE"
    return "REVIEW_UNKNOWN"


def profile_paysim_csv(csv_path: Path) -> PaySimProfile:
    """Profile PaySim CSV using DuckDB's streaming relation API without loading into Python memory."""
    conn = duckdb.connect(":memory:")
    try:
        rel = conn.read_csv(str(csv_path))
        row_count = int(rel.aggregate([FunctionExpression("count")]).fetchall()[0][0])
        col_stats = _collect_column_null_counts(rel, row_count)
        col_set = set(rel.columns)

        step_min: int | None = None
        step_max: int | None = None
        if "step" in col_set and row_count > 0:
            step_row = rel.aggregate(
                [
                    FunctionExpression("min", ColumnExpression("step")),
                    FunctionExpression("max", ColumnExpression("step")),
                ]
            ).fetchall()[0]
            step_min = int(step_row[0]) if step_row[0] is not None else None
            step_max = int(step_row[1]) if step_row[1] is not None else None

        fraud_count = 0
        fraud_rate_pct = 0.0
        if "isFraud" in col_set and row_count > 0:
            fraud_row = rel.aggregate(
                [
                    FunctionExpression("sum", ColumnExpression("isFraud")),
                    FunctionExpression("avg", ColumnExpression("isFraud")),
                ]
            ).fetchall()[0]
            fraud_count = int(fraud_row[0] or 0)
            fraud_rate_pct = float(fraud_row[1] or 0.0) * 100.0

        flagged_fraud_count = 0
        flagged_fraud_overlap_count = 0
        if "isFlaggedFraud" in col_set and row_count > 0:
            flagged_fraud_count = int(
                rel.filter(ColumnExpression("isFlaggedFraud") == ConstantExpression(1))
                .aggregate([FunctionExpression("count")])
                .fetchall()[0][0]
            )
            if "isFraud" in col_set:
                flagged_fraud_overlap_count = int(
                    rel.filter(
                        (ColumnExpression("isFlaggedFraud") == ConstantExpression(1))
                        & (ColumnExpression("isFraud") == ConstantExpression(1))
                    )
                    .aggregate([FunctionExpression("count")])
                    .fetchall()[0][0]
                )

        zero_amount_count = 0
        zero_amount_fraud_count = 0
        if "amount" in col_set and row_count > 0:
            zero_amount_count = int(
                rel.filter(ColumnExpression("amount") == ConstantExpression(0.0))
                .aggregate([FunctionExpression("count")])
                .fetchall()[0][0]
            )
            if "isFraud" in col_set:
                zero_amount_fraud_count = int(
                    rel.filter(
                        (ColumnExpression("amount") == ConstantExpression(0.0))
                        & (ColumnExpression("isFraud") == ConstantExpression(1))
                    )
                    .aggregate([FunctionExpression("count")])
                    .fetchall()[0][0]
                )

        type_breakdown: list[PaySimTypeBreakdown] = []
        if "type" in col_set and row_count > 0:
            aggrs = [ColumnExpression("type"), FunctionExpression("count").alias("cnt")]
            if "isFraud" in col_set:
                aggrs.extend(
                    [
                        FunctionExpression("sum", ColumnExpression("isFraud")).alias("fraud_cnt"),
                        FunctionExpression("avg", ColumnExpression("isFraud")).alias("fraud_rate"),
                    ]
                )
            rows = rel.aggregate(aggrs, group_expr=_quote_ident("type")).sort("cnt DESC").fetchall()
            for row in rows:
                tx_type = str(row[0])
                cnt = int(row[1])
                f_cnt = int(row[2] or 0) if len(row) > 2 else 0
                f_rate = float(row[3] or 0.0) * 100.0 if len(row) > 3 else 0.0
                type_breakdown.append(
                    PaySimTypeBreakdown(
                        tx_type=tx_type,
                        row_count=cnt,
                        share_pct=(cnt / row_count) * 100.0,
                        fraud_count=f_cnt,
                        fraud_rate_pct=f_rate,
                    )
                )

        leaky_present = tuple(col for col in LEAKY_PAYSIM_COLUMNS if col in col_set)
        leaky_missing = tuple(col for col in LEAKY_PAYSIM_COLUMNS if col not in col_set)
        return PaySimProfile(
            file_path=csv_path.as_posix(),
            row_count=row_count,
            columns=col_stats,
            step_min=step_min,
            step_max=step_max,
            fraud_count=fraud_count,
            fraud_rate_pct=fraud_rate_pct,
            type_breakdown=tuple(type_breakdown),
            leaky_columns_present=leaky_present,
            leaky_columns_missing=leaky_missing,
            flagged_fraud_count=flagged_fraud_count,
            flagged_fraud_overlap_count=flagged_fraud_overlap_count,
            zero_amount_count=zero_amount_count,
            zero_amount_fraud_count=zero_amount_fraud_count,
        )
    finally:
        conn.close()


def _is_categorical_profile_column(name: str, dtype: str) -> bool:
    """Select categorical, payment, status, and return columns while skipping raw ID keys."""
    if dtype not in _CATEGORICAL_DTYPES:
        return False
    lower = name.lower()
    if lower.endswith("_id") or lower == "id":
        return False
    return True


def _detect_return_column(columns: set[str]) -> str | None:
    """Find the boolean or binary return flag column if present."""
    for candidate in ("is_returned", "returned", "is_return"):
        if candidate in columns:
            return candidate
    return None


def _detect_payment_column(columns: set[str]) -> str | None:
    """Find the payment method column if present."""
    for candidate in ("payment_method", "payment_mode", "payment_type"):
        if candidate in columns:
            return candidate
    return None


def _detect_rto_status_column(columns: set[str]) -> str | None:
    """Find item_status or order_status if present for RTO rate calculation."""
    for candidate in ("item_status", "order_status"):
        if candidate in columns:
            return candidate
    return None


def _parse_iso_datetime(raw: str | None) -> datetime | None:
    """Parse DuckDB date or timestamp string into a datetime object."""
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


def _detect_cod_type_warnings(columns: Sequence[ColumnStats]) -> tuple[str, ...]:
    """Flag columns whose DuckDB-inferred type conflicts with naming conventions."""
    warnings: list[str] = []
    for col in columns:
        lower = col.name.lower()
        if (lower.startswith("is_") or lower.startswith("has_")) and col.dtype != "BOOLEAN":
            warnings.append(
                f"`{col.name}` inferred as `{col.dtype}` instead of `BOOLEAN` "
                f"(null_count={col.null_count:,})."
            )
        elif (lower.endswith("_date") or lower.endswith("_datetime")) and (
            col.dtype not in _DATE_DTYPES
        ):
            warnings.append(
                f"`{col.name}` inferred as `{col.dtype}` instead of a temporal date/timestamp type."
            )
    return tuple(warnings)


def _detect_right_censoring(date_ranges: Sequence[DateRangeSummary]) -> str | None:
    """Flag right-censoring when delivered_datetime exceeds order_datetime max."""
    by_name = {dr.column_name: dr for dr in date_ranges}
    order_dr = by_name.get("order_datetime")
    delivered_dr = by_name.get("delivered_datetime")
    if order_dr is None or delivered_dr is None:
        return None
    order_max = _parse_iso_datetime(order_dr.max_value)
    delivered_max = _parse_iso_datetime(delivered_dr.max_value)
    if order_max is None or delivered_max is None or delivered_max <= order_max:
        return None
    ret_dr = by_name.get("return_requested_date")
    ret_note = (
        f" while `return_requested_date` max is `{ret_dr.max_value}`"
        if ret_dr is not None and ret_dr.max_value is not None
        else ""
    )
    return (
        f"Right-censoring detected: `delivered_datetime` max (`{delivered_dr.max_value}`) exceeds "
        f"`order_datetime` max (`{order_dr.max_value}`){ret_note}. Late-period orders lack a "
        "complete post-delivery return/RTO maturity window."
    )


def profile_cod_rto_csv(
    csv_path: Path,
    top_k: int = 6,
    full_display_threshold: int = _DEFAULT_FULL_CATEGORICAL_THRESHOLD,
) -> CodRtoProfile:
    """Profile India E-Commerce Orders & Returns CSV using DuckDB's streaming relation API."""
    conn = duckdb.connect(":memory:")
    try:
        rel = conn.read_csv(str(csv_path))
        row_count = int(rel.aggregate([FunctionExpression("count")]).fetchall()[0][0])
        col_stats = _collect_column_null_counts(rel, row_count)
        col_set = set(rel.columns)

        distinct_orders: int | None = None
        if "order_id" in col_set:
            distinct_orders = int(
                rel.select(ColumnExpression("order_id"))
                .distinct()
                .aggregate([FunctionExpression("count")])
                .fetchall()[0][0]
            )

        distinct_customers: int | None = None
        if "customer_id" in col_set:
            distinct_customers = int(
                rel.select(ColumnExpression("customer_id"))
                .distinct()
                .aggregate([FunctionExpression("count")])
                .fetchall()[0][0]
            )

        order_status_breakdown: list[tuple[str, int]] = []
        if "order_id" in col_set and "order_status" in col_set and row_count > 0:
            rows = (
                rel.select(ColumnExpression("order_id"), ColumnExpression("order_status"))
                .distinct()
                .aggregate(
                    [ColumnExpression("order_status"), FunctionExpression("count").alias("cnt")],
                    group_expr=_quote_ident("order_status"),
                )
                .sort("cnt DESC")
                .fetchall()
            )
            order_status_breakdown = [
                (("NULL" if r[0] is None else str(r[0])), int(r[1])) for r in rows
            ]

        date_ranges: list[DateRangeSummary] = []
        for col in col_stats:
            if col.dtype in _DATE_DTYPES and row_count > 0:
                mn, mx = rel.aggregate(
                    [
                        FunctionExpression("min", ColumnExpression(col.name)),
                        FunctionExpression("max", ColumnExpression(col.name)),
                    ]
                ).fetchall()[0]
                date_ranges.append(
                    DateRangeSummary(
                        column_name=col.name,
                        dtype=col.dtype,
                        min_value=str(mn) if mn is not None else None,
                        max_value=str(mx) if mx is not None else None,
                    )
                )

        categorical_summaries: list[CategoricalColumnSummary] = []
        for col in col_stats:
            if not _is_categorical_profile_column(col.name, col.dtype):
                continue
            distinct_count = int(
                rel.select(ColumnExpression(col.name))
                .distinct()
                .aggregate([FunctionExpression("count")])
                .fetchall()[0][0]
            )
            limit_val = distinct_count if distinct_count <= full_display_threshold else top_k
            truncated = distinct_count > full_display_threshold
            top_rows = (
                rel.aggregate(
                    [ColumnExpression(col.name), FunctionExpression("count").alias("cnt")],
                    group_expr=_quote_ident(col.name),
                )
                .sort("cnt DESC")
                .limit(limit_val)
                .fetchall()
            )
            top_values = tuple(
                (("NULL" if r[0] is None else str(r[0])), int(r[1])) for r in top_rows
            )
            categorical_summaries.append(
                CategoricalColumnSummary(
                    column_name=col.name,
                    distinct_count=distinct_count,
                    top_values=top_values,
                    truncated=truncated,
                )
            )

        return_col = _detect_return_column(col_set)
        payment_col = _detect_payment_column(col_set)
        rto_status_col = _detect_rto_status_column(col_set)

        status_return_crosstab: list[StatusReturnCrossTabRow] = []
        if "order_status" in col_set and return_col is not None and row_count > 0:
            has_return_status = "return_status" in col_set
            group_cols = ["order_status", return_col]
            aggr_cols = [ColumnExpression("order_status"), ColumnExpression(return_col)]
            if has_return_status:
                group_cols.append("return_status")
                aggr_cols.append(ColumnExpression("return_status"))
            aggr_cols.append(FunctionExpression("count").alias("cnt"))
            group_expr = ", ".join(_quote_ident(c) for c in group_cols)
            xtab_rows = (
                rel.aggregate(aggr_cols, group_expr=group_expr)
                .sort(f"{_quote_ident('order_status')}, cnt DESC")
                .fetchall()
            )
            for r in xtab_rows:
                status_return_crosstab.append(
                    StatusReturnCrossTabRow(
                        order_status="NULL" if r[0] is None else str(r[0]),
                        is_returned="NULL" if r[1] is None else str(r[1]),
                        return_status=(
                            ("NULL" if r[2] is None else str(r[2])) if has_return_status else None
                        ),
                        row_count=int(r[3] if has_return_status else r[2]),
                    )
                )

        overall_return_count: int | None = None
        overall_return_rate_pct: float | None = None
        if return_col is not None and row_count > 0:
            ret_val = (
                rel.filter(ColumnExpression(return_col) == ConstantExpression(True))
                .aggregate([FunctionExpression("count")])
                .fetchall()[0][0]
            )
            overall_return_count = int(ret_val or 0)
            overall_return_rate_pct = (overall_return_count / row_count) * 100.0

        overall_rto_count: int | None = None
        overall_rto_rate_pct: float | None = None
        if rto_status_col is not None and row_count > 0:
            rto_filter = FunctionExpression(
                "starts_with", ColumnExpression(rto_status_col), ConstantExpression("RTO")
            )
            rto_val = rel.filter(rto_filter).aggregate([FunctionExpression("count")]).fetchall()[0][
                0
            ]
            overall_rto_count = int(rto_val or 0)
            overall_rto_rate_pct = (overall_rto_count / row_count) * 100.0

        payment_breakdowns: list[PaymentReturnBreakdown] = []
        if payment_col is not None and return_col is not None and row_count > 0:
            total_rows_by_pm = {
                ("NULL" if r[0] is None else str(r[0])): int(r[1])
                for r in rel.aggregate(
                    [ColumnExpression(payment_col), FunctionExpression("count").alias("cnt")],
                    group_expr=_quote_ident(payment_col),
                )
                .sort("cnt DESC")
                .fetchall()
            }
            returned_by_pm = {
                ("NULL" if r[0] is None else str(r[0])): int(r[1])
                for r in rel.filter(ColumnExpression(return_col) == ConstantExpression(True))
                .aggregate(
                    [ColumnExpression(payment_col), FunctionExpression("count").alias("cnt")],
                    group_expr=_quote_ident(payment_col),
                )
                .fetchall()
            }
            rto_by_pm: dict[str, int] | None = None
            if rto_status_col is not None:
                rto_filter = FunctionExpression(
                    "starts_with", ColumnExpression(rto_status_col), ConstantExpression("RTO")
                )
                rto_by_pm = {
                    ("NULL" if r[0] is None else str(r[0])): int(r[1])
                    for r in rel.filter(rto_filter)
                    .aggregate(
                        [ColumnExpression(payment_col), FunctionExpression("count").alias("cnt")],
                        group_expr=_quote_ident(payment_col),
                    )
                    .fetchall()
                }

            for pm_name, pm_total in total_rows_by_pm.items():
                pm_ret = returned_by_pm.get(pm_name, 0)
                pm_rto = rto_by_pm.get(pm_name, 0) if rto_by_pm is not None else None
                payment_breakdowns.append(
                    PaymentReturnBreakdown(
                        payment_method=pm_name,
                        total_rows=pm_total,
                        returned_count=pm_ret,
                        returned_rate_pct=(pm_ret / pm_total) * 100.0 if pm_total > 0 else 0.0,
                        rto_count=pm_rto,
                        rto_rate_pct=(
                            (pm_rto / pm_total) * 100.0
                            if (pm_rto is not None and pm_total > 0)
                            else None
                        ),
                    )
                )

        right_censoring_warning = _detect_right_censoring(date_ranges)
        type_warnings = _detect_cod_type_warnings(col_stats)
        post_checkout_columns = tuple(
            col.name for col in col_stats if col.name in POST_CHECKOUT_COD_COLUMNS
        )

        return CodRtoProfile(
            file_path=csv_path.as_posix(),
            row_count=row_count,
            distinct_orders=distinct_orders,
            distinct_customers=distinct_customers,
            columns=col_stats,
            date_ranges=tuple(date_ranges),
            categorical_summaries=tuple(categorical_summaries),
            overall_return_count=overall_return_count,
            overall_return_rate_pct=overall_return_rate_pct,
            overall_rto_count=overall_rto_count,
            overall_rto_rate_pct=overall_rto_rate_pct,
            payment_breakdowns=tuple(payment_breakdowns),
            order_status_breakdown=tuple(order_status_breakdown),
            status_return_crosstab=tuple(status_return_crosstab),
            right_censoring_warning=right_censoring_warning,
            type_warnings=type_warnings,
            post_checkout_columns=post_checkout_columns,
        )
    finally:
        conn.close()


def profile_raw_data(raw_dir: Path) -> DataProfileReport:
    """Profile all NPCI, PaySim, and COD/RTO datasets found under raw_dir."""
    npci_dir = raw_dir / "npci"
    npci_summaries = profile_npci_directory(npci_dir) if npci_dir.is_dir() else ()

    paysim_dir = raw_dir / "paysim"
    paysim_csvs = sorted(paysim_dir.glob("*.csv")) if paysim_dir.is_dir() else []
    paysim_profile = profile_paysim_csv(paysim_csvs[0]) if paysim_csvs else None

    cod_dir = raw_dir / "cod_rto"
    cod_csvs = sorted(cod_dir.glob("*.csv")) if cod_dir.is_dir() else []
    cod_profile = profile_cod_rto_csv(cod_csvs[0]) if cod_csvs else None

    return DataProfileReport(
        npci_subfolders=npci_summaries,
        paysim=paysim_profile,
        cod_rto=cod_profile,
    )


def _escape_md(text: str) -> str:
    """Escape pipe characters for Markdown table cells."""
    return text.replace("|", "\\|")


def _render_npci_markdown(subfolders: Sequence[NpciSubfolderSummary]) -> list[str]:
    """Render Section 1 (NPCI UPI Excel Reports) of the Markdown profile."""
    total_files = sum(len(s.files) for s in subfolders)
    total_anomalies = sum(len(s.anomalies) for s in subfolders)
    lines: list[str] = [
        "## 1. NPCI UPI Ecosystem Excel Reports (`data/raw/npci/`)",
        "",
        f"- **Subfolders scanned:** {len(subfolders)}",
        f"- **Total `.xlsx` files profiled:** {total_files}",
        f"- **Total anomalies & hygiene flags detected:** {total_anomalies}",
        "",
    ]

    for idx, summary in enumerate(subfolders, start=1):
        lines.append(f"### 1.{idx} `{summary.subfolder}/` ({len(summary.files)} files)")
        lines.append("")
        if not summary.files:
            lines.append("_No `.xlsx` files found._")
            lines.append("")
            continue

        lines.append(
            "| File | Series | Month | Sheets | Header Row(s) | Cols | Data Rows | "
            "Hash (12) | Exact Column Names |"
        )
        lines.append("| :--- | :--- | :--- | :--- | :--- | ---: | ---: | :--- | :--- |")
        for fp in summary.files:
            short_hash = fp.content_hash[:12] if fp.content_hash else "-"
            for sheet in fp.sheets:
                hdr = (
                    f"{sheet.header_row_index}-{sheet.sub_header_row_index}"
                    if sheet.sub_header_row_index is not None
                    else str(sheet.header_row_index)
                )
                cols_str = ", ".join(f"`{_escape_md(c)}`" for c in sheet.columns)
                sheets_str = _escape_md(", ".join(s.sheet_name for s in fp.sheets))
                lines.append(
                    f"| `{_escape_md(fp.filename)}` | `{_escape_md(fp.series)}` | "
                    f"{fp.month_label or '-'} | `{sheets_str}` | {hdr} | "
                    f"{len(sheet.columns)} | {sheet.data_row_count:,} | `{short_hash}` | "
                    f"{cols_str} |"
                )
        lines.append("")

        lines.append("**Cross-Month Schema, Duplicate, Banner & Hygiene Audit:**")
        if summary.anomalies:
            for anomaly in summary.anomalies:
                lines.append(
                    f"- **[{anomaly.kind.upper()}]** `{anomaly.filename}` "
                    f"(`{anomaly.series}`): {anomaly.detail}"
                )
        else:
            lines.append(
                "- No schema, sheet, duplicate, banner, hygiene, or row-count anomalies detected."
            )

        if summary.entity_variants:
            max_show = 15
            shown = summary.entity_variants[:max_show]
            lines.append("")
            lines.append(
                f"**Entity Name Variants ({len(summary.entity_variants)} canonical group(s) "
                f"with inconsistent spellings):**"
            )
            for ev in shown:
                opts = ", ".join(f"`{_escape_md(v)}`" for v in ev.variants)
                lines.append(f"- `{_escape_md(ev.canonical_key)}`: {opts}")
            if len(summary.entity_variants) > max_show:
                remaining = len(summary.entity_variants) - max_show
                lines.append(f"- _...and {remaining} additional entity variant group(s)._")
        lines.append("")
    return lines


def _render_paysim_markdown(paysim: PaySimProfile | None) -> list[str]:
    """Render Section 2 (PaySim Fraud CSV) of the Markdown profile."""
    lines: list[str] = ["## 2. PaySim Mobile Money Fraud Dataset (`data/raw/paysim/`)", ""]
    if paysim is None:
        lines.extend(["_No PaySim CSV file found._", ""])
        return lines

    lines.extend(
        [
            f"- **Source file:** `{paysim.file_path}`",
            f"- **Total rows:** {paysim.row_count:,}",
            f"- **Columns:** {len(paysim.columns)}",
            f"- **`step` range:** {paysim.step_min} to {paysim.step_max}",
            f"- **Overall `isFraud`:** {paysim.fraud_count:,} ({paysim.fraud_rate_pct:.4f}%)",
            "",
            "### Deep Data-Quality & Leakage Guardrails",
            (
                "- **Leaky balance columns (`DROP_LEAKY_BALANCE`):** "
                + ", ".join(f"`{col}`" for col in paysim.leaky_columns_present)
                if paysim.leaky_columns_present
                else "- None of the 4 leaky balance columns detected."
            ),
            (
                f"- **Rule flag (`isFlaggedFraud` -> `DROP_RULE_FLAG`):** "
                f"{paysim.flagged_fraud_count:,} rows flagged "
                f"({paysim.flagged_fraud_overlap_count:,} overlap with `isFraud=1`)."
            ),
            (
                f"- **Zero-amount transactions (`amount == 0.0`):** "
                f"{paysim.zero_amount_count:,} rows "
                f"({paysim.zero_amount_fraud_count:,} with `isFraud=1`)."
            ),
        ]
    )
    if paysim.leaky_columns_missing:
        missing = ", ".join(f"`{c}`" for c in paysim.leaky_columns_missing)
        lines.append(f"- **Leaky columns not present in schema:** {missing}")
    lines.extend(
        [
            "",
            "### Schema, Null Counts & Modeling Disposition",
            "",
            "| Column | DuckDB Type | Null Count | Modeling Disposition |",
            "| :--- | :--- | ---: | :--- |",
        ]
    )
    for col in paysim.columns:
        disposition = f"`{_classify_paysim_column(col.name)}`"
        lines.append(f"| `{col.name}` | `{col.dtype}` | {col.null_count:,} | {disposition} |")

    lines.extend(
        [
            "",
            "### Transaction `type` Distribution & Fraud Breakdown",
            "",
            "| `type` | Rows | Share % | `isFraud` Count | `isFraud` Rate % |",
            "| :--- | ---: | ---: | ---: | ---: |",
        ]
    )
    for row in paysim.type_breakdown:
        lines.append(
            f"| `{row.tx_type}` | {row.row_count:,} | {row.share_pct:.2f}% | "
            f"{row.fraud_count:,} | {row.fraud_rate_pct:.4f}% |"
        )
    lines.append("")
    return lines


def _render_cod_rto_markdown(cod: CodRtoProfile | None) -> list[str]:
    """Render Section 3 (India E-Commerce Orders & Returns CSV) of the Markdown profile."""
    lines: list[str] = ["## 3. India E-Commerce Orders & Returns (`data/raw/cod_rto/`)", ""]
    if cod is None:
        lines.extend(["_No COD/RTO CSV file found._", ""])
        return lines

    lines.extend(
        [
            f"- **Source file:** `{cod.file_path}`",
            f"- **Total rows (order-item level):** {cod.row_count:,}",
        ]
    )
    if cod.distinct_orders is not None:
        lines.append(f"- **Distinct `order_id` (order grain):** {cod.distinct_orders:,}")
    if cod.distinct_customers is not None:
        lines.append(f"- **Distinct `customer_id`:** {cod.distinct_customers:,}")
    if cod.overall_return_count is not None and cod.overall_return_rate_pct is not None:
        lines.append(
            f"- **Overall `is_returned=True` (item level):** "
            f"{cod.overall_return_count:,} ({cod.overall_return_rate_pct:.2f}%)"
        )
    if cod.overall_rto_count is not None and cod.overall_rto_rate_pct is not None:
        lines.append(
            f"- **Overall `RTO` (item level):** "
            f"{cod.overall_rto_count:,} ({cod.overall_rto_rate_pct:.2f}%)"
        )

    if cod.order_status_breakdown:
        lines.extend(
            [
                "",
                "### Order-Level Status Breakdown (`order_id` grain)",
                "",
                "| `order_status` | Distinct Orders |",
                "| :--- | ---: |",
            ]
        )
        for status_label, ord_cnt in cod.order_status_breakdown:
            lines.append(f"| `{_escape_md(status_label)}` | {ord_cnt:,} |")

    if cod.status_return_crosstab:
        has_ret_status = any(row.return_status is not None for row in cod.status_return_crosstab)
        lines.extend(["", "### Cross-Tab: `order_status` x `is_returned`", ""])
        if has_ret_status:
            lines.append("| `order_status` | `is_returned` | `return_status` | Item Rows |")
            lines.append("| :--- | :--- | :--- | ---: |")
            for row in cod.status_return_crosstab:
                rs_label = row.return_status if row.return_status is not None else "NULL"
                lines.append(
                    f"| `{_escape_md(row.order_status)}` | `{row.is_returned}` | "
                    f"`{_escape_md(rs_label)}` | {row.row_count:,} |"
                )
        else:
            lines.append("| `order_status` | `is_returned` | Item Rows |")
            lines.append("| :--- | :--- | ---: |")
            for row in cod.status_return_crosstab:
                lines.append(
                    f"| `{_escape_md(row.order_status)}` | `{row.is_returned}` | "
                    f"{row.row_count:,} |"
                )

    if cod.type_warnings or cod.right_censoring_warning:
        lines.extend(["", "### Data-Quality & Leakage Warnings", ""])
        if cod.right_censoring_warning:
            lines.append(f"- **[RIGHT_CENSORING]** {cod.right_censoring_warning}")
        for warn in cod.type_warnings:
            lines.append(f"- **[UNEXPECTED_TYPE]** {warn}")

    if cod.post_checkout_columns:
        cols_list = ", ".join(f"`{c}`" for c in cod.post_checkout_columns)
        lines.extend(
            [
                "",
                "### Post-Checkout Columns (`EXCLUDE_FROM_CHECKOUT_INFERENCE`)",
                "",
                f"Must be excluded from checkout-time inference ({len(cod.post_checkout_columns)} "
                f"columns): {cols_list}",
            ]
        )

    lines.extend(
        [
            "",
            "### Schema, Null Counts & Inference Disposition",
            "",
            "| Column | DuckDB Type | Null Count | Checkout Inference Disposition |",
            "| :--- | :--- | ---: | :--- |",
        ]
    )
    for col in cod.columns:
        disposition = (
            "`EXCLUDE_FROM_CHECKOUT_INFERENCE`"
            if col.name in POST_CHECKOUT_COD_COLUMNS
            else "Checkout-time candidate"
        )
        lines.append(f"| `{col.name}` | `{col.dtype}` | {col.null_count:,} | {disposition} |")

    if cod.date_ranges:
        lines.extend(
            [
                "",
                "### Temporal Bounds (Min / Max)",
                "",
                "| Column | DuckDB Type | Min | Max |",
                "| :--- | :--- | :--- | :--- |",
            ]
        )
        for dr in cod.date_ranges:
            lines.append(
                f"| `{dr.column_name}` | `{dr.dtype}` | `{dr.min_value}` | `{dr.max_value}` |"
            )

    if cod.payment_breakdowns:
        lines.extend(
            [
                "",
                "### Return & RTO Rate by Payment Method (Item Level)",
                "",
                "| Payment Method | Rows | Returned (`is_returned`) | Return Rate % | "
                "RTO Count | RTO Rate % |",
                "| :--- | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for pb in cod.payment_breakdowns:
            rto_c = f"{pb.rto_count:,}" if pb.rto_count is not None else "-"
            rto_r = f"{pb.rto_rate_pct:.2f}%" if pb.rto_rate_pct is not None else "-"
            lines.append(
                f"| `{_escape_md(pb.payment_method)}` | {pb.total_rows:,} | "
                f"{pb.returned_count:,} | {pb.returned_rate_pct:.2f}% | {rto_c} | {rto_r} |"
            )

    if cod.categorical_summaries:
        lines.extend(
            [
                "",
                "### Categorical, Payment, Status & Return Columns",
                "",
                "| Column | Distinct Count | Values (Count) |",
                "| :--- | ---: | :--- |",
            ]
        )
        for cat in cod.categorical_summaries:
            val_str = ", ".join(f"`{_escape_md(val)}` ({cnt:,})" for val, cnt in cat.top_values)
            if cat.truncated:
                val_str += f" _(top {len(cat.top_values)} of {cat.distinct_count})_"
            lines.append(f"| `{cat.column_name}` | {cat.distinct_count:,} | {val_str} |")

    lines.append("")
    return lines


def render_markdown_report(report: DataProfileReport) -> str:
    """Format a complete DataProfileReport into a concise, structured Markdown document."""
    lines: list[str] = [
        "# PaymentProject Raw Data Profile",
        "",
        "Generated via read-only inspection (`src/payment_project/data/profiler.py`). "
        "Source datasets under `data/raw/` remain untouched.",
        "",
    ]
    lines.extend(_render_npci_markdown(report.npci_subfolders))
    lines.extend(_render_paysim_markdown(report.paysim))
    lines.extend(_render_cod_rto_markdown(report.cod_rto))
    return "\n".join(lines).rstrip() + "\n"


def write_data_profile_report(raw_dir: Path, output_path: Path) -> DataProfileReport:
    """Profile raw_dir and write the Markdown report to output_path."""
    report = profile_raw_data(raw_dir)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(render_markdown_report(report), encoding="utf-8")
    return report


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for the raw data profiler."""
    parser = argparse.ArgumentParser(
        description="Profile raw NPCI, PaySim, and COD/RTO datasets (read-only)."
    )
    parser.add_argument(
        "--raw-dir",
        type=Path,
        default=Path("data/raw"),
        help="Path to read-only raw datasets directory (default: data/raw).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("docs/data_profile.md"),
        help="Destination Markdown report path (default: docs/data_profile.md).",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> None:
    """CLI entrypoint for generating the Markdown raw data profile report."""
    args = _parse_args(argv)
    write_data_profile_report(args.raw_dir, args.output)


if __name__ == "__main__":
    main()
