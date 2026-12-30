# PaymentProject — Living Roadmap

## Current Status
- **Active Phase:** Phase 5 (Benchmarking, Radar UI & Prod Release)
- **Active Branch:** `feature/benchmarks-and-polish` (ready to commit and promote `dev -> test` for `v1.0.0` release gate)
- **Next Milestone:** Confirm `CI - Dev` and `CI - Test` green on `v1.0.0`, then trigger `Promote Test to Prod` (`release_version=1.0.0`, `confirm=PROMOTE`).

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

## Phase 4 — Production Runtime & Sandbox Webhooks `[DONE]`
- [x] Docker Compose stack (`Dockerfile`, `docker-compose.yml`, `infra/postgres/init.sql`, `infra/clickhouse/init.sql`, `env.example`) for PostgreSQL 16 + Redis 7 + ClickHouse + FastAPI `api` + `outbox-worker`.
- [x] Application 3-lane orchestration (`EvaluatePaymentUseCase`) & canonical monotonic payment FSM + 4 failure rescue paths (`domain/payments/state_machine.py`).
- [x] Synchronous FastAPI `POST /v1/evaluate` (`api/routes/evaluate.py`, non-custodial `extra="forbid"` PAN/CVV guard) + `/healthz` + `/readyz` + Composition Root (`dependencies.py`).
- [x] Raw-byte HMAC-verified, idempotent `POST /v1/webhooks/{provider}` (`api/routes/webhooks.py`) & `GET /v1/radar/banks` (`api/routes/radar.py`) tested end-to-end via FastAPI `TestClient`.
- [x] Ingest Razorpay & Cashfree payment + Bank Downtime Webhooks (`RazorpayWebhookAdapter`, `CashfreeWebhookAdapter`, `IngestWebhookUseCase`, stale-event guards, Signal A + B circuit breaker, realistic mock-payload tests & `WebhookParserPort` contracts).
- [x] Enforce Hexagonal boundary checks via `import-linter` in CI (`ci-test.yml`) and add shared `tests/contract/` suites for domain ports (`PgStateStore`, `AtoScorerPort`, `CodScorerPort`, `DowntimeFlagPort`, `WebhookDedupPort`, `WebhookParserPort`, `PaymentPersistencePort`, `OutboxRelayPort`, `TelemetryReadPort`, `TelemetrySinkPort`).
- [x] Implement `RedisFeatureStore` (`<15ms` timeout graceful fallback & mandatory downtime TTLs), `PostgresPaymentRepository` (`FOR UPDATE SKIP LOCKED` outbox), `ClickHouseTelemetryRepo`, and `OutboxRelayService`, verified against behavioral protocol fakes.
- [x] Run live `docker compose up` end-to-end container smoke (`tests/integration/test_live_stack_smoke.py` across Postgres 16, Redis 7, ClickHouse 24.8, FastAPI, and `outbox-worker`) + harden production audit gaps (explicit `ALLOWED_TRANSITIONS` FSM matrix, outbox `retry_count`/`last_error`/`dead_lettered_at` poison-pill isolation, non-blocking `/v1/evaluate` audit persistence & `run_in_threadpool` webhooks, SHA-256 non-custodial fix, and [docs/cod_eval_report.md](docs/cod_eval_report.md)).

## Phase 5 — Benchmarking, Radar UI & Prod Release `[IN PROGRESS — Ready for v1.0.0 Gate]`
- [x] Load testing (`benchmarks/load_benchmark.py`) validating `<35ms` server p99 (`7.71-9.71ms` at `c=25/50`) and 0%-error Redis chaos degradation in [docs/benchmark_report.md](docs/benchmark_report.md).
- [x] ClickHouse-backed Live Bank Outage Radar UI (`GET /radar`, safe `textContent` DOM + `scripts/demo_outage_sim.py`) & Shadow Model v2 ONNX evaluation harness (`ml/shadow_eval.py`) with deterministic `PROMOTE`/`REJECT` gates.
- [x] Portfolio-grade [README.md](README.md), fresh-clone demo bootstrap (`scripts/bootstrap_demo_models.py`), `1.0.0` version alignment, and architecture/benchmark docs polish.
- [ ] Manual `Promote Test to Prod` workflow release `v1.0.0`.
