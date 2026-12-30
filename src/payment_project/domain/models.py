"""Immutable Value Objects (DDD + SRP): Canonical payment, routing, fraud, and downtime types."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

PaymentGateway = Literal["RAZORPAY", "CASHFREE", "PAYU"]
PaymentRail = Literal["UPI", "CARD", "NETBANKING"]
PaymentOutcome = Literal["OK", "BD", "TD"]
BreakerStatus = Literal["CLOSED", "OPEN", "HALF_OPEN"]
AtoPolicyAction = Literal["ALLOW", "STEP_UP_RBA", "BLOCK"]
CodPolicyAction = Literal["ALLOW_COD", "FORCE_PREPAID_ONLY", "NOT_APPLICABLE"]
PaySimTxType = Literal["TRANSFER", "CASH_OUT", "PAYMENT", "CASH_IN", "DEBIT"]
DowntimeStatus = Literal["SCHEDULED", "ACTIVE", "RESOLVED", "CANCELLED"]
DowntimeSeverity = Literal["HIGH", "MEDIUM", "LOW"]
WebhookProvider = Literal["RAZORPAY", "CASHFREE", "PAYU"]
EvalPaymentRail = Literal["UPI", "CARD", "NETBANKING", "COD"]
CanonicalPaymentState = Literal[
    "CREATED",
    "ROUTED",
    "PENDING_2FA",
    "AUTHORIZED",
    "FAILED_BD",
    "FAILED_TD",
    "EXPIRED",
    "CAPTURED",
    "REFUNDED",
    "CHARGEBACK_OPEN",
    "CHARGEBACK_WON",
    "CHARGEBACK_LOST",
]
WebhookProcessingStatus = Literal[
    "RECEIVED",
    "PROCESSED",
    "IGNORED_STALE",
    "IGNORED_EVENT",
    "QUARANTINED_INVALID_SIG",
    "FAILED_RETRYABLE",
]
FailureRescueStrategy = Literal[
    "PRE_OTP_SILENT_FALLBACK",
    "POST_OTP_ONE_TAP_RETRY",
    "TIMEOUT_VERIFY_BEFORE_RETRY",
    "BD_USER_PROMPT",
    "NO_RECOVERY_TERMINAL",
]


@dataclass(frozen=True, slots=True)
class BetaPrior:
    """Calibrated Beta(alpha_0, beta_0) technical-reliability prior and baseline TD rate."""

    alpha_0: float
    beta_0: float
    baseline_td_rate: float
    baseline_approved_rate: float
    source: str


@dataclass(frozen=True, slots=True)
class BankDowntimeEvent:
    """Immutable domain event representing a Razorpay or Cashfree issuer downtime notice."""

    provider: Literal["RAZORPAY", "CASHFREE"]
    external_downtime_id: str
    status: DowntimeStatus
    severity: DowntimeSeverity
    payment_method: str
    issuer_bank_code: str
    window_start: datetime
    window_end: datetime | None
    provider_updated_at: datetime


class CusumConfig(BaseModel):
    """Tuning parameters for the TD-only CUSUM circuit breaker."""

    model_config = ConfigDict(frozen=True)

    slack: float = Field(default=0.04, gt=0.0, lt=0.5)
    threshold_h: float = Field(default=3.5, gt=0.0)
    cooldown_seconds: float = Field(default=60.0, ge=0.0)
    half_open_successes_to_close: int = Field(default=3, ge=1)
    half_open_probe_prob: float = Field(default=0.05, ge=0.0, le=1.0)


class CusumState(BaseModel):
    """Serializable per-(PG, rail, bank) CUSUM breaker state matching Redis hash fields."""

    model_config = ConfigDict(frozen=True)

    mu_0: float = Field(ge=0.0, le=1.0)
    s_pos: float = Field(default=0.0, ge=0.0)
    tripped: bool = False
    cooldown_until: float = Field(default=0.0, ge=0.0)
    half_open_ok_streak: int = Field(default=0, ge=0)


class RoutingContext(BaseModel):
    """Non-custodial checkout routing context passed into Pillar 1."""

    model_config = ConfigDict(frozen=True)

    payment_rail: PaymentRail
    issuer_bank_code: str = Field(min_length=1, max_length=32)
    amount_paise: int = Field(ge=0)
    candidate_pgs: tuple[PaymentGateway, ...] = Field(min_length=1)
    pincode_prefix: str | None = Field(default=None, pattern=r"^\d{3}$")


class PgStatsSnapshot(BaseModel):
    """Live sliding-window gateway counters and CUSUM state for one (PG, rail, bank) corridor."""

    model_config = ConfigDict(frozen=True)

    pg: PaymentGateway
    live_ok: int = Field(default=0, ge=0)
    live_bd: int = Field(default=0, ge=0)
    live_td: int = Field(default=0, ge=0)
    cusum: CusumState
    degraded: bool = False


class PgScoreDetail(BaseModel):
    """Audit detail for a single candidate PG during routing selection."""

    model_config = ConfigDict(frozen=True)

    pg: PaymentGateway
    alpha: float
    beta: float
    mean_tech_sr: float
    sampled_score: float
    breaker_state: BreakerStatus
    cusum_s_pos: float
    eligible: bool


class RoutingDecision(BaseModel):
    """Pillar 1 routing output with ranked fallbacks and breaker diagnostics."""

    model_config = ConfigDict(frozen=True)

    selected_pg: PaymentGateway
    ranked_pgs: tuple[PaymentGateway, ...]
    cusum_tripped_pgs: tuple[PaymentGateway, ...]
    half_open_probed_pg: PaymentGateway | None = None
    all_pgs_tripped_fallback: bool = False
    degraded: bool = False
    prior_source: str
    pg_details: tuple[PgScoreDetail, ...]


class RouterConfig(BaseModel):
    """Configuration for Contextual Thompson Sampling & live-window blending."""

    model_config = ConfigDict(frozen=True)

    live_window_cap: float = Field(default=500.0, gt=0.0)
    high_ticket_paise: int = Field(default=5_000_000, ge=0)
    high_ticket_td_penalty: float = Field(default=0.02, ge=0.0, le=0.5)
    cusum: CusumConfig = Field(default_factory=CusumConfig)


class AtoRuleConfig(BaseModel):
    """Thresholds for Layer 1 deterministic Redis velocity & entity-link guardrails."""

    model_config = ConfigDict(frozen=True)

    device_tx_10m_rba: int = Field(default=5, ge=1)
    device_tx_10m_block: int = Field(default=10, ge=1)
    device_unique_accts_24h_rba: int = Field(default=3, ge=1)
    device_unique_accts_24h_block: int = Field(default=5, ge=1)
    ip_subnet_tx_10m_rba: int = Field(default=15, ge=1)
    acct_unique_dests_1h_rba: int = Field(default=4, ge=1)
    acct_unique_dests_1h_block: int = Field(default=8, ge=1)
    acct_tx_1h_rba: int = Field(default=6, ge=1)
    degraded_high_amount_paise: int = Field(default=2_000_000, ge=0)


class AtoVelocitySignals(BaseModel):
    """Non-custodial transaction & Redis sliding-window signals for one UPI evaluation."""

    model_config = ConfigDict(frozen=True)

    hour_of_day: int = Field(ge=0, le=23)
    tx_type: PaySimTxType = "TRANSFER"
    amount_inr: float = Field(ge=0.0)
    orig_tx_cnt_1h: int = Field(default=0, ge=0)
    orig_tx_cnt_6h: int = Field(default=0, ge=0)
    orig_tx_cnt_24h: int = Field(default=0, ge=0)
    orig_amt_sum_1h: float = Field(default=0.0, ge=0.0)
    orig_amt_sum_24h: float = Field(default=0.0, ge=0.0)
    orig_amt_to_mean_ratio_24h: float | None = Field(default=None, ge=0.0)
    orig_unique_dest_24h: int = Field(default=0, ge=0)
    orig_sec_since_prev_tx: int | None = Field(default=None, ge=0)
    dest_tx_cnt_24h: int = Field(default=0, ge=0)
    dest_tx_cnt_all: int = Field(default=0, ge=0)
    dest_amt_sum_24h: float = Field(default=0.0, ge=0.0)
    dest_unique_orig_24h: int = Field(default=0, ge=0)
    dest_cashout_ratio_6h: float | None = Field(default=None, ge=0.0, le=1.0)
    dest_sec_since_prev_tx: int | None = Field(default=None, ge=0)

    # Layer 1 online Redis device/IP/fan-out signals (never fabricated from PaySim).
    device_tx_cnt_10m: int = Field(default=0, ge=0)
    device_unique_accts_24h: int = Field(default=0, ge=0)
    ip_subnet_tx_10m: int = Field(default=0, ge=0)
    acct_unique_dests_1h: int = Field(default=0, ge=0)


class AtoDecision(BaseModel):
    """Pillar 2 output combining deterministic Layer 1 rules and Layer 2 ONNX risk score."""

    model_config = ConfigDict(frozen=True)

    action: AtoPolicyAction
    risk_score: float | None
    rule_hits: tuple[str, ...]
    model_version: str
    degraded: bool = False


class AtoModelMetadata(BaseModel):
    """Calibration and schema contract metadata saved alongside the ONNX model."""

    model_config = ConfigDict(frozen=True)

    model_version: str
    feature_names: tuple[str, ...]
    block_threshold: float = Field(ge=0.0, le=1.0)
    step_up_threshold: float = Field(ge=0.0, le=1.0)


class FraudEvalMetrics(BaseModel):
    """Imbalanced binary-classification evaluation summary anchored at strict FPR."""

    model_config = ConfigDict(frozen=True)

    total_rows: int
    positive_rows: int
    negative_rows: int
    positive_rate_pct: float
    pr_auc: float
    roc_auc: float
    brier_score: float
    target_fpr: float
    calibrated_threshold: float
    actual_fpr: float
    recall_at_target_fpr: float
    precision_at_target_fpr: float
    tp: int
    fp: int
    fn: int
    tn: int


class CodRuleConfig(BaseModel):
    """Thresholds for Layer 1 deterministic COD refusal guardrails and fallback."""

    model_config = ConfigDict(frozen=True)

    repeat_rto_min_cod_orders: int = Field(default=2, ge=1)
    repeat_rto_rate_threshold: float = Field(default=0.50, ge=0.0, le=1.0)
    extreme_cancel_min_orders: int = Field(default=3, ge=1)
    extreme_cancel_rate_threshold: float = Field(default=0.70, ge=0.0, le=1.0)
    degraded_high_value_inr: float = Field(default=10_000.0, ge=0.0)
    degraded_slow_delivery_days: int = Field(default=4, ge=1)


class CodCheckoutSignals(BaseModel):
    """Non-custodial checkout-allowlist & lagged-history signals for one COD evaluation."""

    model_config = ConfigDict(frozen=True)

    order_hour: int = Field(ge=0, le=23)
    is_weekend: bool = False
    account_tenure_days: int = Field(default=0, ge=0)
    is_plus_member: bool = False
    coupon_used: bool = False
    coupon_discount: float = Field(default=0.0, ge=0.0)
    shipping_fee: float = Field(default=0.0, ge=0.0)
    cod_fee: float = Field(default=0.0, ge=0.0)
    items_count: int = Field(default=1, ge=1)
    order_value: float = Field(ge=0.0)
    amount_paid: float = Field(ge=0.0)
    unique_categories: int = Field(default=1, ge=1)
    has_size_based_item: bool = False
    min_product_rating: float = Field(default=4.0, ge=0.0, le=5.0)
    avg_seller_rating: float = Field(default=4.0, ge=0.0, le=5.0)
    has_seller_fulfilled_item: bool = False
    promised_delivery_days_max: int = Field(default=3, ge=0)
    city_tier: str = "Tier 1"
    region: str = "South"
    device: str = "Android App"
    fulfilled_by_mode: str = "Marketplace Warehouse"
    courier_partner_mode: str = "Courier A"
    primary_category: str = "Mobiles"
    sale_event: str | None = None

    # Strictly lagged point-in-time historical signals (< current checkout timestamp).
    cust_prior_orders_cnt: int = Field(default=0, ge=0)
    cust_prior_cod_orders_cnt: int = Field(default=0, ge=0)
    cust_prior_prepaid_share: float | None = Field(default=None, ge=0.0, le=1.0)
    cust_prior_rto_rate_90d: float | None = Field(default=None, ge=0.0, le=1.0)
    cust_prior_return_rate_90d: float | None = Field(default=None, ge=0.0, le=1.0)
    cust_prior_cancel_rate_90d: float | None = Field(default=None, ge=0.0, le=1.0)
    cust_prior_late_delivery_rate_90d: float | None = Field(default=None, ge=0.0, le=1.0)
    city_tier_prior_rto_rate_90d: float | None = Field(default=None, ge=0.0, le=1.0)
    category_prior_rto_rate_90d: float | None = Field(default=None, ge=0.0, le=1.0)


class CodDecision(BaseModel):
    """Pillar 3 COD gatekeeper decision combining deterministic rules and ONNX risk score."""

    model_config = ConfigDict(frozen=True)

    action: CodPolicyAction
    rto_probability: float | None
    rule_hits: tuple[str, ...]
    model_version: str
    degraded: bool = False


class CodModelMetadata(BaseModel):
    """Calibration and schema contract metadata saved alongside the COD ONNX model."""

    model_config = ConfigDict(frozen=True)

    model_version: str
    feature_names: tuple[str, ...]
    force_prepaid_threshold: float = Field(ge=0.0, le=1.0)


@dataclass(frozen=True, slots=True)
class RescueRecommendation:
    """Actionable failure-rescue path respecting RBI dynamic 2FA single-use OTP/PIN rules."""

    strategy: FailureRescueStrategy
    switch_pg: bool
    verify_first: bool
    require_fresh_2fa: bool
    update_cusum: bool
    user_message: str


@dataclass(frozen=True, slots=True)
class PaymentTransitionResult:
    """Deterministic outcome of attempting a canonical payment state transition."""

    applied: bool
    previous_state: CanonicalPaymentState
    new_state: CanonicalPaymentState
    new_rank: int
    status: Literal["APPLIED", "IGNORED_STALE", "NO_OP_DUPLICATE"]
    reason: str


@dataclass(frozen=True, slots=True)
class PaymentIntentRecord:
    """Canonical non-custodial OLTP payment intent snapshot."""

    payment_intent_id: UUID
    merchant_id: str
    idempotency_key: str
    order_hash: str
    account_hash: str
    payment_rail: EvalPaymentRail
    issuer_bank_code: str
    amount_paise: int
    selected_pg: PaymentGateway | None
    canonical_state: CanonicalPaymentState
    state_rank: int
    last_event_at: datetime | None


@dataclass(frozen=True, slots=True)
class WebhookPaymentEvent:
    """Canonical normalized PG payment lifecycle webhook event."""

    provider: WebhookProvider
    provider_event_id: str
    payment_intent_id: UUID | None
    order_hash: str | None
    event_type: str
    target_state: CanonicalPaymentState
    outcome: PaymentOutcome | None
    payment_rail: PaymentRail
    issuer_bank_code: str
    provider_event_ts: datetime
    payload_sha256: str


@dataclass(frozen=True, slots=True)
class ParsedWebhook:
    """Tagged union wrapper returned by provider webhook parser adapters."""

    provider: WebhookProvider
    provider_event_id: str
    event_type: str
    kind: Literal["PAYMENT", "BANK_DOWNTIME", "IGNORED"]
    payload_sha256: str
    payment_event: WebhookPaymentEvent | None = None
    downtime_events: tuple[BankDowntimeEvent, ...] = ()


@dataclass(frozen=True, slots=True)
class WebhookIngestionResult:
    """Idempotent webhook ingestion summary returned to API routes."""

    status: Literal[
        "accepted",
        "duplicate",
        "ignored_stale",
        "ignored_event",
        "invalid_signature",
    ]
    provider_event_id: str
    applied_state: CanonicalPaymentState | None = None
    downtime_events_applied: int = 0
    rescue: RescueRecommendation | None = None


class CheckoutEvaluationCommand(BaseModel):
    """Non-custodial orchestration command passed from API schemas into EvaluatePaymentUseCase."""

    model_config = ConfigDict(frozen=True)

    merchant_id: str = Field(min_length=1, max_length=64)
    idempotency_key: str = Field(min_length=1, max_length=128)
    order_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    account_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    device_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    ip_subnet: str | None = None
    payment_rail: EvalPaymentRail
    allow_cod_option: bool = False
    bin6: str | None = Field(default=None, pattern=r"^\d{6}$")
    issuer_bank_code: str = Field(min_length=1, max_length=32)
    pincode_prefix: str | None = Field(default=None, pattern=r"^\d{3}$")
    amount_paise: int = Field(ge=0)
    candidate_pgs: tuple[PaymentGateway, ...] = Field(min_length=1)
    ato_signals: AtoVelocitySignals | None = None
    cod_signals: CodCheckoutSignals | None = None


class CheckoutEvaluationResult(BaseModel):
    """Unified 3-pillar synchronous evaluation response produced by EvaluatePaymentUseCase."""

    model_config = ConfigDict(frozen=True)

    decision_id: UUID
    payment_intent_id: UUID
    routing: RoutingDecision | None
    ato_guard: AtoDecision | None
    cod_gatekeeper: CodDecision
    model_versions: dict[str, str]
    degraded_mode_flags: tuple[str, ...]
    latency_ms: float = Field(ge=0.0)


@dataclass(frozen=True, slots=True)
class OutboxEventRecord:
    """Transactional outbox record awaiting or after asynchronous OLAP relay."""

    outbox_id: int
    aggregate_type: str
    aggregate_id: str
    event_type: str
    payload: dict[str, object]
    retry_count: int
    last_error: str | None = None
    dead_lettered_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class BankRadarRow:
    """Aggregated OK/BD/TD breakdown for one (gateway, rail, issuer) corridor."""

    gateway: str
    payment_rail: str
    issuer_bank_code: str
    ok_count: int
    bd_count: int
    td_count: int
    total_count: int
    td_rate: float
    bd_rate: float
