"""Starter sanity tests for packaging, version consistency, and source tree hygiene."""

import importlib
import re
import tomllib
from pathlib import Path

import payment_project
from payment_project import version

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SRC_ROOT = PROJECT_ROOT / "src"
FORBIDDEN_SUFFIXES = {".csv", ".xlsx", ".parquet", ".onnx"}
SEMVER_PATTERN = re.compile(r"^\d+\.\d+\.\d+$")


def test_package_and_submodules_importable() -> None:
    """Verify the top-level package and all core architecture subpackages import cleanly."""
    submodules = ("api", "data", "features", "models", "routing", "webhooks")
    for name in submodules:
        module = importlib.import_module(f"payment_project.{name}")
        assert module.__name__ == f"payment_project.{name}"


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
    assert SRC_ROOT.is_dir()
    offending_files: list[Path] = []
    for path in SRC_ROOT.rglob("*"):
        if not path.is_file():
            continue
        is_env_file = path.name == ".env" or path.name.startswith(".env.")
        if path.suffix.lower() in FORBIDDEN_SUFFIXES or is_env_file:
            offending_files.append(path)

    assert offending_files == [], f"Forbidden files found under src/: {offending_files}"
