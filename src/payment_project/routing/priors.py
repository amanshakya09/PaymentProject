"""NPCI Beta prior calibration for Multi-PG Smart Routing."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import duckdb
from duckdb import ColumnExpression

_BANK_CODE_TO_CANONICAL_PREFIX: dict[str, str] = {
    "AIRTEL": "airtel payments bank",
    "AIR": "airtel payments bank",
    "AU": "au small finance bank",
    "AXB": "axis bank",
    "AXIS": "axis bank",
    "BOB": "bank of baroda",
    "BOI": "bank of india",
    "BOM": "bank of maharashtra",
    "CANARA": "canara bank",
    "CNB": "canara bank",
    "CBI": "central bank of india",
    "DBS": "dbs bank india",
    "EQUITAS": "equitas small finance bank",
    "FED": "federal bank",
    "FEDERAL": "federal bank",
    "HDF": "hdfc bank",
    "HDFC": "hdfc bank",
    "HSBC": "hsbc",
    "ICI": "icici bank",
    "ICICI": "icici bank",
    "IDB": "idbi bank",
    "IDBI": "idbi bank",
    "IDF": "idfc",
    "IDFC": "idfc",
    "INB": "indian bank",
    "INDIAN": "indian bank",
    "INDUS": "indusind bank",
    "INDUSIND": "indusind bank",
    "IOB": "indian overseas bank",
    "IPPB": "india post payments bank",
    "JIO": "jio payments bank",
    "KKB": "kotak mahindra bank",
    "KOTAK": "kotak mahindra bank",
    "NSDL": "nsdl payments bank",
    "PAYTM": "paytm payments bank",
    "PNB": "punjab national bank",
    "RBL": "rbl bank",
    "SBI": "state bank of india",
    "UCO": "uco bank",
    "UBI": "union bank of india",
    "UOB": "union bank of india",
    "UNITY": "unity small finance bank",
    "YES": "yes bank",
}


@dataclass(frozen=True)
class BetaPrior:
    """Calibrated Beta(alpha_0, beta_0) technical-reliability prior and baseline TD rate."""

    alpha_0: float
    beta_0: float
    baseline_td_rate: float
    baseline_approved_rate: float
    source: str


class NpciPriorStore:
    """In-memory lookup of NPCI recency-weighted bank/PSP Beta priors."""

    def __init__(
        self,
        bank_priors: dict[str, BetaPrior],
        ecosystem_default: BetaPrior,
        code_aliases: dict[str, str] | None = None,
    ) -> None:
        self._bank_priors = {k.lower(): v for k, v in bank_priors.items()}
        self._ecosystem_default = ecosystem_default
        self._code_aliases = {k.upper(): v.lower() for k, v in (code_aliases or {}).items()}

    @property
    def ecosystem_default(self) -> BetaPrior:
        """Return volume-weighted ecosystem fallback prior."""
        return self._ecosystem_default

    @property
    def bank_count(self) -> int:
        """Return number of calibrated bank/PSP priors."""
        return len(self._bank_priors)

    def get_prior(self, issuer_bank_code: str) -> BetaPrior:
        """Resolve an issuer bank code or canonical name to its NPCI Beta prior."""
        raw = " ".join(issuer_bank_code.split()).strip()
        if not raw:
            return self._ecosystem_default

        lower = raw.lower()
        if lower in self._bank_priors:
            return self._bank_priors[lower]

        upper = raw.upper()
        alias_target = self._code_aliases.get(upper)
        if alias_target and alias_target in self._bank_priors:
            return self._bank_priors[alias_target]

        prefix = _BANK_CODE_TO_CANONICAL_PREFIX.get(upper, lower)
        for name, prior in self._bank_priors.items():
            if name == prefix or name.startswith(prefix):
                return prior

        return self._ecosystem_default


def _make_beta_prior(
    td_rate: float,
    approved_rate: float,
    prior_strength: float,
    source: str,
) -> BetaPrior:
    """Convert historical TD rate into bounded Beta(alpha_0, beta_0) pseudo-counts."""
    clamped_td = min(max(td_rate, 0.0005), 0.25)
    clamped_app = min(max(approved_rate, 0.01), 0.9995)
    tech_sr = 1.0 - clamped_td
    return BetaPrior(
        alpha_0=round(prior_strength * tech_sr, 6),
        beta_0=round(prior_strength * clamped_td, 6),
        baseline_td_rate=round(clamped_td, 6),
        baseline_approved_rate=round(clamped_app, 6),
        source=source,
    )


def _load_monthly_weighted_rows(
    conn: duckdb.DuckDBPyConnection,
    parquet_path: Path,
    entity_col: str,
) -> list[tuple[date, str, float, float, float]]:
    """Read monthly entity volume, approved_rate, and td_rate rows from an NPCI Parquet file."""
    rel = conn.read_parquet(str(parquet_path))
    cols = set(rel.columns)
    required = {"report_month", entity_col, "total_volume_mn", "approved_rate", "td_rate"}
    if not required <= cols:
        raise ValueError(f"NPCI Parquet '{parquet_path}' missing required columns.")
    projected = rel.select(
        ColumnExpression("report_month"),
        ColumnExpression(entity_col),
        ColumnExpression("total_volume_mn"),
        ColumnExpression("approved_rate"),
        ColumnExpression("td_rate"),
    )
    return [(r[0], str(r[1]), float(r[2]), float(r[3]), float(r[4])) for r in projected.fetchall()]


def calibrate_priors_from_npci_parquet(
    npci_parquet_dir: Path,
    *,
    prior_strength: float = 100.0,
    monthly_decay: float = 0.75,
) -> NpciPriorStore:
    """Calibrate recency-weighted NPCI Beta priors from cleaned Parquet tables."""
    if prior_strength <= 0.0:
        raise ValueError("prior_strength must be positive.")
    if not (0.0 < monthly_decay <= 1.0):
        raise ValueError("monthly_decay must lie in (0.0, 1.0].")

    remitter_path = npci_parquet_dir / "npci_remitter_banks.parquet"
    psp_path = npci_parquet_dir / "npci_psp_performance.parquet"
    chargeback_path = npci_parquet_dir / "npci_chargebacks.parquet"

    if not remitter_path.is_file():
        return NpciPriorStore(
            bank_priors={},
            ecosystem_default=_make_beta_prior(0.003, 0.90, prior_strength, "cold_start_default"),
        )

    conn = duckdb.connect(":memory:")
    try:
        rem_rows = _load_monthly_weighted_rows(conn, remitter_path, "bank_canonical")
        psp_rows = (
            _load_monthly_weighted_rows(conn, psp_path, "psp_canonical")
            if psp_path.is_file()
            else []
        )
        cb_aliases: dict[str, str] = {}
        if chargeback_path.is_file():
            cb_rel = (
                conn.read_parquet(str(chargeback_path))
                .select(ColumnExpression("bank_code"), ColumnExpression("bank_canonical"))
                .distinct()
            )
            for code, bank_name in cb_rel.fetchall():
                cb_aliases[str(code).upper()] = str(bank_name).lower()
    finally:
        conn.close()

    all_months = sorted({r[0] for r in rem_rows} | {r[0] for r in psp_rows})
    if not all_months:
        return NpciPriorStore(
            bank_priors={},
            ecosystem_default=_make_beta_prior(0.003, 0.90, prior_strength, "cold_start_default"),
        )

    latest_month = all_months[-1]

    def _month_weight(m: date) -> float:
        months_ago = (latest_month.year - m.year) * 12 + (latest_month.month - m.month)
        return math.pow(monthly_decay, max(months_ago, 0))

    # Aggregate weighted TD & approval rates per canonical entity (remitter prioritized over PSP).
    accum: dict[str, list[float]] = {}  # [w_sum, w_td, w_app]
    eco_w = 0.0
    eco_td = 0.0
    eco_app = 0.0

    for report_month, entity, vol_mn, approved_rate, td_rate in rem_rows:
        w = _month_weight(report_month) * max(vol_mn, 0.01)
        key = entity.lower()
        bucket = accum.setdefault(key, [0.0, 0.0, 0.0])
        bucket[0] += w
        bucket[1] += w * td_rate
        bucket[2] += w * approved_rate
        eco_w += w
        eco_td += w * td_rate
        eco_app += w * approved_rate

    for report_month, entity, vol_mn, approved_rate, td_rate in psp_rows:
        key = entity.lower()
        # Only backfill PSP-only entities (e.g., NSDL) if absent from remitter top-50.
        if key in accum:
            continue
        w = _month_weight(report_month) * max(vol_mn, 0.01)
        bucket = accum.setdefault(key, [0.0, 0.0, 0.0])
        bucket[0] += w
        bucket[1] += w * td_rate
        bucket[2] += w * approved_rate

    bank_priors = {
        entity: _make_beta_prior(
            td_rate=vals[1] / vals[0],
            approved_rate=vals[2] / vals[0],
            prior_strength=prior_strength,
            source=f"npci_parquet:{entity}",
        )
        for entity, vals in accum.items()
        if vals[0] > 0.0
    }
    eco_default = _make_beta_prior(
        td_rate=(eco_td / eco_w) if eco_w > 0.0 else 0.003,
        approved_rate=(eco_app / eco_w) if eco_w > 0.0 else 0.90,
        prior_strength=prior_strength,
        source="npci_ecosystem_weighted_default",
    )
    return NpciPriorStore(
        bank_priors=bank_priors,
        ecosystem_default=eco_default,
        code_aliases=cb_aliases,
    )
