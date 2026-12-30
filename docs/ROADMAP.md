# PaymentProject — Living Roadmap

## Current Status
- **Active Phase:** Phase 4 — Part A Complete, Part B Next (Production Runtime & Infra)
- **Active Branch:** `feature/webhook-state-machine` (Phase 4A verified locally; ready to commit/promote)
- **Next Milestone:** Commit/promote `feature/webhook-state-machine -> dev -> test`, then build Phase 4B (Docker Compose PostgreSQL/Redis/ClickHouse + adapters + FastAPI `/v1/evaluate` & `/v1/webhooks/{provider}`).

---

## Phase 0 — Repository, Data & 4-Stage CI/CD Setup `[DONE]`
- [x] Initialize `uv` + `src/` layout packaging (`hatchling`), `ruff`, `mypy` (strict), `bandit`, `pytest-cov`, and `pre-commit` hooks.
- [x] Organize all 38 raw datasets under read-only `data/raw/` (`npci/`: 36 `.xlsx`, `paysim/`: 1 `.csv`, `cod_rto/`: 1 `.csv`) with `.gitignore` protection.
- [x] Configure 4-stage Git & GitHub Actions pipeline (`ci-dev.yml`, `ci-test.yml`, `promote-prod.yml`), `production` environment approval gate, and `main` protection ruleset.
- [x] Create permanent context docs (`docs/PROJECT_CONTEXT.md`, `docs/DATA_HYGIENE_DECISIONS.md`, `docs/ROADMAP.md`) and upgrade `AGENTS.md`.

## Phase 1 — Deep Data Profiling & Low-Level Design `[DONE]`
- [x] **1A — Deep Audit & Quality Gates:**
  - [x] Harden `src/payment_project/data/profiler.py` with NPCI normalized content-hash duplicates, banner-vs-filename checks, cell hygiene/entity variants, PaySim 5-way classification + `isFlaggedFraud` + `amount == 0.0`, and COD/RTO order grain + `order_status` × `is_returned` cross-tab + right-censoring + full categoricals (`<= 20`) + type/leakage warnings.
  - [x] Regenerate `docs/data_profile.md`, expand CI-safe tests in `tests/test_profiler.py`, pass all local gates (`ruff`, `mypy`, `bandit`, `pytest` 87.36%, `uv build`), and push `dev` & `test`.
  - [x] Confirm `CI - Dev (Fast Checks)` and `CI - Test (Rigorous Suite)` are green on GitHub Actions (verified via GitHub Actions REST API).
- [x] **1B — Low-Level Design (`docs/architecture/LLD.md`):**
  - [x] Define canonical Parquet schemas (NPCI, PaySim, COD/RTO).
  - [x] Define PostgreSQL DDL (canonical payment state machine, webhook idempotency locks, audit trails, delayed label stitching).
  - [x] Define Redis key schema & TTL design (1m/5m/1h bank SR, CUSUM state, UPI sliding-window velocity counters).
  - [x] Define webhook idempotency state machine and Pydantic v2 API contracts (`/v1/evaluate`, `/v1/webhooks/{provider}`).

## Phase 2 — Canonical ETL & Leakage-Free Feature Pipelines `[DONE]`
- [x] Build DuckDB ETL (`data/raw/` → clean Parquet in `data/processed/npci/`) with NPCI duplicate quarantine manifest, alias mapping, filename-based `report_month`, `[0.0, 1.0]` rate normalization, and entity canonicalization.
- [x] Build PaySim all-transaction velocity/fan-in/fan-out feature pipeline (dropping 4 balance cols + `isFlaggedFraud`, zero-amount guards, filtering ATO train/eval to `TRANSFER` + `CASH_OUT`).
- [x] Build COD/RTO `order_id`-grain ETL + nullable `BOOLEAN` `is_late_delivery` + late-September right-censoring cutoff + strictly lagged point-in-time buyer/pincode/category aggregates with checkout-time feature allowlist.

## Phase 3 — Core Intelligence Engines (ML & Routing) `[DONE]`
- [x] **Pillar 1:** NPCI Beta priors + TD-only CUSUM circuit breaker + Contextual Thompson Sampling simulator/evaluator.
- [x] **Pillar 2:** PaySim LightGBM → ONNX ATO model evaluated strictly on PR-AUC and Recall @ `0.1%` FPR + Redis 3-layer policy wrapper (`ALLOW` / `STEP_UP_RBA` / `BLOCK`).
- [x] **Pillar 3:** COD/RTO LightGBM → ONNX gatekeeper trained on COD orders outputting `ALLOW_COD` vs `FORCE_PREPAID_ONLY`, evaluated with chronological splits and PR-AUC / calibration metrics.

## Phase 4 — Production Runtime & Sandbox Webhooks `[IN PROGRESS]`
- [ ] Docker Compose stack (PostgreSQL + Redis + ClickHouse + FastAPI service + `outbox-worker`).
- [x] Application 3-lane orchestration (`EvaluatePaymentUseCase`) & canonical monotonic payment FSM + 4 failure rescue paths (`domain/payments/state_machine.py`).
- [ ] Synchronous FastAPI `POST /v1/evaluate` (`<100ms` hard budget, `<35ms` p99 target) integrating all 3 pillars with zero OLAP/LLM calls on the hot path.
- [ ] FastAPI HTTP route `POST /v1/webhooks/{provider}` wired to live PostgreSQL & Redis adapters (with Razorpay/Cashfree test sandbox validation).
- [x] Ingest Razorpay & Cashfree payment + Bank Downtime Webhooks (`RazorpayWebhookAdapter`, `CashfreeWebhookAdapter`, `IngestWebhookUseCase`, stale-event guards, Signal A + B circuit breaker, realistic mock-payload tests & `WebhookParserPort` contracts).
- [x] Enforce Hexagonal boundary checks via `import-linter` in CI (`ci-test.yml`) and add shared `tests/contract/` suites for domain ports (`PgStateStore`, `AtoScorerPort`, `CodScorerPort`, `DowntimeFlagPort`, `WebhookDedupPort`, `WebhookParserPort`).
- [ ] Implement live Redis (`pg:downtime:*` mandatory TTLs) & PostgreSQL/ClickHouse adapters and extend `tests/contract/` + `tests/integration/` suites to Docker containers.

## Phase 5 — Benchmarking, Radar UI & Prod Release `[PENDING]`
- [ ] Load testing (Locust/k6) validating `<35ms` p99 `/v1/evaluate` latency under concurrency.
- [ ] ClickHouse-backed Live Bank Outage Radar UI (BD vs TD slicing) & Shadow Model v2 evaluation harness.
- [ ] Portfolio-grade `README.md`, architecture diagrams, and benchmark report polish.
- [ ] Manual `Promote Test to Prod` workflow release `v1.0.0`.
