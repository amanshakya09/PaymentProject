# AGENTS.md — PaymentProject Standing Engineering Instructions

These standing instructions apply to all sessions working in `PaymentProject`.

## 1. Package Manager
- Always use `uv` for dependency management and command execution (`uv add`, `uv run pytest`, `uv run python ...`).
- Never use bare `pip install` or modify `.venv/` directly.

## 2. Non-Custodial Boundary
- `PaymentProject` is a non-custodial Indian digital payments reliability, UPI Account Takeover (ATO) fraud, and D2C COD/RTO risk engine.
- Never store, log, or process raw card PANs, CVVs, UPI PINs, OTPs, or plain-text PII.
- Accept only salted SHA-256 hashes, 6-digit BINs, issuer bank codes, and coarse geo/pincode signals.

## 3. India Mandatory 2FA Context
- Domestic UPI and card rails require dynamic 2FA (RBI Directions, effective Apr 2026).
- Do not write US-style CVV-only or 1FA fallback rules for domestic payment rails.

## 4. Three Core Pillars
- **Pillar 1 — Multi-Payment-Gateway Routing:** Razorpay, Cashfree, and PayU webhooks + NPCI bank/PSP priors + CUSUM circuit breaker + Contextual Thompson Sampling.
- **Pillar 2 — UPI ATO & Velocity Guard:** PaySim-derived velocity/behavioral features + LightGBM/ONNX inference.
- **Pillar 3 — D2C COD/RTO Risk Gatekeeper:** India Orders & Returns + rolling historical refusal features + LightGBM/ONNX outputting `ALLOW_COD` vs `FORCE_PREPAID_ONLY`.

## 5. Strict Data Hygiene
- Treat `data/raw/` as strictly read-only. Never mutate or overwrite raw source datasets in place.
- For PaySim, **ALWAYS** drop `oldbalanceOrg`, `newbalanceOrig`, `oldbalanceDest`, and `newbalanceDest` from model features to prevent simulator label leakage.
- Quarantine upstream NPCI duplicate files (`chargebacks/2026-Oct` and `psp_performance/2026-Oct-Payer`) via content-hash checks in ETL; parse `report_month` strictly from filenames; normalize all NPCI rates to `[0.0, 1.0]` floats.
- For PaySim, drop `isFlaggedFraud` alongside the 4 balance columns; build velocity/graph features on all transactions, then train/evaluate the ATO model on `TRANSFER` + `CASH_OUT`.
- For COD/RTO, always aggregate to `order_id` grain before splitting/modeling, filter Pillar 3 training to COD orders with `y_rto = (order_status == 'RTO')`, enforce a strict checkout-time feature allowlist (zero post-order leakage), and apply a late-September right-censoring maturity cutoff.

## 6. ML & Latency Discipline
- Evaluate imbalanced fraud models using **PR-AUC** and **Recall at strict `0.1%` FPR** (never raw accuracy).
- Keep synchronous `/v1/evaluate` logic under a **100ms hard budget** (**<35ms p99 target**). Never call LLMs or run OLAP queries on the hot path.

## 7. Coding Standards & Workflow
- Target **Python 3.12+** with strict type hints and **Pydantic v2** schemas.
- Organize application code into modular Hexagonal packages under `src/payment_project/` (`api/`, `application/`, `domain/`, `adapters/`, `data/`, `ml/`) and place unit/contract/integration tests under `tests/`.
- State a brief plan before multi-file edits and verify all changes by running commands/tests in the terminal.

## 8. Git & 4-Stage Release Rules
- Never commit directly to `main` or `test`. Treat `main` (Prod) and `test` (Test) as protected release branches.
- Perform all day-to-day development on `feature/*` branches created from `dev`, and integrate changes via `feature/*` -> `dev` -> `test` -> `main`.
- Before committing, run `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy src tests`, and `uv run pytest` locally (and ensure pre-commit hooks pass).
- Never stage or commit raw datasets, secrets, or forbidden artifacts (`.csv`, `.xlsx`, `.parquet`, `.env`, or files under `data/raw/`).

## 9. Collaboration & Session Continuity Protocol
- **Role:** Act as a Principal Architect & Staff Engineer mentor. Before major phases or architectural choices, explain the *why*, key trade-offs, and interview angles concisely before writing code.
- **Session Start Rule:** Whenever starting a new thread or asked "what's next?", read `docs/ROADMAP.md`, check `git status` and the current branch, propose a brief plan for the next unchecked milestone, and wait for a quick go-ahead before editing files.
- **Session End Rule:** After completing any milestone and passing all local quality gates (`ruff`, `mypy`, `bandit`, `pytest >=80%`, `uv build`), update `docs/ROADMAP.md` checkboxes and `Current Status` before committing.
- **Reference Docs:** Always consult `docs/PROJECT_CONTEXT.md` and `docs/DATA_HYGIENE_DECISIONS.md` before writing ETL, schema, model, or API code.

## 10. Teaching & Interview Learning Rules
Before writing code for any new component, module, or phase, always provide a short **Learning Card**:
1. **Plain English & Q1/Q2/Q3 Link:** Explain the concept with an everyday analogy and tie it directly to **Q1 (COD Check)**, **Q2 (Fraud Check)**, or **Q3 (Gateway Check)**.
2. **Clean Visual:** Use a clean left-to-right Mermaid diagram (`flowchart LR`) with short node labels and zero overlapping arrows.
3. **HLD & LLD Principle:** Name the exact HLD/LLD principle (SOLID / design pattern) used and why it is crucial in payment backends.
4. **Trade-Offs & 2026 Industry:** List crisp Pros vs. Cons and current 2026 fintech industry standards.

## 11. LLD Code Documentation Convention
- Keep Python files clean (no noisy line-by-line tutorial comments).
- Every module inside `src/payment_project/` MUST start with a concise 1–2 line module docstring stating its single responsibility and the LLD pattern/principle it implements (e.g., `"""Adapter Pattern + SRP: Verifies Razorpay HMAC signatures and maps payloads to canonical domain events."""`).
- Enforce Hexagonal inward dependency rules (`domain/` has zero imports from `api/`, `adapters/`, `fastapi`, `redis`, `psycopg`, or `clickhouse_connect`).
- Include `tests/` in static type-checking (`mypy`) so `typing.Protocol` ports and fakes never drift.
