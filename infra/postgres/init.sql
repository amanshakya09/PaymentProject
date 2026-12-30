-- Canonical non-custodial OLTP schema for PaymentProject (Phase 4).

CREATE TABLE IF NOT EXISTS payment_intents (
    payment_intent_id    UUID PRIMARY KEY,
    merchant_id          VARCHAR(64) NOT NULL,
    idempotency_key      VARCHAR(128) NOT NULL,
    order_hash           CHAR(64) NOT NULL,
    account_hash         CHAR(64) NOT NULL,
    device_hash          CHAR(64),
    ip_subnet            CIDR,
    payment_rail         VARCHAR(24) NOT NULL,
    bin6                 CHAR(6),
    issuer_bank_code     VARCHAR(16) NOT NULL,
    pincode_prefix       CHAR(3),
    amount_paise         BIGINT NOT NULL CHECK (amount_paise >= 0),
    currency             CHAR(3) NOT NULL DEFAULT 'INR',
    selected_pg          VARCHAR(24),
    canonical_state      VARCHAR(32) NOT NULL,
    state_rank           SMALLINT NOT NULL DEFAULT 10,
    last_event_at        TIMESTAMPTZ,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (merchant_id, idempotency_key)
);

CREATE TABLE IF NOT EXISTS routing_decisions (
    decision_id          UUID PRIMARY KEY,
    payment_intent_id    UUID NOT NULL REFERENCES payment_intents(payment_intent_id),
    selected_pg          VARCHAR(24),
    candidate_pgs        TEXT[] NOT NULL,
    pillar1_scores       JSONB NOT NULL,
    pillar2_decision     VARCHAR(24) NOT NULL,
    pillar2_score        DOUBLE PRECISION,
    pillar2_rule_hits    TEXT[] NOT NULL DEFAULT '{}',
    pillar3_decision     VARCHAR(24) NOT NULL,
    pillar3_score        DOUBLE PRECISION,
    shadow_v2_scores     JSONB,
    degraded_mode_flags  TEXT[] NOT NULL DEFAULT '{}',
    model_versions       JSONB NOT NULL,
    latency_ms           DOUBLE PRECISION NOT NULL,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS webhook_events (
    id                   BIGSERIAL PRIMARY KEY,
    provider             VARCHAR(24) NOT NULL,
    provider_event_id    VARCHAR(128) NOT NULL,
    payment_intent_id    UUID REFERENCES payment_intents(payment_intent_id),
    event_type           VARCHAR(64) NOT NULL,
    failure_class        VARCHAR(8),
    payload_sha256       CHAR(64) NOT NULL,
    sig_verified         BOOLEAN NOT NULL,
    processing_status    VARCHAR(32) NOT NULL,
    provider_event_ts    TIMESTAMPTZ,
    received_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    processed_at         TIMESTAMPTZ,
    UNIQUE (provider, provider_event_id)
);

CREATE TABLE IF NOT EXISTS delayed_labels (
    label_id             BIGSERIAL PRIMARY KEY,
    payment_intent_id    UUID REFERENCES payment_intents(payment_intent_id),
    order_hash           CHAR(64) NOT NULL,
    label_domain         VARCHAR(24) NOT NULL,
    label_value          VARCHAR(32) NOT NULL,
    event_time           TIMESTAMPTZ NOT NULL,
    ingested_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    source               VARCHAR(32) NOT NULL
);

CREATE TABLE IF NOT EXISTS bank_downtime_events (
    provider             VARCHAR(24) NOT NULL,
    external_downtime_id VARCHAR(128) NOT NULL,
    status               VARCHAR(16) NOT NULL,
    severity             VARCHAR(16) NOT NULL,
    payment_method       VARCHAR(24) NOT NULL,
    issuer_bank_code     VARCHAR(16) NOT NULL,
    window_start         TIMESTAMPTZ NOT NULL,
    window_end           TIMESTAMPTZ,
    provider_updated_at  TIMESTAMPTZ NOT NULL,
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (provider, external_downtime_id, payment_method, issuer_bank_code)
);

CREATE TABLE IF NOT EXISTS domain_outbox_events (
    outbox_id            BIGSERIAL PRIMARY KEY,
    aggregate_type       VARCHAR(32) NOT NULL,
    aggregate_id         VARCHAR(128) NOT NULL,
    event_type           VARCHAR(64) NOT NULL,
    payload              JSONB NOT NULL,
    status               VARCHAR(24) NOT NULL DEFAULT 'PENDING',
    retry_count          INT NOT NULL DEFAULT 0,
    last_error           TEXT,
    available_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    relayed_at           TIMESTAMPTZ,
    dead_lettered_at     TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_pi_account_created ON payment_intents (account_hash, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_wh_intent ON webhook_events (payment_intent_id, received_at DESC);
CREATE INDEX IF NOT EXISTS idx_labels_order_time ON delayed_labels (order_hash, event_time DESC);
CREATE INDEX IF NOT EXISTS idx_downtime_lookup ON bank_downtime_events (payment_method, issuer_bank_code, status);
CREATE INDEX IF NOT EXISTS idx_outbox_pending ON domain_outbox_events (available_at, outbox_id) WHERE status = 'PENDING';
