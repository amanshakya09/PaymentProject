# PaymentProject — High-Level Design (HLD)

> Canonical system architecture specification. Governed by [PROJECT_CONTEXT.md](../PROJECT_CONTEXT.md), [DATA_HYGIENE_DECISIONS.md](../DATA_HYGIENE_DECISIONS.md), [LLD.md](./LLD.md), and [AGENTS.md](../../AGENTS.md).

---

## 1. Architecture Style ADR — Hexagonal Modular Monolith (Non-Custodial Control Plane)

**Status:** Locked

### Decision
Build `PaymentProject` as a **Hexagonal Modular Monolith** deployed as three cleanly separated runtime processes rather than Day-1 distributed microservices:
1. **`api` (Control Plane Ingress):** Synchronous `POST /v1/evaluate` (`<35ms` p99) and `POST /v1/webhooks/{provider}` with in-process ONNX Runtime scoring.
2. **`outbox-worker` (Async Relay):** Polls `domain_outbox_events` (`FOR UPDATE SKIP LOCKED`) and sinks analytical telemetry to ClickHouse without blocking checkout or webhook ingestion.
3. **`offline-jobs` (Batch Data & ML):** DuckDB raw profiling/ETL and offline LightGBM → ONNX training (`data/raw/` → `data/processed/`).

```mermaid
flowchart LR
    Checkout["Merchant Checkout"] -->|"POST /v1/evaluate (<35ms p99)"| API["api Process (Hexagonal Core + ONNX)"]
    Webhooks["Razorpay / Cashfree / PayU"] -->|"POST /v1/webhooks/{provider}"| API
    API -->|"MGET / Pipeline (<5ms)"| Redis["Redis / Valkey Feature Store"]
    API -->|"ACID Write + Outbox"| PG["PostgreSQL + PgBouncer"]
    PG -->|"FOR UPDATE SKIP LOCKED"| Outbox["outbox-worker Process"]
    Outbox -->|"Async Batch Sink"| CH["ClickHouse OLAP"]
    CH --> Radar["Live Bank Outage Radar"]
    Offline["offline-jobs (DuckDB + LightGBM)"] -->|"Immutable .onnx + Priors"| API
```

### Why Over Day-1 Microservices
- **Protects `<35ms` p99 Checkout Latency:** Eliminates network serialization hops (`gRPC`/HTTP) between Q1, Q2, Q3, and ONNX Runtime scoring.
- **Avoids Distributed Transaction Tax:** One ACID PostgreSQL transaction writes `payment_intents`, `routing_decisions`, and `domain_outbox_events` together—no Saga/2PC failure modes on every checkout.
- **Minimal PCI-DSS / Regulatory Scope:** Operates strictly as a **Non-Custodial Control Plane / Decision Engine** (salted hashes, 6-digit BIN, issuer bank codes, coarse geo/pincode)—never a custodial payment execution proxy storing PAN, CVV, UPI PIN, or OTPs.

### Exact Service Extraction Triggers
Split a capability out of the modular monolith **only** when a measured threshold fires:
1. **Webhook Ingestion Service:** Extract if PG outage webhook retry storms saturate synchronous checkout HTTP workers despite worker-pool isolation.
2. **Track B GenAI Ops Plane (Phase 6):** Always run isolated from birth to segregate heavy LLM client dependencies, external API quotas, and a 2–10s SLA away from checkout.
3. **Ultra-High-Scale Core Router:** Extract the stateless Q3 router (or port hot math) only if Python CPU saturates under sustained Thompson Sampling / high-RPS evaluation load.

---

## 2. 3-Lane Payment Flow (`COD`, `UPI`, `Cards/Netbanking`) & Rescue Paths

```mermaid
flowchart LR
    Req["Checkout Eval Request"] --> Lane{"Payment Instrument"}
    Lane -- "COD" --> Q1["Q1 COD Check (ONNX + Lagged History)"]
    Q1 --> Q1Out["ALLOW_COD | FORCE_PREPAID_ONLY"]

    Lane -- "UPI" --> Q2Full["Q2 Fraud Check (Full ATO + Velocity)"]
    Q2Full -- "BLOCK" --> Deny["BLOCK"]
    Q2Full -- "ALLOW | STEP_UP_RBA" --> Q3UPI["Q3 Gateway Check (Downtime + CUSUM + TS)"]

    Lane -- "Cards / Netbanking" --> Q2Light["Q2 Fraud Check (Light Velocity + RBA)"]
    Q2Light -- "BLOCK" --> Deny
    Q2Light -- "ALLOW | STEP_UP_RBA" --> Q3Card["Q3 Gateway Check (Downtime + CUSUM + TS)"]
```

### Instrument Lane Execution Rules
- **COD Lane:** Executes **Q1 (COD Check)** only (`ALLOW_COD` vs `FORCE_PREPAID_ONLY`). Zero payment gateway (`Q3`) and zero UPI ATO ML inference (`Q2`).
- **UPI Lane:** Executes **Q2 (Fraud Check)** (full Redis sliding-window velocity & hashed entity-graph rules + PaySim LightGBM/ONNX behavioral model) followed by **Q3 (Gateway Check)** unless blocked.
- **Cards / Netbanking Lane:** Executes **Q2 (Fraud Check)** (light velocity caps + RBA rules compatible with RBI dynamic 2FA—never US-style CVV-only 1FA fallbacks) followed by **Q3 (Gateway Check)** across candidate PGs.

### 4 Payment Failure Rescue Paths (Shopper Session Recovery)
1. **Pre-OTP Silent Fallback:** Before the shopper enters an OTP or UPI PIN (e.g., PG `create_order` timeout, `5xx`, or pre-auth `TD`), silently fall back via **Q3** to the next healthy PG with zero extra friction.
2. **Post-OTP 1-Tap Retry:** After an OTP/PIN flow starts or fails with a confirmed `TD`, offer a merchant **1-tap retry** routed to an alternate healthy PG while strictly honoring **RBI single-use dynamic OTP / UPI PIN rules** (a fresh 2FA challenge is always initiated).
3. **Timeout Verify-Before-Retry:** On ambiguous gateway/bank timeouts, verify canonical payment state (PG status query + webhook reconciliation) before permitting any retry—preventing accidental **double charging**.
4. **Business Decline (BD) User Prompt:** When failure is a customer-caused `BD` (insufficient funds, wrong PIN, expired card, user cancel), **never switch payment gateway** and never penalize CUSUM; return an actionable UX prompt (`Verify UPI PIN / Check balance / Switch payment method`).

---

## 3. Multi-Signal Circuit Breaker for Q3 (Gateway Check)

```mermaid
flowchart LR
    WH["Razorpay / Cashfree Bank Downtime Webhooks"] --> SigA["Signal A: Proactive / Scheduled Gate"]
    Live["Live PG Outcomes (ok vs TD only, BD excluded)"] --> SigB["Signal B: Live CUSUM Smoke Alarm"]
    SigA --> CB["Q3 Multi-Signal Circuit Breaker"]
    SigB --> CB
    CB -->|"Healthy PGs"| TS["Contextual Thompson Sampling (NPCI Prior + Live SR)"]
    CB -->|"Active Outage"| Bypass["Quarantine PG + Failover"]
```

- **Signal A — Official Bank Downtime Webhooks (Razorpay & Cashfree):**
  - Catches scheduled bank maintenance *before* shoppers experience failures and protects low-traffic bank rails where live statistical samples are too sparse for drift detection.
  - Stored with mandatory Redis safety TTLs (`window_end - now`, or 30m default fallback) so a missed resolution webhook never permanently quarantines a bank; **blocks routing only when `status == "ACTIVE"`** (not preemptively during future `SCHEDULED` notices).
- **Signal B — Live CUSUM Smoke Alarm (Technical Declines Only):**
  - Monitors live `ok` vs `td` outcomes per `(gateway, rail, issuer_bank)` to detect unannounced bank brownouts and merchant-specific PG glitches within seconds.
  - **Strict Separation Invariant:** Customer-caused **Business Declines (`bd`) are excluded** from CUSUM updates so wrong-PIN surges or payday declines never trip healthy bank rails.

---

## 4. High Availability, SPOF Mitigation & Dynamic Scaling (Production Blueprint)

### Single Point of Failure (SPOF) Mitigation

| Layer / Component | HA & Redundancy Design | Graceful Degradation / Isolation |
| :--- | :--- | :--- |
| **Edge Ingress** | Multi-AZ Application Load Balancer (ALB) | Cross-AZ target health checks drain unhealthy zones automatically |
| **Checkout & Webhook `api`** | Stateless Active-Active FastAPI + in-process ONNX Runtime (`minReplicas >= 3` across 3 AZs) | Zero shared in-memory session state; pod loss affects zero queued state |
| **Redis / Valkey** | Multi-AZ replicated/clustered online feature store | Strict `<15ms` read timeout falls back to in-memory NPCI Beta priors (`degraded=True`) and safe Q2/Q3 fallback rules |
| **PostgreSQL OLTP** | Multi-AZ Primary + Standby fronted by **PgBouncer (transaction pooling)** | Absorbs connection bursts without exhausting DB backend slots |
| **`outbox-worker`** | Multi-replica workers claiming rows via **`FOR UPDATE SKIP LOCKED`** | Lock-free concurrent catch-up after worker restarts with at-least-once delivery |
| **ClickHouse OLAP** | `ReplicatedMergeTree` cluster completely off the hot path | Checkout `POST /v1/evaluate` never touches ClickHouse; outages pause Radar only |

### Dynamic Cost-Optimized Scaling (`VPA -> HPA + KEDA -> Karpenter`)

```mermaid
flowchart LR
    VPA["VPA (Recommendation-Only Sizing)"] --> HPA["HPA + KEDA (RPS / CPU / Outbox Lag / Pre-Warm)"]
    HPA --> Karp["Karpenter Node Provisioner"]
    Karp --> OD["On-Demand Baseline (3 AZs)"]
    Karp --> Spot["Spot Burst Pool (Stateless Workers)"]
    Karp --> PDB["Off-Peak Consolidation + Peak PDBs"]
```

- **VPA (Recommendation-Only):** Observes real CPU/memory distributions over time and recommends container resource requests without triggering disruptive live pod restarts on latency-sensitive checkout containers.
- **HPA + KEDA:** Scales `api` pods quickly on CPU/RPS signals, scales `outbox-worker` dynamically from zero/min on `domain_outbox_events` backlog via KEDA, and triggers **scheduled pre-warming** before predictable festive / flash-sale surges.
- **Karpenter:** Maintains an **On-Demand baseline spread across 3 AZs** for stateful resilience and baseline SLA floor, bursts stateless compute onto diversified **Spot capacity**, and enables **off-peak node consolidation protected by strict peak-window Pod Disruption Budgets (PDBs)**.
