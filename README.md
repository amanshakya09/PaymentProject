# PaymentProject — Non-Custodial Indian Payments Reliability, UPI ATO & COD/RTO Risk Engine

`PaymentProject` is a production-oriented, non-custodial risk and smart-routing control plane built around the realities of Indian digital payments: multi-gateway outages, strict separation of customer vs. technical declines, dynamic 2FA mandates, UPI account-takeover (ATO) velocity spikes, and D2C Cash-on-Delivery Return-to-Origin (RTO) shrinkage.

> **Version:** `1.0.0` | **Architecture:** Hexagonal Modular Monolith (`FastAPI` + `ONNX Runtime` + `Redis` + `PostgreSQL` + `ClickHouse` + `DuckDB`)

---

## 1. Non-Custodial & Regulatory Boundary (India)

- **Zero Custodial Secrets:** Rejects raw card PANs, CVVs, UPI PINs, OTPs, and plaintext PII at Pydantic ingress (`NonCustodialModel`, `extra="forbid"`). Accepts only salted 64-char SHA-256 hashes (`order_hash`, `account_hash`, `device_hash`), 6-digit BINs, issuer bank codes, coarse IP subnets, and 3-digit pincode prefixes.
- **RBI Authentication Mechanisms Directions (Effective April 1, 2026):** Domestic UPI and card rails mandate dynamic 2FA and risk-based step-up beyond 2FA.
  - Pillar 2 outputs `ALLOW`, `STEP_UP_RBA`, or `BLOCK`—never US-style CVV-only or 1FA fallback rules.
  - Post-OTP technical failure recovery (`POST_OTP_ONE_TAP_RETRY`) strictly requires fresh 2FA initiation (`require_fresh_2fa=True`), honoring single-use dynamic OTP / UPI PIN rules.

---

## 2. Three Core Pillars (`POST /v1/evaluate`)

```mermaid
flowchart LR
    Req["POST /v1/evaluate"] --> Lane{"Payment Rail"}
    Lane -- "COD" --> Q1["Q1: COD Gatekeeper (ONNX + Lagged History)"]
    Q1 --> Q1Out["ALLOW_COD | FORCE_PREPAID_ONLY"]

    Lane -- "UPI | CARD | NETBANKING" --> Q2["Q2: UPI ATO Guard (Redis Velocity + PaySim ONNX)"]
    Q2 -- "BLOCK" --> Block["BLOCK"]
    Q2 -- "ALLOW | STEP_UP_RBA" --> Q3["Q3: Smart Router (Downtime Webhooks + TD CUSUM + Thompson Sampling)"]
    Q3 --> PG["Selected PG + Ranked Fallbacks"]
```

### Runtime Topology & Transactional Outbox

```mermaid
flowchart LR
    Client["Checkout & PG Webhooks"] --> API["api (4x Uvicorn + In-Process ONNX)"]
    API -->|"1-Pipeline Batch (<5ms)"| Redis["Redis 7 (1h SR, CUSUM, Downtime TTL)"]
    API -->|"Non-Blocking Audit Queue"| PG["PostgreSQL 16 (ACID State + Outbox)"]
    PG -->|"FOR UPDATE SKIP LOCKED"| Worker["outbox-worker (Retry + DLQ)"]
    Worker -->|"Async Batch"| CH["ClickHouse OLAP"]
    CH -->|"GET /v1/radar/banks"| UI["GET /radar UI (BD vs TD)"]
```

| Pillar | What It Solves | Design Highlights |
| :--- | :--- | :--- |
| **Q1 — D2C COD/RTO Gatekeeper** | Prevents high-risk COD orders from becoming reverse-logistics losses (`RTO`). | Strict checkout-time feature allowlist (17 post-order columns excluded), `order_id`-grain lag features, Layer-1 repeat-RTO guardrails + LightGBM/ONNX (`ALLOW_COD` / `FORCE_PREPAID_ONLY`). |
| **Q2 — UPI ATO & Velocity Guard** | Blocks account-takeover bursts without fabricating fake PaySim columns. | Clear two-tier honesty: deterministic Redis sliding-window caps (`device_hash`, `ip_subnet`, `account_hash`) + PaySim LightGBM ONNX behavioral risk model trained on `TRANSFER` + `CASH_OUT` (`oldbalance*`/`newbalance*`/`isFlaggedFraud` dropped). |
| **Q3 — Multi-PG Smart Routing** | Fails over cleanly across Razorpay, Cashfree, and PayU during bank/PG outages. | Combines Signal A (official Razorpay/Cashfree downtime webhooks with mandatory safety TTLs) + Signal B (**TD-only** CUSUM, strictly ignoring customer Business Declines) + NPCI-prior Contextual Thompson Sampling. |

---

## 3. Verified Data Hygiene, ML Evaluation & Benchmark Results

All numbers below are observed from clean offline runs and live Docker Compose benchmarks—never inflated or synthetic-hyped:

### Raw Data Audit (`docs/data_profile.md` & `docs/DATA_HYGIENE_DECISIONS.md`)
- **NPCI UPI Ecosystem (36 `.xlsx` reports, May–Oct 2026):** Quarantined 2 upstream duplicate files via normalized content-hash checks (`chargebacks/2026-Oct` vs `2026-May`; `psp_performance/2026-Oct-Payer` vs `2026-Oct-Payee`), parsed `report_month` strictly from filenames (`2026-Aug-Remitter` Row 1 banner mistakenly said `Jul'26`), normalized mixed `%` cells to `[0.0, 1.0]` floats, and canonicalized bank/PSP entity variants across 34 automated hygiene flags.
- **PaySim (`6,362,620` rows, `8,213` frauds = `0.1291%`):** Dropped all 4 balance-leakage columns plus `isFlaggedFraud` (16 rows, 100% fraud overlap); computed velocity/fan-in/fan-out graphs over all rows before training on `TRANSFER` (`0.7688%` fraud) + `CASH_OUT` (`0.1840%` fraud); added `is_zero_amount` guards for 16 zero-amount rows.
- **India E-Commerce Orders (`165,157` item rows -> `90,000` distinct `order_id`s):** Aggregated strictly to `order_id` grain before chronological splitting; restricted training to COD orders (`4.59%` RTO vs `0.00%` across prepaid instruments) using `y_rto = (order_status == 'RTO')` (since `is_returned` excludes RTOs); applied a late-September maturity cutoff after detecting October delivery right-censoring.

### Intelligence Engine & Shadow Model v2 Evaluation

| Pillar / Run | Evaluation Slice | Headline Verified Metrics | Gate / Business Insight |
| :--- | :--- | :--- | :--- |
| **Q3 Routing (`simulate_routing.py`)** | 4-phase outage + BD-surge stream (`1,600` txns) | **CUSUM + TS:** `99.25%` Tech SR, `12` total TDs, `6` outage-window TDs, **`0` BD false-trips** (vs. Round Robin `94.19%` SR / `93` TDs; Naive Total-Decline Breaker `5` false-trips). | Decoupling `BD` from `TD` prevents payday/wrong-PIN waves from tripping healthy banks. |
| **Q2 ATO (`ato_lgbm_v1` vs `v2`)** | PaySim chronological test (`104,179` rows, `2,368` frauds, `0.1%` FPR) | **v1 Champion:** `PR-AUC = 0.56259`, `Recall @ 0.1% FPR = 33.11%`, `Brier = 0.015264`, `0.1144ms` avg ONNX latency.<br>**v2 Challenger (`num_leaves=15`):** `PR-AUC = 0.53508` (`-0.02751`), `Recall = 36.36%`, `Brier = 0.02152` (`+0.00626`), `Spearman = 0.9048`, `1.04%` flips. | Shadow Gate verdict: **`REJECT`** (`v2` overfit & hurt PR-AUC/Brier). |
| **Q1 COD/RTO (`cod_rto_lgbm_v1`)** | COD chronological test (`3,057` orders, `145` RTOs = `4.74%` base rate) | **v1 LightGBM ONNX:** `ROC-AUC = 0.590734`, `PR-AUC = 0.062796` (`+0.012999` vs heuristic `0.049797`), `Recall @ 5% FPR = 6.21%` (`9` TPs vs `1` TP heuristic, `4.05%` actual FPR).<br>**v2 Challenger:** `PR-AUC = 0.06087` -> **`REJECT`**. | Public dataset lift is modest (`7.09%` precision vs `66.95%` INR break-even precision in [docs/cod_eval_report.md](docs/cod_eval_report.md)); hard blocking stays restricted to Layer-1 chronic offenders. |

### Latency, Throughput & Chaos Resilience ([`docs/benchmark_report.md`](docs/benchmark_report.md))

Measured against live Docker Compose (`postgres` + `redis` + `clickhouse` + `4x uvicorn` `api` + `outbox-worker`) using unique SHA-256 hashes across `50% UPI / 30% Card / 20% COD` after 50 warm-up requests:

- **In-Process Server Latency:** `server_p50 = 2.86-3.26 ms`, `server_p99 = 7.71 ms` (`c=25`) / `9.71 ms` (`c=50`) — comfortably under the `<35ms` p99 SLO.
- **Throughput:** `448.8 RPS` direct in-container Linux loopback (`c=25`, `p50=49.97ms`, `c=1 p99=8.16ms`); `62.2-78.9 RPS` through Windows Docker Desktop's WSL2 host NAT proxy.
- **Redis-Down Chaos (`docker compose stop redis`, 100 requests @ `c=25`):** **`0.00%` HTTP error rate (`100/100` `200 OK`)** with `server_p50 = 0.44 ms` once `RedisFeatureStore`'s 5s fast-fail circuit cooldown trips (`72/100` `degraded=True` with `redis_sr_fallback`; `20%` COD & ~`8%` ATO `BLOCK` skip Q3). See [docs/benchmark_report.md](docs/benchmark_report.md) for single-host CPU/DNS caveats and when to graduate to `k6` or distributed `Locust`.

---

## 4. Real Bugs Caught & Fixed Before `v1.0.0`

1. **Alpine IPv6 ClickHouse Healthcheck Refusal:** `clickhouse:24.8-alpine` bound IPv4 (`0.0.0.0:8123`), while Alpine `localhost` resolved `[::1]` and refused connections. Switched Compose healthchecks to `127.0.0.1`.
2. **~4.5% SHA-256 False-Positive PAN Rejections:** Real `hashlib.sha256().hexdigest()` strings frequently contain 13+ consecutive `0-9` hex characters, triggering `_PAN_PATTERN` at API ingress. Exempted validated 64-char hex digests strictly on `_SAFE_SHA256_HASH_KEYS`.
3. **CI Minute-Boundary Clock Flake (`:52s -> :04s`):** Adding `+10s` to `time.time()` pushed synthetic TD counters into future minute `M+1` while `get_snapshot` scanned `[M-59..M]`. Injected deterministic `clock` + `now_ts` across `PgStateStore`, `RedisFeatureStore`, `SmartGatewayRouter`, and `FakeRedisClient` TTL eviction, locked by a fixed `:52s` regression test.
4. **Chaos DNS Stampede & Redis N+1:** Eliminated 6x Redis roundtrips per evaluation via `BatchCorridorPort` (`3.13ms -> 1.80ms` hot path), added `_AsyncAuditQueue` so PostgreSQL commits never stall HTTP keep-alive sockets, and added a 5s client circuit cooldown on Redis failure.

---

## 5. Fresh-Clone Quickstart (`Docker Compose` + Live Radar UI)

1. **Configure environment:**
   ```bash
   cp env.example .env
   ```
2. *(Optional on fresh clone)* Generate synthetic demo NPCI priors and `.onnx` models in ~2 seconds (otherwise the API still boots and runs deterministic degraded fallbacks on `/v1/evaluate`):
   ```bash
   uv sync --frozen --dev
   uv run python scripts/bootstrap_demo_models.py
   ```
3. **Boot the full stack (PostgreSQL 16 + Redis 7 + ClickHouse 24.8 + FastAPI + Outbox Worker):**
   ```bash
   docker compose up --build -d
   ```
4. **Populate telemetry and open the Live Bank Outage Radar UI:**
   ```bash
   uv run python scripts/demo_outage_sim.py
   ```
   Then open **`http://127.0.0.1:8000/radar`** in your browser to inspect live OK / Customer BD / Technical Decline (TD) slicing and health probes (`GET /healthz`, `GET /readyz`).

5. **Run all local verification gates (CI-safe):**
   ```bash
   uv run lint-imports
   uv run ruff check .
   uv run ruff format --check .
   uv run mypy src tests benchmarks scripts
   uv run bandit -r src/ -ll
   uv run pytest --cov=payment_project --cov-report=term-missing --cov-fail-under=80
   ```

---

## 6. Post-`v1.0.0` Roadmap: Track B (Phase 6)

Track B (**Phase 6 — Isolated GenAI Ops & Investigation Copilot**) is explicitly **post-`v1.0.0`** scope:
- Deployed as a separate worker/service process (never imported on `/v1/evaluate`) with a `2-10s` async SLA over ClickHouse telemetry and PostgreSQL audit summaries for bank outage root-cause narratives and chargeback/dispute evidence packs.
- Release promotion to `main` (`v1.0.0`) runs strictly via `.github/workflows/promote-prod.yml` after `CI - Test (Rigorous Suite)` passes on `test`.
