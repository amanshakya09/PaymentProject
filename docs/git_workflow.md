# Git & 4-Stage CI/CD Release Workflow (`Local PC -> Dev -> Test -> Prod`)

`PaymentProject` uses a 4-stage promotion pipeline powered by `uv`, `pre-commit`, and GitHub Actions.

## Pipeline Overview

| Stage | Git Branch / Trigger | Automated Checks | Workflow File |
| :--- | :--- | :--- | :--- |
| **1. Local PC** | `feature/*` (pre-commit hook + local CLI) | YAML/TOML/whitespace/500 KB/private-key checks, `ruff check --fix`, `ruff format`, `mypy`, `bandit`, `pytest` | `.pre-commit-config.yaml` |
| **2. Dev** | `dev` (`push` & `pull_request`) | `ruff check .`, `ruff format --check .`, `pytest -q` | `.github/workflows/ci-dev.yml` |
| **3. Test** | `test` (`push` & `pull_request`) | `ruff` lint & format, `mypy src tests`, `bandit -r src/ -ll`, `git ls-files` data/env guard, `pytest --cov-fail-under=80`, `uv build` | `.github/workflows/ci-test.yml` |
| **4. Prod** | `main` (`workflow_dispatch` manual gate) | Verifies `CI - Test (Rigorous Suite)` passed on exact `origin/test` SHA, merges `test` -> `main`, creates tag `vX.Y.Z`, publishes GitHub Release | `.github/workflows/promote-prod.yml` |

## Branch Rules
- **Protected branches:** Never commit directly to `main` or `test`.
- **Active integration branch:** `dev` receives reviewed pull requests from `feature/*` branches.
- **Data & secret hygiene:** Never track `.csv`, `.xlsx`, `.parquet`, `.onnx`, or `.env` files in Git, and never modify `data/raw/`.

---

## One-Time Local Developer Setup

Sync dependencies with `uv` and install the local `pre-commit` Git hook:

```bash
uv sync --frozen --dev
uv run pre-commit install
```

---

## Stage 1: Daily Local Development (`feature/*`)

Always branch from an up-to-date `dev`:

```bash
git checkout dev
git pull origin dev
git checkout -b feature/<short-description>
```

Before committing, run the full local quality & test checks:

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy src tests
uv run bandit -r src/ -ll
uv run pytest --cov=payment_project --cov-report=term-missing --cov-fail-under=80
uv build
```

Stage and commit your changes (the `pre-commit` hook runs automatically on `git commit`):

```bash
git add <files>
git commit -m "feat(<scope>): concise description"
git push -u origin feature/<short-description>
```

---

## Stage 2: Promote `feature/*` -> `dev` (Dev CI)

1. Open a Pull Request from `feature/<short-description>` into `dev` (or via GitHub CLI):
   ```bash
   gh pr create --base dev --head feature/<short-description> --fill
   ```
2. Wait for **CI - Dev (Fast Checks)** (`ci-dev.yml`) to pass.
3. Merge the PR into `dev` and verify `CI - Dev (Fast Checks)` passes on `dev`.

---

## Stage 3: Promote `dev` -> `test` (Rigorous Test Gate)

1. Open a Pull Request from `dev` into `test`:
   ```bash
   gh pr create --base test --head dev --title "chore(release): promote dev to test" --body "Promote verified dev changes to test."
   ```
2. Wait for all 4 jobs in **CI - Test (Rigorous Suite)** (`ci-test.yml`) to pass:
   - `lint-and-format`
   - `type-check`
   - `security-and-hygiene`
   - `test-and-build`
3. Merge the PR into `test` and confirm **CI - Test (Rigorous Suite)** completes with `success` on the resulting `origin/test` commit SHA.

---

## Stage 4: Promote `test` -> `main` (Production Release)

Production releases are triggered **manually only** via **Promote Test to Prod** (`promote-prod.yml`). The workflow verifies that `CI - Test (Rigorous Suite)` succeeded on the exact `origin/test` commit SHA before merging to `main`, tagging `v<release_version>`, and creating a GitHub Release.

Ensure `[project].version` in `pyproject.toml` and `__version__` in `src/payment_project/version.py` match the release version before promoting to `test`.

Trigger via GitHub CLI:

```bash
gh workflow run promote-prod.yml \
  --ref main \
  -f release_version=0.1.0 \
  -f confirm=PROMOTE
```

Or in GitHub UI: **Actions -> Promote Test to Prod -> Run workflow**, enter `release_version` (e.g., `0.1.0`) and `confirm` (`PROMOTE`), and approve the `production` environment deployment if required.
