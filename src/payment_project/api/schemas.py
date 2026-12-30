"""API Schemas (Boundary Validation + SRP): Non-custodial Pydantic v2 DTOs rejecting raw PII."""

from __future__ import annotations

import re
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from payment_project.domain.models import (
    AtoDecision,
    AtoPolicyAction,
    AtoVelocitySignals,
    BankRadarRow,
    CheckoutEvaluationCommand,
    CheckoutEvaluationResult,
    CodCheckoutSignals,
    CodDecision,
    CodPolicyAction,
    EvalPaymentRail,
    PaymentGateway,
    PaySimTxType,
    RoutingDecision,
)

_PAN_PATTERN = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")
_SHA256_HEX_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_SAFE_SHA256_HASH_KEYS: frozenset[str] = frozenset({"order_hash", "account_hash", "device_hash"})
_FORBIDDEN_CUSTODIAL_KEYS: frozenset[str] = frozenset(
    {
        "pan",
        "card_pan",
        "card_number",
        "cvv",
        "cvv2",
        "cvc",
        "upi_pin",
        "mpin",
        "pin",
        "otp",
    }
)


def _scan_non_custodial_value(value: object, *, key_lower: str | None = None) -> None:
    """Recursively block raw PAN digit sequences and forbidden secret keys at ingress."""
    if isinstance(value, dict):
        for k, v in value.items():
            k_norm = str(k).strip().lower()
            if k_norm in _FORBIDDEN_CUSTODIAL_KEYS:
                raise ValueError(f"Non-custodial boundary violation: field '{k}' is forbidden.")
            _scan_non_custodial_value(v, key_lower=k_norm)
    elif isinstance(value, list):
        for item in value:
            _scan_non_custodial_value(item)
    elif isinstance(value, str):
        if key_lower in _SAFE_SHA256_HASH_KEYS and _SHA256_HEX_PATTERN.fullmatch(value):
            return
        if _PAN_PATTERN.search(value):
            raise ValueError("Non-custodial boundary violation: PAN-like digit sequence rejected.")


class NonCustodialModel(BaseModel):
    """Base API schema enforcing extra='forbid' and recursive non-custodial validation."""

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="before")
    @classmethod
    def _reject_custodial_secrets(cls, data: object) -> object:
        if isinstance(data, dict):
            _scan_non_custodial_value(data)
        return data


class AtoSignalsRequest(NonCustodialModel):
    """Optional online Redis velocity & graph signals mapped into AtoVelocitySignals."""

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
    device_tx_cnt_10m: int = Field(default=0, ge=0)
    device_unique_accts_24h: int = Field(default=0, ge=0)
    ip_subnet_tx_10m: int = Field(default=0, ge=0)
    acct_unique_dests_1h: int = Field(default=0, ge=0)

    def to_domain(self) -> AtoVelocitySignals:
        """Convert validated HTTP payload to domain AtoVelocitySignals."""
        return AtoVelocitySignals(**self.model_dump())


class CodCheckoutContextRequest(NonCustodialModel):
    """Strict checkout-time COD allowlist mapped into CodCheckoutSignals."""

    order_hour: int = Field(default=14, ge=0, le=23)
    is_weekend: bool = False
    account_tenure_days: int = Field(default=0, ge=0)
    is_plus_member: bool = False
    coupon_used: bool = False
    coupon_discount_paise: int = Field(default=0, ge=0)
    shipping_fee_paise: int = Field(default=0, ge=0)
    cod_fee_paise: int = Field(default=0, ge=0)
    items_count: int = Field(default=1, ge=1)
    order_value_paise: int = Field(ge=0)
    amount_paid_paise: int | None = Field(default=None, ge=0)
    unique_categories: int = Field(default=1, ge=1)
    has_size_based_item: bool = False
    min_product_rating: float = Field(default=4.0, ge=0.0, le=5.0)
    avg_seller_rating: float = Field(default=4.0, ge=0.0, le=5.0)
    fulfilled_by_mode: str = "Marketplace Warehouse"
    has_seller_fulfilled_item: bool = False
    promised_delivery_days_max: int = Field(default=3, ge=0)
    courier_partner_mode: str = "Courier A"
    city_tier: str = "Tier 1"
    region: str = "South"
    device: str = "Android App"
    primary_category: str = "Mobiles"
    sale_event: str | None = None
    cust_prior_orders_cnt: int = Field(default=0, ge=0)
    cust_prior_cod_orders_cnt: int = Field(default=0, ge=0)
    cust_prior_prepaid_share: float | None = Field(default=None, ge=0.0, le=1.0)
    cust_prior_rto_rate_90d: float | None = Field(default=None, ge=0.0, le=1.0)
    cust_prior_return_rate_90d: float | None = Field(default=None, ge=0.0, le=1.0)
    cust_prior_cancel_rate_90d: float | None = Field(default=None, ge=0.0, le=1.0)
    cust_prior_late_delivery_rate_90d: float | None = Field(default=None, ge=0.0, le=1.0)
    city_tier_prior_rto_rate_90d: float | None = Field(default=None, ge=0.0, le=1.0)
    category_prior_rto_rate_90d: float | None = Field(default=None, ge=0.0, le=1.0)

    def to_domain(self) -> CodCheckoutSignals:
        """Convert validated HTTP COD context into pure domain CodCheckoutSignals."""
        paid_paise = (
            self.amount_paid_paise if self.amount_paid_paise is not None else self.order_value_paise
        )
        return CodCheckoutSignals(
            order_hour=self.order_hour,
            is_weekend=self.is_weekend,
            account_tenure_days=self.account_tenure_days,
            is_plus_member=self.is_plus_member,
            coupon_used=self.coupon_used,
            coupon_discount=self.coupon_discount_paise / 100.0,
            shipping_fee=self.shipping_fee_paise / 100.0,
            cod_fee=self.cod_fee_paise / 100.0,
            items_count=self.items_count,
            order_value=self.order_value_paise / 100.0,
            amount_paid=paid_paise / 100.0,
            unique_categories=self.unique_categories,
            has_size_based_item=self.has_size_based_item,
            min_product_rating=self.min_product_rating,
            avg_seller_rating=self.avg_seller_rating,
            has_seller_fulfilled_item=self.has_seller_fulfilled_item,
            promised_delivery_days_max=self.promised_delivery_days_max,
            city_tier=self.city_tier,
            region=self.region,
            device=self.device,
            fulfilled_by_mode=self.fulfilled_by_mode,
            courier_partner_mode=self.courier_partner_mode,
            primary_category=self.primary_category,
            sale_event=self.sale_event,
            cust_prior_orders_cnt=self.cust_prior_orders_cnt,
            cust_prior_cod_orders_cnt=self.cust_prior_cod_orders_cnt,
            cust_prior_prepaid_share=self.cust_prior_prepaid_share,
            cust_prior_rto_rate_90d=self.cust_prior_rto_rate_90d,
            cust_prior_return_rate_90d=self.cust_prior_return_rate_90d,
            cust_prior_cancel_rate_90d=self.cust_prior_cancel_rate_90d,
            cust_prior_late_delivery_rate_90d=self.cust_prior_late_delivery_rate_90d,
            city_tier_prior_rto_rate_90d=self.city_tier_prior_rto_rate_90d,
            category_prior_rto_rate_90d=self.category_prior_rto_rate_90d,
        )


class EvaluateRequest(NonCustodialModel):
    """Unified POST /v1/evaluate request enforcing integer paise & non-custodial hashes."""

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
    pincode_prefix: str = Field(pattern=r"^\d{3}$")
    amount_paise: int = Field(ge=0)
    currency: Literal["INR"] = "INR"
    candidate_pgs: list[PaymentGateway] = Field(min_length=1)
    ato_signals: AtoSignalsRequest | None = None
    cod_context: CodCheckoutContextRequest | None = None

    def to_command(self) -> CheckoutEvaluationCommand:
        """Map API DTO to pure domain CheckoutEvaluationCommand."""
        return CheckoutEvaluationCommand(
            merchant_id=self.merchant_id,
            idempotency_key=self.idempotency_key,
            order_hash=self.order_hash,
            account_hash=self.account_hash,
            device_hash=self.device_hash,
            ip_subnet=self.ip_subnet,
            payment_rail=self.payment_rail,
            allow_cod_option=self.allow_cod_option,
            bin6=self.bin6,
            issuer_bank_code=self.issuer_bank_code,
            pincode_prefix=self.pincode_prefix,
            amount_paise=self.amount_paise,
            candidate_pgs=tuple(self.candidate_pgs),
            ato_signals=self.ato_signals.to_domain() if self.ato_signals is not None else None,
            cod_signals=self.cod_context.to_domain() if self.cod_context is not None else None,
        )


class RoutingResponse(BaseModel):
    """Pillar 1 routing telemetry embedded inside EvaluateResponse."""

    selected_pg: PaymentGateway
    ranked_pgs: list[PaymentGateway]
    cusum_tripped_pgs: list[PaymentGateway]
    prior_source: str

    @classmethod
    def from_domain(cls, decision: RoutingDecision) -> RoutingResponse:
        return cls(
            selected_pg=decision.selected_pg,
            ranked_pgs=list(decision.ranked_pgs),
            cusum_tripped_pgs=list(decision.cusum_tripped_pgs),
            prior_source=decision.prior_source,
        )


class AtoDecisionResponse(BaseModel):
    """Pillar 2 UPI ATO decision embedded inside EvaluateResponse."""

    action: AtoPolicyAction
    risk_score: float | None
    rule_hits: list[str]
    degraded: bool

    @classmethod
    def from_domain(cls, dec: AtoDecision) -> AtoDecisionResponse:
        return cls(
            action=dec.action,
            risk_score=dec.risk_score,
            rule_hits=list(dec.rule_hits),
            degraded=dec.degraded,
        )


class CodDecisionResponse(BaseModel):
    """Pillar 3 COD/RTO gatekeeper decision embedded inside EvaluateResponse."""

    action: CodPolicyAction
    rto_probability: float | None
    rule_hits: list[str]
    degraded: bool

    @classmethod
    def from_domain(cls, dec: CodDecision) -> CodDecisionResponse:
        return cls(
            action=dec.action,
            rto_probability=dec.rto_probability,
            rule_hits=list(dec.rule_hits),
            degraded=dec.degraded,
        )


class EvaluateResponse(BaseModel):
    """Unified POST /v1/evaluate response contract."""

    decision_id: UUID
    payment_intent_id: UUID
    routing: RoutingResponse | None
    ato_guard: AtoDecisionResponse | None
    cod_gatekeeper: CodDecisionResponse
    model_versions: dict[str, str]
    degraded: bool = False
    degraded_mode_flags: list[str]
    latency_ms: float

    @classmethod
    def from_domain(cls, res: CheckoutEvaluationResult) -> EvaluateResponse:
        return cls(
            decision_id=res.decision_id,
            payment_intent_id=res.payment_intent_id,
            routing=RoutingResponse.from_domain(res.routing) if res.routing is not None else None,
            ato_guard=(
                AtoDecisionResponse.from_domain(res.ato_guard)
                if res.ato_guard is not None
                else None
            ),
            cod_gatekeeper=CodDecisionResponse.from_domain(res.cod_gatekeeper),
            model_versions=dict(res.model_versions),
            degraded=bool(res.degraded_mode_flags),
            degraded_mode_flags=list(res.degraded_mode_flags),
            latency_ms=res.latency_ms,
        )


class RescueRecommendationResponse(BaseModel):
    """Actionable failure rescue guidance returned on non-stale failed payment webhooks."""

    strategy: str
    switch_pg: bool
    verify_first: bool
    require_fresh_2fa: bool
    user_message: str


class WebhookResponse(BaseModel):
    """Idempotent POST /v1/webhooks/{provider} response contract."""

    status: Literal["accepted", "duplicate", "ignored_stale", "ignored_event"]
    provider_event_id: str
    applied_state: str | None = None
    downtime_events_applied: int = 0
    rescue: RescueRecommendationResponse | None = None


class RadarBankItem(BaseModel):
    """One corridor slice returned by Live Bank Outage Radar."""

    gateway: str
    payment_rail: str
    issuer_bank_code: str
    ok_count: int
    bd_count: int
    td_count: int
    total_count: int
    td_rate: float
    bd_rate: float

    @classmethod
    def from_domain(cls, row: BankRadarRow) -> RadarBankItem:
        return cls(
            gateway=row.gateway,
            payment_rail=row.payment_rail,
            issuer_bank_code=row.issuer_bank_code,
            ok_count=row.ok_count,
            bd_count=row.bd_count,
            td_count=row.td_count,
            total_count=row.total_count,
            td_rate=row.td_rate,
            bd_rate=row.bd_rate,
        )


class RadarSummaryResponse(BaseModel):
    """ClickHouse-backed Live Bank Outage Radar payload."""

    lookback_minutes: int
    corridors: list[RadarBankItem]


class HealthResponse(BaseModel):
    """Liveness response for /healthz."""

    status: Literal["ok"] = "ok"


class ReadyResponse(BaseModel):
    """Readiness probe reporting ONNX, Redis, and PostgreSQL state."""

    status: Literal["ready", "degraded"]
    ato_onnx_loaded: bool
    cod_onnx_loaded: bool
    redis_ok: bool
    postgres_ok: bool
