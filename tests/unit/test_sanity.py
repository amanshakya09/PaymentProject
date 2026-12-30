"""Sanity checks for Hexagonal packaging, version consistency, module docstrings, and hygiene."""

from __future__ import annotations

import ast
import importlib
import re
import tomllib
from pathlib import Path

import payment_project
from payment_project import version

PROJECT_ROOT = Path(__file__).resolve().parents[2]
PKG_ROOT = PROJECT_ROOT / "src" / "payment_project"
FORBIDDEN_SUFFIXES = {".csv", ".xlsx", ".parquet", ".onnx"}
SEMVER_PATTERN = re.compile(r"^\d+\.\d+\.\d+$")


def test_package_and_hexagonal_submodules_importable() -> None:
    """Verify top-level package and all locked Hexagonal packages import cleanly."""
    submodules = ("api", "application", "adapters", "data", "domain", "ml")
    for name in submodules:
        module = importlib.import_module(f"payment_project.{name}")
        assert module.__name__ == f"payment_project.{name}"

    for legacy in ("routing", "models", "features", "webhooks"):
        assert not (PKG_ROOT / legacy).exists(), f"Legacy non-Hexagonal dir remains: {legacy}"


def test_every_src_module_has_concise_lld_docstring() -> None:
    """Enforce AGENTS.md Section 11 rule requiring 1-2 line LLD module docstrings under src/."""
    missing: list[str] = []
    too_long: list[str] = []
    for path in sorted(PKG_ROOT.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        doc = ast.get_docstring(tree, clean=False)
        rel = path.relative_to(PKG_ROOT).as_posix()
        if not doc or not doc.strip():
            missing.append(rel)
            continue
        lines = [line for line in doc.strip().splitlines() if line.strip()]
        if len(lines) > 2:
            too_long.append(f"{rel} ({len(lines)} lines)")

    assert missing == [], f"Modules missing docstring: {missing}"
    assert too_long == [], f"Module docstrings exceed 2 lines: {too_long}"


def test_version_format_and_consistency() -> None:
    """Verify semantic version string format and alignment with pyproject.toml."""
    assert payment_project.__version__ == version.__version__
    assert SEMVER_PATTERN.fullmatch(payment_project.__version__) is not None

    pyproject_data = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project_section = pyproject_data.get("project")
    assert isinstance(project_section, dict)
    project_version = project_section.get("version")
    assert isinstance(project_version, str)
    assert payment_project.__version__ == project_version


def test_no_forbidden_raw_data_or_env_files_under_src() -> None:
    """Ensure no dataset artifacts or .env secrets exist inside the src/ tree."""
    assert PKG_ROOT.is_dir()
    offending_files: list[Path] = []
    for path in PKG_ROOT.rglob("*"):
        if not path.is_file():
            continue
        is_env_file = path.name == ".env" or path.name.startswith(".env.")
        if path.suffix.lower() in FORBIDDEN_SUFFIXES or is_env_file:
            offending_files.append(path)

    assert offending_files == [], f"Forbidden files found under src/: {offending_files}"
