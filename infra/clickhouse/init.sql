-- ClickHouse OLAP schema for Live Bank Outage Radar (off synchronous checkout path).

CREATE DATABASE IF NOT EXISTS paymentproject;

CREATE TABLE IF NOT EXISTS paymentproject.payment_radar_events (
    event_ts          DateTime64(3, 'UTC'),
    gateway           LowCardinality(String),
    payment_rail      LowCardinality(String),
    issuer_bank_code  LowCardinality(String),
    event_type        LowCardinality(String),
    canonical_state   LowCardinality(String),
    failure_class     LowCardinality(String),
    ok_count          UInt32,
    bd_count          UInt32,
    td_count          UInt32,
    outbox_id         UInt64
)
ENGINE = MergeTree
ORDER BY (gateway, payment_rail, issuer_bank_code, event_ts, outbox_id);
