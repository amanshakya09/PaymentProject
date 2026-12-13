"""Read-only dataset profiler for NPCI UPI Excel reports, PaySim CSV, and COD/RTO CSV."""

from __future__ import annotations

import argparse
import re
import statistics
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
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

_MONTH_ORDER: dict[str, int] = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}
_NUMERIC_TEXT_RE = re.compile(r"^[+-]?\d[\d,]*(\.\d+)?%?$|^-+$")
_YEAR_MONTH_TOKEN_RE = re.compile(
    r"[-_](20\d{2})[-_](Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec|\d{2})\b",
    re.IGNORECASE,
)
_MONTH_YEAR_TOKEN_RE = re.compile(
    r"[-_](Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[-_]?(20\d{2})\b",
    re.IGNORECASE,
)
_DATE_DTYPES = frozenset({"DATE", "TIMESTAMP", "TIMESTAMP_NS", "TIMESTAMPTZ", "TIMESTAMP WITH TIME ZONE"})
_CATEGORICAL_DTYPES = frozenset({"VARCHAR", "BOOLEAN"})


@dataclass(frozen=True)
class NpciSheetProfile:
    """Profile metadata for a single worksheet inside an NPCI Excel workbook."""

    sheet_name: str
    header_row_index: int
    sub_header_row_index: int | None
    columns: tuple[str, ...]
    data_row_count: int
    title_banner: str | None = None


@dataclass(frozen=True)
class NpciFileProfile:
    """Profile metadata for a single NPCI Excel workbook."""

    subfolder: str
    series: str
    month_label: str | None
    filename: str
    sheets: tuple[NpciSheetProfile, ...]


@dataclass(frozen=True)
class NpciAnomaly:
    """Schema, sheet, or row-count anomaly detected across an NPCI report series."""

    subfolder: str
    series: str
    filename: str
    kind: str
    detail: str


@dataclass(frozen=True)
class NpciSubfolderSummary:
    """Aggregated NPCI profiles and cross-month schema comparison for one subfolder."""

    subfolder: str
    files: tuple[NpciFileProfile, ...]
    anomalies: tuple[NpciAnomaly, ...]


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


@dataclass(frozen=True)
class CategoricalColumnSummary:
    """Cardinality and top values for a categorical, status, payment, or return column."""

    column_name: str
    distinct_count: int
    top_values: tuple[tuple[str, int], ...]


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

    # Sub-header rows either leave leading ID columns blank or fill blank slots under merged parent headers.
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


def _profile_excel_sheet(rows: Iterable[Sequence[object]], sheet_name: str) -> NpciSheetProfile:
    """Profile a single openpyxl worksheet's row stream in one read-only pass."""
    banner_parts: list[str] = []
    header_row_index = 0
    sub_header_row_index: int | None = None
    header_raw: list[object] = []
    sub_header_raw: list[object] | None = None
    data_row_count = 0
    awaiting_sub_header = False

    for excel_row_idx, raw_row in enumerate(rows, start=1):
        trimmed = _trim_row(raw_row)
        if not trimmed:
            continue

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
            # Fallback if table starts without a multi-column text header.
            header_row_index = excel_row_idx
            header_raw = trimmed
            continue

        if awaiting_sub_header:
            awaiting_sub_header = False
            if excel_row_idx == header_row_index + 1 and _looks_like_sub_header(header_raw, trimmed):
                sub_header_row_index = excel_row_idx
                sub_header_raw = trimmed
                continue

        data_row_count += 1

    columns = _combine_header_rows(header_raw, sub_header_raw) if header_row_index > 0 else ()
    title_banner = " | ".join(banner_parts) if banner_parts else None
    return NpciSheetProfile(
        sheet_name=sheet_name,
        header_row_index=header_row_index,
        sub_header_row_index=sub_header_row_index,
        columns=columns,
        data_row_count=data_row_count,
        title_banner=title_banner,
    )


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


def _month_sort_key(file_profile: NpciFileProfile) -> tuple[int, int, str]:
    """Sort monthly NPCI files chronologically when month tokens exist."""
    label = file_profile.month_label or ""
    parts = label.split("-")
    if len(parts) == 2 and parts[0].isdigit():
        year = int(parts[0])
        mon = _MONTH_ORDER.get(parts[1][:3].lower(), 99)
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
    return NpciFileProfile(
        subfolder=subfolder,
        series=series,
        month_label=month_label,
        filename=path.name,
        sheets=sheets,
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
    """Compare monthly workbooks inside a single NPCI series for schema, sheet, or row drift."""
    anomalies: list[NpciAnomaly] = []
    if not series_files:
        return anomalies

    baseline = _select_series_baseline(series_files)
    baseline_sheet_names = tuple(s.sheet_name for s in baseline.sheets)
    baseline_primary = baseline.sheets[0] if baseline.sheets else None

    row_counts = [sum(s.data_row_count for s in f.sheets) for f in series_files]
    median_rows = statistics.median(row_counts) if row_counts else 0.0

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
                        f"Expected sheets {list(baseline_sheet_names)}, found {list(file_sheet_names)} "
                        f"(missing={missing_sheets}, extra={extra_sheets})."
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
                            f"Header row ({primary.header_row_index}, sub={primary.sub_header_row_index}) "
                            f"differs from baseline ({baseline_primary.header_row_index}, "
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
                            f"{len(baseline_primary.columns)}): missing={missing_cols}, added={added_cols}."
                        ),
                    )
                )

        if total_rows == 0 or (median_rows > 0 and abs(total_rows - median_rows) / median_rows > 0.25):
            anomalies.append(
                NpciAnomaly(
                    subfolder=subfolder,
                    series=series,
                    filename=file_prof.filename,
                    kind="row_count_anomaly",
                    detail=f"Total data rows={total_rows} deviates from series median={median_rows:.1f}.",
                )
            )

    return anomalies


def profile_npci_directory(npci_dir: Path) -> tuple[NpciSubfolderSummary, ...]:
    """Scan all 4 NPCI subfolders, profile every .xlsx workbook, and compare schemas."""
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

        summaries.append(
            NpciSubfolderSummary(
                subfolder=subfolder,
                files=tuple(ordered_files),
                anomalies=tuple(anomalies),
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
        return tuple(ColumnStats(name=n, dtype=t, null_count=0) for n, t in zip(col_names, col_types, strict=True))

    aggrs = [FunctionExpression("count", ColumnExpression(name)).alias(f"nn_{idx}") for idx, name in enumerate(col_names)]
    non_null_row = rel.aggregate(aggrs).fetchall()[0]
    return tuple(
        ColumnStats(name=name, dtype=dtype, null_count=int(row_count - int(non_null)))
        for name, dtype, non_null in zip(col_names, col_types, non_null_row, strict=True)
    )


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


def profile_cod_rto_csv(csv_path: Path, top_k: int = 6) -> CodRtoProfile:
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
                rel.select(ColumnExpression("order_id")).distinct().aggregate([FunctionExpression("count")]).fetchall()[0][0]
            )

        distinct_customers: int | None = None
        if "customer_id" in col_set:
            distinct_customers = int(
                rel.select(ColumnExpression("customer_id")).distinct().aggregate([FunctionExpression("count")]).fetchall()[0][0]
            )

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
                rel.select(ColumnExpression(col.name)).distinct().aggregate([FunctionExpression("count")]).fetchall()[0][0]
            )
            top_rows = (
                rel.aggregate(
                    [ColumnExpression(col.name), FunctionExpression("count").alias("cnt")],
                    group_expr=_quote_ident(col.name),
                )
                .sort("cnt DESC")
                .limit(top_k)
                .fetchall()
            )
            top_values = tuple((("NULL" if r[0] is None else str(r[0])), int(r[1])) for r in top_rows)
            categorical_summaries.append(
                CategoricalColumnSummary(
                    column_name=col.name,
                    distinct_count=distinct_count,
                    top_values=top_values,
                )
            )

        return_col = _detect_return_column(col_set)
        payment_col = _detect_payment_column(col_set)
        rto_status_col = _detect_rto_status_column(col_set)

        overall_return_count: int | None = None
        overall_return_rate_pct: float | None = None
        if return_col is not None and row_count > 0:
            ret_val = rel.filter(ColumnExpression(return_col) == ConstantExpression(True)).aggregate(
                [FunctionExpression("count")]
            ).fetchall()[0][0]
            overall_return_count = int(ret_val or 0)
            overall_return_rate_pct = (overall_return_count / row_count) * 100.0

        overall_rto_count: int | None = None
        overall_rto_rate_pct: float | None = None
        if rto_status_col is not None and row_count > 0:
            rto_filter = FunctionExpression("starts_with", ColumnExpression(rto_status_col), ConstantExpression("RTO"))
            rto_val = rel.filter(rto_filter).aggregate([FunctionExpression("count")]).fetchall()[0][0]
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
                        rto_rate_pct=((pm_rto / pm_total) * 100.0 if (pm_rto is not None and pm_total > 0) else None),
                    )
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
        )
    finally:
        conn.close()


def profile_raw_data(raw_dir: Path) -> DataProfileReport:
    """Profile all NPCI, PaySim, and COD/RTO datasets found under raw_dir."""
    npci_dir = raw_dir / "npci"
    npci_summaries = profile_npci_directory(npci_dir) if npci_dir.is_dir() else ()

    paysim_dir = raw_dir / "paysim"
    paysim_csv = sorted(paysim_dir.glob("*.csv"))[0] if paysim_dir.is_dir() and list(paysim_dir.glob("*.csv")) else None
    paysim_profile = profile_paysim_csv(paysim_csv) if paysim_csv is not None else None

    cod_dir = raw_dir / "cod_rto"
    cod_csv = sorted(cod_dir.glob("*.csv"))[0] if cod_dir.is_dir() and list(cod_dir.glob("*.csv")) else None
    cod_profile = profile_cod_rto_csv(cod_csv) if cod_csv is not None else None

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
        f"- **Total schema/sheet/row anomalies detected:** {total_anomalies}",
        "",
    ]

    for idx, summary in enumerate(subfolders, start=1):
        lines.append(f"### 1.{idx} `{summary.subfolder}/` ({len(summary.files)} files)")
        lines.append("")
        if not summary.files:
            lines.append("_No `.xlsx` files found._")
            lines.append("")
            continue

        lines.append("| File | Series | Month | Sheets | Header Row(s) | Cols | Data Rows | Exact Column Names |")
        lines.append("| :--- | :--- | :--- | :--- | :--- | ---: | ---: | :--- |")
        for fp in summary.files:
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
                    f"{len(sheet.columns)} | {sheet.data_row_count:,} | {cols_str} |"
                )
        lines.append("")

        lines.append("**Cross-Month Schema & Anomaly Check:**")
        if summary.anomalies:
            for anomaly in summary.anomalies:
                lines.append(
                    f"- **[{anomaly.kind.upper()}]** `{anomaly.filename}` (`{anomaly.series}`): {anomaly.detail}"
                )
        else:
            lines.append("- No column mismatches, missing sheets, or anomalous row counts detected within each series.")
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
            "### Leaky Balance Column Guardrail (`AGENTS.md` Section 5)",
            (
                f"- **Present & marked `DROP_BEFORE_TRAINING`:** "
                + ", ".join(f"`{col}` (`DROP_BEFORE_TRAINING`)" for col in paysim.leaky_columns_present)
                if paysim.leaky_columns_present
                else "- None of the 4 leaky balance columns detected."
            ),
        ]
    )
    if paysim.leaky_columns_missing:
        lines.append("- **Not present in schema:** " + ", ".join(f"`{c}`" for c in paysim.leaky_columns_missing))
    lines.extend(
        [
            "",
            "### Schema & Null Counts",
            "",
            "| Column | DuckDB Type | Null Count | Modeling Disposition |",
            "| :--- | :--- | ---: | :--- |",
        ]
    )
    for col in paysim.columns:
        disposition = "`DROP_BEFORE_TRAINING` (leaky simulator balance)" if col.name in LEAKY_PAYSIM_COLUMNS else "Candidate / Target / Entity"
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
            f"| `{row.tx_type}` | {row.row_count:,} | {row.share_pct:.2f}% | {row.fraud_count:,} | {row.fraud_rate_pct:.4f}% |"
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
        lines.append(f"- **Distinct `order_id`:** {cod.distinct_orders:,}")
    if cod.distinct_customers is not None:
        lines.append(f"- **Distinct `customer_id`:** {cod.distinct_customers:,}")
    if cod.overall_return_count is not None and cod.overall_return_rate_pct is not None:
        lines.append(f"- **Overall `is_returned=True`:** {cod.overall_return_count:,} ({cod.overall_return_rate_pct:.2f}%)")
    if cod.overall_rto_count is not None and cod.overall_rto_rate_pct is not None:
        lines.append(f"- **Overall `RTO` (`Returned to Origin`):** {cod.overall_rto_count:,} ({cod.overall_rto_rate_pct:.2f}%)")

    lines.extend(
        [
            "",
            "### Schema & Null Counts",
            "",
            "| Column | DuckDB Type | Null Count |",
            "| :--- | :--- | ---: |",
        ]
    )
    for col in cod.columns:
        lines.append(f"| `{col.name}` | `{col.dtype}` | {col.null_count:,} |")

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
            lines.append(f"| `{dr.column_name}` | `{dr.dtype}` | `{dr.min_value}` | `{dr.max_value}` |")

    if cod.payment_breakdowns:
        lines.extend(
            [
                "",
                "### Return & RTO Rate by Payment Method",
                "",
                "| Payment Method | Rows | Returned (`is_returned`) | Return Rate % | RTO Count | RTO Rate % |",
                "| :--- | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for pb in cod.payment_breakdowns:
            rto_c = f"{pb.rto_count:,}" if pb.rto_count is not None else "-"
            rto_r = f"{pb.rto_rate_pct:.2f}%" if pb.rto_rate_pct is not None else "-"
            lines.append(
                f"| `{_escape_md(pb.payment_method)}` | {pb.total_rows:,} | {pb.returned_count:,} | "
                f"{pb.returned_rate_pct:.2f}% | {rto_c} | {rto_r} |"
            )

    if cod.categorical_summaries:
        lines.extend(
            [
                "",
                "### Categorical, Payment, Status & Return Columns",
                "",
                "| Column | Distinct Count | Top Values (Count) |",
                "| :--- | ---: | :--- |",
            ]
        )
        for cat in cod.categorical_summaries:
            top_str = ", ".join(f"`{_escape_md(val)}` ({cnt:,})" for val, cnt in cat.top_values)
            lines.append(f"| `{cat.column_name}` | {cat.distinct_count:,} | {top_str} |")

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
    parser = argparse.ArgumentParser(description="Profile raw NPCI, PaySim, and COD/RTO datasets (read-only).")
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
