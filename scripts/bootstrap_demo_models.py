"""Bootstrap synthetic ONNX models and NPCI Parquet priors on a fresh clone (optional)."""

from __future__ import annotations

import argparse
import tempfile
from datetime import date
from pathlib import Path

import duckdb
from tests.unit.test_ato_guard import _write_synthetic_paysim_parquet
from tests.unit.test_cod_gatekeeper import _write_synthetic_cod_orders_parquet

from payment_project.ml.train_ato import train_ato_model
from payment_project.ml.train_cod import train_cod_model


def _write_synthetic_npci_parquet(npci_dir: Path) -> None:
    """Create minimal cleaned NPCI remitter_banks Parquet for demo cold-start calibration."""
    npci_dir.mkdir(parents=True, exist_ok=True)
    remitter_pq = npci_dir / "npci_remitter_banks.parquet"
    rows = [
        (date(2026, 10, 1), "state bank of india", 3500.0, 0.91, 0.008),
        (date(2026, 10, 1), "hdfc bank", 2400.0, 0.94, 0.004),
        (date(2026, 10, 1), "icici bank", 1800.0, 0.93, 0.005),
        (date(2026, 10, 1), "axis bank", 1500.0, 0.92, 0.006),
        (date(2026, 10, 1), "kotak mahindra bank", 1100.0, 0.92, 0.006),
        (date(2026, 10, 1), "nsdl payments bank", 450.0, 0.85, 0.012),
    ]
    conn = duckdb.connect(":memory:")
    try:
        conn.execute(
            """
            CREATE TEMP TABLE npci_remitter (
                report_month DATE,
                bank_canonical VARCHAR,
                total_volume_mn DOUBLE,
                approved_rate DOUBLE,
                td_rate DOUBLE
            )
            """
        )
        conn.executemany("INSERT INTO npci_remitter VALUES (?, ?, ?, ?, ?)", rows)
        conn.table("npci_remitter").to_parquet(str(remitter_pq))
    finally:
        conn.close()


def bootstrap_demo_artifacts(output_root: Path, *, force: bool = False) -> None:
    """Populate synthetic NPCI priors and ONNX models cleanly inside output_root."""
    npci_dir = output_root / "npci"
    ato_onnx = output_root / "models" / "ato_lgbm_v1.onnx"
    cod_onnx = output_root / "models" / "cod_rto_lgbm_v1.onnx"

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        if force or not (npci_dir / "npci_remitter_banks.parquet").is_file():
            _write_synthetic_npci_parquet(npci_dir)
            print(f"Created synthetic NPCI priors -> {npci_dir / 'npci_remitter_banks.parquet'}")

        if force or not ato_onnx.is_file():
            paysim_pq = tmp_dir / "paysim_demo.parquet"
            _write_synthetic_paysim_parquet(paysim_pq)
            train_ato_model(paysim_pq, ato_onnx, n_estimators=25, num_leaves=7)
            print(f"Created synthetic ATO ONNX model -> {ato_onnx}")

        if force or not cod_onnx.is_file():
            cod_pq = tmp_dir / "cod_demo.parquet"
            _write_synthetic_cod_orders_parquet(cod_pq)
            train_cod_model(cod_pq, cod_onnx, n_estimators=25, num_leaves=7)
            print(f"Created synthetic COD ONNX model -> {cod_onnx}")


def main() -> None:
    """Generate gitignored demo ONNX + NPCI Parquet files without raw datasets."""
    parser = argparse.ArgumentParser(
        description="Bootstrap demo ONNX + NPCI files in data/processed/."
    )
    parser.add_argument("--output-dir", type=Path, default=Path("data/processed"))
    parser.add_argument(
        "--force", action="store_true", help="Overwrite existing model/prior files."
    )
    args = parser.parse_args()
    bootstrap_demo_artifacts(args.output_dir, force=args.force)


if __name__ == "__main__":
    main()
