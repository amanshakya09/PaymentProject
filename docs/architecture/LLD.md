# PaymentProject — Low-Level Design (LLD)

> Phase 1B architecture specification. Governed by [PROJECT_CONTEXT.md](../PROJECT_CONTEXT.md), [DATA_HYGIENE_DECISIONS.md](../DATA_HYGIENE_DECISIONS.md), and [AGENTS.md](../../AGENTS.md).

---

## 1. System Topology & Hot-Path Latency Budget

All three pillars execute synchronously behind a single **`POST /v1/evaluate`** endpoint with a **`<100ms` hard budget** and **`<35ms` p99 target**. Zero LLM calls and zero ClickHouse/OLAP queries sit on the hot path.

```mermaid
flowchart LR
    Client["Merchant Checkout"] -->|"POST /v1/evaluate"| API["FastAPI + Pydantic v2"]
    API -->|"MGET / pipeline (<5ms)"| Redis["Redis Feature Store"]
    API -->|"In-process CPU (<8ms)"| ONNX["ONNX Runtime (Pillar 2 & 3)"]
    API -->|"Prior + CUSUM + TS (<3ms)"| Router["Pillar 1 Smart Router"]
    API -->|"Response (<35ms p99)"| Client
    API -.->|"Async audit queue"| PG["PostgreSQL OLTP"]
    API -.->|"Async event sink"| CH["ClickHouse OLAP"]

    PGW["Razorpay / Cashfree / PayU"] -->|"POST /v1/webhooks/{provider}"| WH["HMAC + Idempotency Handler"]
    WH -->|"Dedup fast check"| Redis
    WH -->|"UNIQUE lock + state machine"| PG
    WH -->|"Update 1m/5m/1h SR & CUSUM"| Redis
    WH -.->|"BD vs TD analytics sink"| CH

    CH --> Radar["Live Bank Outage Radar UI"]
    CH --> Shadow["Shadow Model v2 Offline Eval"]
    Raw["data/raw/ (read-only)"] --> Duck["DuckDB Offline ETL"]
    Duck --> Parquet["data/processed/*.parquet"]
```

### Hot-Path Latency Budget (`POST /v1/evaluate`)

| Stage | Target (p99) | Notes |
| :--- | ---: | :--- |
| TLS / ASGI ingress + Pydantic v2 validation | `2ms` | Strict regex/length bounds reject raw PAN/CVV/PII immediately |
| Redis pipelined read (bank SR, CUSUM, TS, velocity, COD cache) | `5ms` | Single round-trip `PIPELINE`; fail-safe defaults if Redis times out at `15ms` |
| Pillar 1 routing (CUSUM filter + Contextual Thompson Sampling) | `3ms` | Pure NumPy/stdlib Beta sampling in-process |
| Pillar 2 Redis velocity rules + LightGBM ONNX inference | `8ms` | Single pre-loaded `InferenceSession` (`CPUExecutionProvider`, batch=1) |
| Pillar 3 checkout-time COD allowlist + LightGBM ONNX inference | `6ms` | Executed only when `payment_intent_mode` includes COD |
| Policy merge + response serialization + async audit enqueue | `4ms` | Fire-and-forget enqueue; OLTP write never blocks checkout response |
| **Total Estimated p99** | **`28ms`** | `7ms` headroom below `<35ms` target; `72ms` below `<100ms` hard cap |

---

## 2. Canonical Parquet Schemas (`data/processed/`)

Produced by Phase 2 DuckDB ETL from immutable `data/raw/`. Never committed to Git (`.gitignore` enforced + CI guard).

### 2.1 NPCI Cleaned Tables (`data/processed/npci/`)

- **`npci_remitter_banks.parquet`** (PK: `report_month`, `bank_canonical`):
  | Column | DuckDB Type | Nullable | Rule / Origin |
  | :--- | :--- | :--- | :--- |
  | `report_month` | `DATE` | No | First day of month parsed strictly from filename (never Row 1 banner) |
  | `bank_canonical` | `VARCHAR` | No | Trimmed, `\xa0`→space, `#`/`*` stripped, canonical casing |
  | `total_volume_mn` | `DOUBLE` | No | Commas stripped (US & Indian lakh/crore grouping) |
  | `approved_rate` | `DOUBLE` | No | Normalized to `[0.0, 1.0]` |
  | `bd_rate` | `DOUBLE` | No | Normalized to `[0.0, 1.0]` |
  | `td_rate` | `DOUBLE` | No | Normalized to `[0.0, 1.0]` (alias: `TD%`) |
  | `debit_reversal_count_mn` | `DOUBLE` | Yes | `'-'` dash placeholder mapped to `NULL` |
  | `debit_reversal_sr` | `DOUBLE` | Yes | Normalized to `[0.0, 1.0]` |
  | `udir_auto_update_sr` | `DOUBLE` | Yes | Populated Sep–Oct 2026+ only (`NULL` for May–Aug) |
  | `udir_refund_sr` | `DOUBLE` | Yes | Populated Sep–Oct 2026+ only (`NULL` for May–Aug) |
  | `source_file` | `VARCHAR` | No | Lineage filename |
  | `source_sha256` | `VARCHAR` | No | Normalized row-content SHA-256 |

- **`npci_psp_performance.parquet`** (PK: `report_month`, `psp_role`, `psp_canonical`):
  `report_month DATE`, `psp_role VARCHAR` (`'PAYER'` | `'PAYEE'`), `psp_canonical VARCHAR`, `total_volume_mn DOUBLE`, `approved_rate DOUBLE`, `bd_rate DOUBLE`, `td_rate DOUBLE`, `source_file VARCHAR`, `source_sha256 VARCHAR`. *(Quarantines `2026-Oct-Payer` duplicate of `2026-Oct-Payee`.)*

- **`npci_chargebacks.parquet`** (PK: `report_month`, `bank_code`):
  `report_month DATE`, `bank_code VARCHAR`, `bank_canonical VARCHAR`, `total_txns BIGINT`, `cb_ratio DOUBLE` (`[0.0, 1.0]`), `cb_received BIGINT`, `cb_accepted BIGINT`, `representment_raised BIGINT`, `source_file VARCHAR`, `source_sha256 VARCHAR`. *(Quarantines `2026-Oct` duplicate of `2026-May`; maps Jun snake_case headers via alias table.)*

- **`npci_traffic_p2p_p2m.parquet`** (PK: `report_month`):
  `report_month DATE`, `total_volume_mn DOUBLE`, `total_value_cr DOUBLE`, `p2p_volume_mn DOUBLE`, `p2p_value_cr DOUBLE`, `p2m_volume_mn DOUBLE`, `p2m_value_cr DOUBLE`, `source_file VARCHAR`, `source_sha256 VARCHAR`.

- **`npci_upi_apps.parquet`** (PK: `report_month`, `app_canonical`):
  `report_month DATE`, `app_canonical VARCHAR`, `cit_volume_mn DOUBLE`, `cit_value_cr DOUBLE`, `b2c_volume_mn DOUBLE`, `b2c_value_cr DOUBLE`, `b2b_volume_mn DOUBLE`, `b2b_value_cr DOUBLE`, `on_us_volume_mn DOUBLE` (nullable for Oct 2026+), `on_us_value_cr DOUBLE` (nullable for Oct 2026+), `total_volume_mn DOUBLE`, `total_value_cr DOUBLE`, `source_file VARCHAR`, `source_sha256 VARCHAR`.

- **`npci_quarantine_manifest.parquet`**:
  `subfolder VARCHAR`, `quarantined_file VARCHAR`, `duplicate_of VARCHAR`, `normalized_sha256 VARCHAR`, `reason VARCHAR`, `detected_at TIMESTAMP`.

### 2.2 PaySim Canonical Feature Table (`data/processed/paysim_features.parquet`)

- **Excluded columns (strictly absent):** `oldbalanceOrg`, `newbalanceOrig`, `oldbalanceDest`, `newbalanceDest` (`DROP_LEAKY_BALANCE`), `isFlaggedFraud` (`DROP_RULE_FLAG`).
- **Scope:** Velocity & graph features computed over **all `6,362,620` rows** chronologically; train/eval filters to `is_fraud_eligible_type = TRUE` (`TRANSFER` + `CASH_OUT`).

| Column | DuckDB Type | Notes |
| :--- | :--- | :--- |
| `step` | `INTEGER` | Hour index `1..743` (chronological split key) |
| `tx_type` | `VARCHAR` | `TRANSFER`, `CASH_OUT`, `PAYMENT`, `CASH_IN`, `DEBIT` |
| `amount` | `DOUBLE` | Raw transaction amount |
| `is_zero_amount` | `BOOLEAN` | Explicit guard for 16 `amount == 0.0` rows |
| `log1p_amount` | `DOUBLE` | `ln(1 + amount)` |
| `orig_hash` / `dest_hash` | `VARCHAR` | Salted SHA-256 of `nameOrig` / `nameDest` (join/group key only, never model feature) |
| `orig_tx_cnt_1h` / `6h` / `24h` | `INTEGER` | Strictly prior causal window counts (`prior_step < current_step` or ordered prior rows) |
| `orig_amt_sum_1h` / `24h` | `DOUBLE` | Prior cumulative outgoing volume |
| `orig_amt_to_mean_ratio_24h` | `DOUBLE` | Guarded with `NULLIF(prev_mean, 0)` |
| `orig_unique_dest_24h` | `INTEGER` | Out-degree / fan-out velocity |
| `dest_unique_orig_24h` | `INTEGER` | In-degree / mule fan-in velocity |
| `dest_cashout_ratio_6h` | `DOUBLE` | Prior cash-out share on destination entity |
| `orig_sec_since_prev_tx` | `INTEGER` | Inter-arrival gap (`NULL` on first tx) |
| `is_fraud_eligible_type` | `BOOLEAN` | `tx_type IN ('TRANSFER', 'CASH_OUT')` |
| `is_fraud` | `TINYINT` | Target `0` / `1` |

### 2.3 COD / RTO Order-Grain Table (`data/processed/cod_rto_orders.parquet`)

- **Grain:** Exactly **`1` row per `order_id`** (`90,000` rows total before maturity filtering).
- **Training filter (Pillar 3):** `payment_method == 'Cash on Delivery' AND is_pre_shipment_cancelled == FALSE AND is_mature_for_training == TRUE`.
- **Target:** `y_rto = (order_status_canonical == 'RTO')` (canonicalized from raw `'RTO (Returned to Origin)'` in `order_status` / `'RTO'` in `item_status`). Never derived from `is_returned`.
- **Checkout-time allowlist columns:** `order_id`, `order_datetime`, `customer_hash`, `gender`, `age`, `city`, `state`, `region`, `city_tier`, `account_tenure_days`, `is_plus_member`, `sale_event`, `device`, `payment_method`, `coupon_used`, `coupon_discount`, `shipping_fee`, `cod_fee`, `items_count`, `order_value`, `amount_paid`, `unique_categories`, `has_size_based_item`, `min_product_rating`, `avg_seller_rating`, `fulfilled_by_mode`, `promised_delivery_days_max`, `courier_partner_mode`.
- **Strictly lagged historical features (`prior_order_datetime < current_order_datetime`):** `cust_prior_orders_cnt`, `cust_prior_cod_orders_cnt`, `cust_prior_prepaid_share`, `cust_prior_rto_rate_90d`, `cust_prior_return_rate_90d`, `cust_prior_cancel_rate_90d`, `cust_prior_late_delivery_rate_90d` (derived from `is_late_delivery` explicitly cast to nullable **`BOOLEAN`**), `city_tier_prior_rto_rate_90d`, `category_prior_rto_rate_90d`.
- **Offline label/audit-only columns (never in checkout allowlist):** `order_status_raw`, `order_status_canonical`, `is_pre_shipment_cancelled`, `is_mature_for_training` (`order_datetime <= maturity_cutoff_ts`, excluding late-September right-censored orders), `y_rto`.

---

## 3. PostgreSQL Production OLTP DDL

Strictly **non-custodial**: zero PAN, CVV, UPI PIN, OTP, email, phone, or plain-text PII columns exist anywhere.

```sql
CREATE TABLE payment_intents (
    payment_intent_id    UUID PRIMARY KEY,
    merchant_id          VARCHAR(64) NOT NULL,
    idempotency_key      VARCHAR(128) NOT NULL,
    order_hash           CHAR(64) NOT NULL,          -- salted SHA-256
    account_hash         CHAR(64) NOT NULL,          -- salted SHA-256
    device_hash          CHAR(64),
    ip_subnet            CIDR,                       -- coarse /24 or /48 only
    payment_rail         VARCHAR(24) NOT NULL,       -- UPI | CARD | NETBANKING | COD
    bin6                 CHAR(6),                    -- cards only; never PAN
    issuer_bank_code     VARCHAR(16) NOT NULL,
    pincode_prefix       CHAR(3),                    -- coarse geo signal
    amount_paise         BIGINT NOT NULL CHECK (amount_paise >= 0),
    currency             CHAR(3) NOT NULL DEFAULT 'INR',
    selected_pg          VARCHAR(24),                -- RAZORPAY | CASHFREE | PAYU
    canonical_state      VARCHAR(32) NOT NULL,
    state_rank           SMALLINT NOT NULL DEFAULT 10,
    last_event_at        TIMESTAMPTZ,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (merchant_id, idempotency_key)
);

CREATE TABLE routing_decisions (
    decision_id          UUID PRIMARY KEY,
    payment_intent_id    UUID NOT NULL REFERENCES payment_intents(payment_intent_id),
    selected_pg          VARCHAR(24),
    candidate_pgs        TEXT[] NOT NULL,
    pillar1_scores       JSONB NOT NULL,             -- Beta mean, TS draw, CUSUM flags
    pillar2_decision     VARCHAR(24) NOT NULL,       -- ALLOW | STEP_UP_RBA | BLOCK
    pillar2_score        DOUBLE PRECISION,
    pillar2_rule_hits    TEXT[] NOT NULL DEFAULT '{}',
    pillar3_decision     VARCHAR(24) NOT NULL,       -- ALLOW_COD | FORCE_PREPAID_ONLY | NOT_APPLICABLE
    pillar3_score        DOUBLE PRECISION,
    shadow_v2_scores     JSONB,                      -- offline comparison only
    degraded_mode_flags  TEXT[] NOT NULL DEFAULT '{}',
    model_versions       JSONB NOT NULL,
    latency_ms           DOUBLE PRECISION NOT NULL,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE webhook_events (
    id                   BIGSERIAL PRIMARY KEY,
    provider             VARCHAR(24) NOT NULL,       -- RAZORPAY | CASHFREE | PAYU
    provider_event_id    VARCHAR(128) NOT NULL,
    payment_intent_id    UUID REFERENCES payment_intents(payment_intent_id),
    event_type           VARCHAR(64) NOT NULL,
    failure_class        VARCHAR(8),                 -- BD | TD | NULL
    payload_sha256       CHAR(64) NOT NULL,
    sig_verified         BOOLEAN NOT NULL,
    processing_status    VARCHAR(32) NOT NULL,       -- RECEIVED | PROCESSED | IGNORED_STALE | QUARANTINED_INVALID_SIG | FAILED_RETRYABLE
    provider_event_ts    TIMESTAMPTZ,
    received_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    processed_at         TIMESTAMPTZ,
    UNIQUE (provider, provider_event_id)
);

CREATE TABLE delayed_labels (
    label_id             BIGSERIAL PRIMARY KEY,
    payment_intent_id    UUID REFERENCES payment_intents(payment_intent_id),
    order_hash           CHAR(64) NOT NULL,
    label_domain         VARCHAR(24) NOT NULL,       -- ATO_FRAUD | CHARGEBACK | COD_RTO | COD_RETURN
    label_value          VARCHAR(32) NOT NULL,       -- FRAUD | LEGIT | RTO | DELIVERED | RETURN_APPROVED | RETURN_REJECTED
    event_time           TIMESTAMPTZ NOT NULL,
    ingested_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    source               VARCHAR(32) NOT NULL
);

CREATE INDEX idx_pi_account_created ON payment_intents (account_hash, created_at DESC);
CREATE INDEX idx_wh_intent ON webhook_events (payment_intent_id, received_at DESC);
CREATE INDEX idx_labels_order_time ON delayed_labels (order_hash, event_time DESC);
```

---

## 4. Redis Key Schema & TTL Design (`<5ms` Feature Tiles)

Bucketed counters (`HASH` / `INCRBY`) avoid unbounded `ZSET` memory scans on high-RPS bank traffic while providing `O(1)` updates and `O(W)` pipelined reads across 1m/5m/1h windows.

| Key Pattern | Type | Fields / Value | TTL | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| `sr:{pg}:{rail}:{bank}:{epoch_min}` | `HASH` | `ok`, `bd`, `td` (int counters) | `2h` | 1m / 5m / 1h bank SR aggregation (read last 60 bucket keys via `PIPELINE`) |
| `cusum:{pg}:{rail}:{bank}` | `HASH` | `s_pos`, `mu_0`, `h`, `k`, `tripped`, `cooldown_until` | `24h` | **TD-only** CUSUM circuit-breaker state (ignores customer `bd` declines) |
| `ts:{pg}:{rail}:{bank}` | `HASH` | `alpha`, `beta`, `prior_month` | `7d` | Contextual Thompson Sampling Beta posterior seeded from NPCI priors |
| `vel:acct:{account_hash}:1h` | `ZSET` | member=`tx_id`, score=`epoch_ms` | `2h` | Sliding-window UPI account velocity (count & amt sum via paired key or encoded member) |
| `vel:dev:{device_hash}:10m` | `ZSET` | member=`tx_id`, score=`epoch_ms` | `30m` | Burst attempts per hashed device |
| `vel:ip:{ip_subnet}:10m` | `ZSET` | member=`tx_id`, score=`epoch_ms` | `30m` | Burst attempts per coarse subnet |
| `graph:dev_accts:{device_hash}:24h` | `HLL` | HyperLogLog of `account_hash` | `48h` | Shared-device fan-out anomaly (`PFCOUNT` in `O(1)`, ~12 KB cap) |
| `graph:acct_dests:{account_hash}:1h` | `HLL` | HyperLogLog of `dest_hash` | `2h` | Rapid unique-beneficiary fan-out (mule/ATO pattern) |
| `cod:buyer:{account_hash}` | `HASH` | `orders`, `cod_orders`, `prepaid_share`, `rto_90d`, `cancel_90d`, `updated_ts` | `14d` | Pre-computed checkout-time historical COD trust vector |
| `wh:seen:{provider}:{event_id}` | `STRING` | `"1"` (`SET NX EX`) | `48h` | Fast webhook duplicate short-circuit (PostgreSQL `UNIQUE` stays authoritative) |

**Graceful Degradation:** If Redis read exceeds `15ms` or is unreachable during `/v1/evaluate`:
- Pillar 1 falls back to in-memory NPCI Beta priors (`degraded_mode_flags += ["redis_sr_fallback"]`).
- Pillar 2 fails cautiously to `STEP_UP_RBA` for high-amount `TRANSFER`/`CASH_OUT` (never silently downgrading domestic 2FA).
- Pillar 3 falls back to conservative cold-start buyer priors.

---

## 5. Webhook Idempotency & Canonical Payment State Machine

### Processing Sequence (`POST /v1/webhooks/{provider}`)
1. Read **raw request body bytes** before JSON parsing.
2. Verify HMAC-SHA256 signature with **`hmac.compare_digest`** using the provider's secret. If invalid → persist minimal record with `processing_status = 'QUARANTINED_INVALID_SIG'`, return `401` (do **not** mutate payment state or Redis counters).
3. Fast-path Redis check `SET wh:seen:{provider}:{event_id} 1 NX EX 172800`. If already seen → return `200` (`duplicate: true`).
4. Execute PostgreSQL transaction:
   - `INSERT INTO webhook_events (...) VALUES (...) ON CONFLICT (provider, provider_event_id) DO NOTHING RETURNING id`. If conflict → commit & return `200` (`duplicate: true`).
   - `SELECT canonical_state, state_rank FROM payment_intents WHERE payment_intent_id = $1 FOR UPDATE`.
   - Compare incoming event's monotonic `state_rank` against current `state_rank`:
     - If incoming `state_rank < current` (out-of-order stale webhook, e.g., `PENDING_2FA` arriving after `CAPTURED`) → mark webhook `IGNORED_STALE`, commit, return `200`.
     - If valid forward transition → update `payment_intents`, mark webhook `PROCESSED`, commit.
5. After DB commit: increment Redis `sr:{pg}:{rail}:{bank}:{epoch_min}` (`ok` / `bd` / `td`), update CUSUM **only on `ok` or `td`** (never `bd`), update Thompson Sampling Beta posterior (`alpha`/`beta`), and emit analytical record asynchronously to ClickHouse.

### Canonical State Machine (Monotonic Ranks)

```mermaid
stateDiagram-v2
    [*] --> CREATED: rank 10
    CREATED --> ROUTED: rank 20
    ROUTED --> PENDING_2FA: rank 30
    PENDING_2FA --> AUTHORIZED: rank 40
    PENDING_2FA --> FAILED_BD: rank 50 (customer decline)
    PENDING_2FA --> FAILED_TD: rank 50 (bank/PG technical)
    AUTHORIZED --> CAPTURED: rank 60
    AUTHORIZED --> FAILED_TD: rank 50
    ROUTED --> EXPIRED: rank 50
    CAPTURED --> REFUNDED: rank 70
    CAPTURED --> CHARGEBACK_OPEN: rank 80
    CHARGEBACK_OPEN --> CHARGEBACK_WON: rank 90
    CHARGEBACK_OPEN --> CHARGEBACK_LOST: rank 90
```

*Terminal/post-capture invariants:* Once `state_rank >= 60` (`CAPTURED`), late `FAILED_TD`, `FAILED_BD`, `EXPIRED`, or `PENDING_2FA` webhooks are recorded as `IGNORED_STALE` and never regress canonical state or corrupt CUSUM counters.

---

## 6. Pydantic v2 API Contracts

### `POST /v1/evaluate`

**Request (`EvaluateRequest`, `extra="forbid"`):**
- `merchant_id: str`
- `idempotency_key: str`
- `order_hash: str` (`^[0-9a-f]{64}$`)
- `account_hash: str` (`^[0-9a-f]{64}$`)
- `device_hash: str | None` (`^[0-9a-f]{64}$`)
- `ip_subnet: str | None` (coarse CIDR only, e.g., `203.0.113.0/24`)
- `payment_rail: Literal["UPI", "CARD", "NETBANKING", "COD"]`
- `allow_cod_option: bool = False`
- `bin6: str | None` (`^\d{6}$` — card rails only; validator rejects any 13–19 digit PAN-like string anywhere in request)
- `issuer_bank_code: str`
- `pincode_prefix: str` (`^\d{3}$`)
- `amount_paise: int` (`ge=0`) — **integer paise** prevents float rounding errors
- `currency: Literal["INR"] = "INR"`
- `candidate_pgs: list[Literal["RAZORPAY", "CASHFREE", "PAYU"]]` (min_length=1)
- `cod_context: CodCheckoutContext | None` (strict checkout-time allowlist only: `items_count`, `order_value_paise`, `city_tier`, `device`, `is_plus_member`, `coupon_used`, `has_size_based_item`, `fulfilled_by`, `promised_delivery_days`, `sale_event`)

**Response (`EvaluateResponse`):**
- `decision_id: UUID`
- `payment_intent_id: UUID`
- `routing: RoutingDecision | None` (`selected_pg`, `ranked_pgs`, `cusum_tripped_pgs`, `prior_source`)
- `ato_guard: AtoDecision` (`action: Literal["ALLOW", "STEP_UP_RBA", "BLOCK"]`, `risk_score: float | None`, `rule_hits: list[str]`)
  - *Regulatory note:* Domestic UPI/card rails require mandatory dynamic 2FA (RBI April 2026); `STEP_UP_RBA` enforces adaptive challenge *beyond* 2FA—never a 1FA/CVV-only fallback.
- `cod_gatekeeper: CodDecision` (`action: Literal["ALLOW_COD", "FORCE_PREPAID_ONLY", "NOT_APPLICABLE"]`, `rto_probability: float | None`)
- `model_versions: dict[str, str]`
- `degraded_mode_flags: list[str]`
- `latency_ms: float`

### Supporting Endpoints
- **`POST /v1/webhooks/{provider}`** (`provider: Literal["razorpay", "cashfree", "payu"]`): Returns `{"status": "accepted" | "duplicate" | "ignored_stale", "provider_event_id": "..."}` (`200`) or `401` on failed HMAC verification.
- **`GET /healthz`**: Process liveness (`200`).
- **`GET /readyz`**: Checks ONNX sessions loaded + PostgreSQL/Redis reachability (`200` / `503`).

---

## 7. Key Architectural Trade-Offs & Interview Angles

| Decision | Alternative Considered | Why Chosen | Interview Angle |
| :--- | :--- | :--- | :--- |
| **Bucketed Redis `HASH` (1m) for bank SR** | Single rolling `ZSET` per bank | `O(1)` writes, bounded memory, atomic `HINCRBY`, zero `ZREMRANGEBYSCORE` tail latency | Handling high-cardinality sliding windows safely in Redis |
| **TD-only CUSUM circuit breaker** | Total-decline breaker (`BD + TD`) | Prevents customer behavior (wrong PIN, low balance, festival load) from tripping healthy bank rails | Separating infrastructure outages from user-driven business declines |
| **PostgreSQL `UNIQUE` + `state_rank` + Redis `SET NX`** | Redis-only or Kafka-only dedup | Redis absorbs burst retries cheaply; PostgreSQL enforces transactional exactly-once state transitions and blocks stale regressions | At-least-once webhook delivery → idempotent monotonic state machine |
| **In-process ONNX Runtime** | Separate Python/gRPC ML microservice | Saves `5–15ms` network hop + serialization overhead and removes a runtime failure mode on `<35ms` p99 path | Serving tabular GBDTs at low latency without Python GIL/pickle bloat |
| **Integer `amount_paise`** | `float` INR | Eliminates IEEE-754 rounding bugs in thresholds, sums, and audit trails | Financial data modeling precision |
| **HLL for entity fan-out (`graph:*`)** | Exact Redis `SET` of hashes | Caps per-key memory at ~12 KB even under bot floods with ~0.81% standard error | Bounded-memory approximate counting for abuse defense |
| **Explicit `EXCLUDE_FROM_CHECKOUT_INFERENCE`** | Dropping post-order cols ad-hoc in notebooks | Prevents target leakage across offline training and online FastAPI contract by construction | Training/serving skew and temporal leakage prevention |
