# PaymentProject — Living Roadmap

## Current Status
- **Active Phase:** Phase 1 (Data Audit Sign-Off & Low-Level Design)
- **Active Branch:** `dev` (latest merged commits: `dev` @ `72c84af`, `test` @ `07b9852`, `main` @ `673aca2`)
- **Next Milestone:** Verify `CI - Dev` and `CI - Test` green on GitHub Actions (Phase 1A wrap-up), then author `docs/architecture/LLD.md` (Phase 1B).

---

## Phase 0 — Repository, Data & 4-Stage CI/CD Setup `[DONE]`
- [x] Initialize `uv` + `src/` layout packaging (`hatchling`), `ruff`, `mypy` (strict), `bandit`, `pytest-cov`, and `pre-commit` hooks.
- [x] Organize all 38 raw datasets under read-only `data/raw/` (`npci/`: 36 `.xlsx`, `paysim/`: 1 `.csv`, `cod_rto/`: 1 `.csv`) with `.gitignore` protection.
- [x] Configure 4-stage Git & GitHub Actions pipeline (`ci-dev.yml`, `ci-test.yml`, `promote-prod.yml`), `production` environment approval gate, and `main` protection ruleset.
- [x] Create permanent context docs (`docs/PROJECT_CONTEXT.md`, `docs/DATA_HYGIENE_DECISIONS.md`, `docs/ROADMAP.md`) and upgrade `AGENTS.md`. *(Pending commit via feature branch.)*

## Phase 1 — Deep Data Profiling & Low-Level Design `[IN PROGRESS]`
- [ ] **1A — Deep Audit & CI Green Verification:**
  - [x] Harden `src/payment_project/data/profiler.py` with NPCI normalized content-hash duplicates, banner-vs-filename checks, cell hygiene/entity variants, PaySim 5-way classification + `isFlaggedFraud` + `amount == 0.0`, and COD/RTO order grain + `order_status` × `is_returned` cross-tab + right-censoring + full categoricals (`<= 20`) + type/leakage warnings.
  - [x] Regenerate `docs/data_profile.md`, expand CI-safe tests in `tests/test_profiler.py`, pass all local gates (`ruff`, `mypy`, `bandit`, `pytest` 87.36%, `uv build`), and push `dev` (`72c84af`) & `test` (`07b9852`).
  - [ ] Confirm `CI - Dev (Fast Checks)` and `CI - Test (Rigorous Suite)` are green on GitHub Actions.
- [ ] **1B — Low-Level Design (`docs/architecture/LLD.md`):**
  - [ ] Define canonical Parquet schemas (NPCI, PaySim, COD/RTO).
  - [ ] Define PostgreSQL DDL (canonical payment state machine, webhook idempotency locks, audit trails, delayed label stitching).
  - [ ] Define Redis key schema & TTL design (1m/5m/1h bank SR, CUSUM state, UPI sliding-window velocity counters).
  - [ ] Define webhook idempotency state machine and Pydantic v2 API contracts (`/v1/evaluate`, `/v1/webhooks/{provider}`).

## Phase 2 — Canonical ETL & Leakage-Free Feature Pipelines `[PENDING]`
- [ ] Build DuckDB ETL (`data/raw/` → clean Parquet in `data/processed/`) with NPCI duplicate quarantine manifest, alias mapping, filename-based `report_month`, `[0.0, 1.0]` rate normalization, and entity canonicalization.
- [ ] Build PaySim all-transaction velocity/fan-in/fan-out feature pipeline (dropping 4 balance cols + `isFlaggedFraud`, zero-amount guards, filtering ATO train/eval to `TRANSFER` + `CASH_OUT`).
- [ ] Build COD/RTO `order_id`-grain ETL + nullable `BOOLEAN` `is_late_delivery` + late-September right-censoring cutoff + strictly lagged point-in-time buyer/pincode/category aggregates with checkout-time feature allowlist.

## Phase 3 — Core Intelligence Engines (ML & Routing) `[PENDING]`
- [ ] **Pillar 1:** NPCI Beta priors + TD-only CUSUM circuit breaker + Contextual Thompson Sampling simulator/evaluator.
- [ ] **Pillar 2:** PaySim LightGBM → ONNX ATO model evaluated strictly on PR-AUC and Recall @ `0.1%` FPR + Redis 3-layer policy wrapper (`ALLOW` / `STEP_UP_RBA` / `BLOCK`).
- [ ] **Pillar 3:** COD/RTO LightGBM → ONNX gatekeeper trained on COD orders outputting `ALLOW_COD` vs `FORCE_PREPAID_ONLY`, evaluated with chronological splits and PR-AUC / calibration metrics.

## Phase 4 — Production Runtime & Sandbox Webhooks `[PENDING]`
- [ ] Docker Compose stack (PostgreSQL + Redis + ClickHouse + FastAPI service).
- [ ] Synchronous `POST /v1/evaluate` (`<100ms` hard budget, `<35ms` p99 target) integrating all 3 pillars with zero OLAP/LLM calls on the hot path.
- [ ] HMAC-verified, idempotent `POST /v1/webhooks/{provider}` with Razorpay/Cashfree test sandbox validation.

## Phase 5 — Benchmarking, Radar UI & Prod Release `[PENDING]`
- [ ] Load testing (Locust/k6) validating `<35ms` p99 `/v1/evaluate` latency under concurrency.
- [ ] ClickHouse-backed Live Bank Outage Radar UI (BD vs TD slicing) & Shadow Model v2 evaluation harness.
- [ ] Portfolio-grade `README.md`, architecture diagrams, and benchmark report polish.
- [ ] Manual `Promote Test to Prod` workflow release `v1.0.0`.
