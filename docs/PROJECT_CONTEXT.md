# PaymentProject — Project Context & Architecture Vision

> Canonical reference for all engineering, ML, and architecture decisions across sessions.

## 1. Mission & Career Goal
- `PaymentProject` (working title; final brand name TBD) is a production-grade, non-custodial Indian digital payments reliability, UPI Account Takeover (ATO) fraud, and D2C COD/RTO risk engine.
- Built as a flagship portfolio project targeting **Tier-1 fintech** and **global tech AI/ML Engineer & Software Engineer** roles.
- **Core engineering bar:** Engineering rigor, Indian payments domain realism, honest ML evaluation (zero leakage, realistic metrics), and clean modular software architecture matter more than flashy demos.

## 2. Non-Custodial & Regulatory Boundary (India)
- **Strictly non-custodial:** Never store, log, or process raw card PANs, CVVs, UPI PINs, OTPs, or plain-text PII.
- **Accepted identifiers only:** Salted SHA-256 hashes (e.g., `device_hash`, `account_hash`, `dest_hash`), 6-digit BINs, issuer bank codes, and coarse geo/pincode signals (plus coarse IP subnets).
- **RBI Regulatory Context:** RBI Authentication Mechanisms Directions (effective **April 2026**) mandate dynamic 2FA on domestic UPI and card rails and expect **Risk-Based Authentication (RBA)** beyond 2FA. Never design US-style CVV-only or 1FA fallback rules for domestic payment rails.

## 3. Three Locked Domain Pillars
All three pillars are served synchronously through a single **`POST /v1/evaluate`** hot path under a **`<100ms` hard latency budget (`<35ms` p99 target)**—zero LLMs and zero OLAP queries on the hot path.

### Pillar 1 — Multi-PG Smart Routing & Outage Failover
- **Inputs:** Razorpay, Cashfree, and PayU webhook streams + monthly NPCI bank/PSP reliability priors.
- **Mechanism:**
  - Beta priors calibrated from NPCI historical performance.
  - **CUSUM circuit breaker** reacting strictly to **Technical Declines (TD)** while ignoring customer-caused **Business Declines (BD)**.
  - **Contextual Thompson Sampling** router allocating traffic across healthy payment gateways.
  - **Live Bank Outage Radar** slicing BD vs TD by bank/PSP/rail (served asynchronously off ClickHouse, never blocking `/v1/evaluate`).

### Pillar 2 — UPI ATO & Velocity Guard
Three-layer defense with explicit, honest boundaries between real-time guardrails and synthetic model training:
1. **Layer (a) — Real-Time Velocity & Entity-Link Graph Rules (Redis):** Sliding-window counters and hashed entity-link checks across `device_hash`, `ip_subnet`, `account_hash`, and `dest_hash`.
2. **Layer (b) — Behavioral Risk Model (LightGBM → ONNX):** Trained on PaySim temporal/velocity/graph features (zero balance leakage), evaluated strictly with **PR-AUC** and **Recall at `0.1%` FPR** (never raw accuracy).
3. **Layer (c) — Tiered Policy Outputs:** `ALLOW`, `STEP_UP_RBA`, `BLOCK`.
- **Honesty boundary:** PaySim trains temporal, amount, velocity, and transfer-graph patterns only; device/IP guardrails are enforced deterministically by the Redis rule layer (not fabricated as PaySim features).

### Pillar 3 — D2C COD / RTO Risk Gatekeeper
- **Features:** Point-in-time rolling historical refusal/return/cancellation behavior + checkout-time order context (strict checkout-time allowlist; zero post-order leakage) + buyer's historical prepaid share as a trust signal.
- **Model:** LightGBM → ONNX trained on COD orders at `order_id` grain.
- **Policy Output:** `ALLOW_COD` vs `FORCE_PREPAID_ONLY`.

## 4. Polyglot Storage & Tech Stack Rationale

| Component | Technology | Role & Rationale |
| :--- | :--- | :--- |
| **Runtime & Tooling** | Python 3.12+, `uv`, FastAPI, Pydantic v2, ONNX Runtime, Docker Compose | Strict typing, fast reproducible dependency management, low-latency CPU ONNX inference without Python ML-stack overhead on the hot path. |
| **Offline ETL & CI Testing** | **DuckDB** | Out-of-core raw CSV/Excel profiling, Parquet ETL, point-in-time feature SQL, and fast CI-safe tests with zero heavy database server required in GitHub Actions. |
| **Production OLTP** | **PostgreSQL** | Canonical payment state machine, webhook idempotency locks, immutable audit trails, and delayed label stitching (e.g., RTO/chargeback arrival). |
| **Online Feature Store** | **Redis** | `<5ms` online feature tiles: 1m/5m/1h bank success-rate counters, CUSUM state, and UPI sliding-window velocity counters. |
| **OLAP & Shadow Eval** | **ClickHouse** | Distributed analytical queries for the Live Bank Outage Radar (BD vs TD slicing) and offline Shadow Model v2 evaluation—kept strictly off `/v1/evaluate`. |

## 5. 4-Stage Git & CI/CD Governance (Active on GitHub)

```text
feature/* (Local PC) -> dev (CI - Dev) -> test (CI - Test) -> main (Prod, manual gate)
```

1. **Local PC (`feature/*` / `fix/*` off `dev`):** `.pre-commit-config.yaml` enforces YAML/TOML checks, EOF/whitespace cleanup, 500 KB max file size, private-key detection, `ruff check --fix`, and `ruff format`.
2. **Dev (`dev` branch):** `.github/workflows/ci-dev.yml` (`CI - Dev (Fast Checks)`) runs `uv sync --frozen --dev`, `ruff check .`, `ruff format --check .`, and `pytest -q`.
3. **Test (`test` branch):** `.github/workflows/ci-test.yml` (`CI - Test (Rigorous Suite)`) runs 4 strict jobs: `lint-and-format`, `type-check` (`mypy src tests`), `security-and-hygiene` (`bandit -r src/ -ll` + `git ls-files` guard forbidding `.csv`/`.xlsx`/`.parquet`/`.env`), and `test-and-build` (`pytest --cov=payment_project --cov-fail-under=80` + `uv build`).
4. **Prod (`main` branch):** `.github/workflows/promote-prod.yml` (`Promote Test to Prod`) is `workflow_dispatch` only, requiring literal input `confirm == "PROMOTE"`, semantic `release_version`, verified `CI - Test (Rigorous Suite)` success on the exact `origin/test` commit SHA via `gh api`, and GitHub `production` environment reviewer approval before merging, tagging `vX.Y.Z`, and publishing a GitHub Release.
