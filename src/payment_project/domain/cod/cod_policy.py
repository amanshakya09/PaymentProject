"""Strategy + DIP + SRP: Pillar 3 COD/RTO gatekeeper combining refusal rules and CodScorerPort."""

from __future__ import annotations

import math

import numpy as np
from numpy.typing import NDArray

from payment_project.domain.models import (
    CodCheckoutSignals,
    CodDecision,
    CodPolicyAction,
    CodRuleConfig,
)
from payment_project.domain.ports.inference import CodScorerPort

CITY_TIER_CODES: dict[str, float] = {
    "tier 1": 1.0,
    "tier 2": 2.0,
    "tier 3": 3.0,
}

REGION_CODES: dict[str, float] = {
    "south": 0.0,
    "west": 1.0,
    "central": 2.0,
    "north": 3.0,
    "east": 4.0,
    "north-east": 5.0,
}

DEVICE_CODES: dict[str, float] = {
    "ios app": 0.0,
    "mobile web": 1.0,
    "android app": 2.0,
    "desktop": 3.0,
}

FULFILLED_BY_CODES: dict[str, float] = {
    "marketplace warehouse": 0.0,
    "seller": 1.0,
}

COURIER_PARTNER_CODES: dict[str, float] = {
    "courier a": 0.0,
    "courier b": 1.0,
    "courier c": 2.0,
    "in-house logistics": 3.0,
}

PRIMARY_CATEGORY_CODES: dict[str, float] = {
    "appliances": 0.0,
    "beauty & personal care": 1.0,
    "books": 2.0,
    "electronics": 3.0,
    "electronics accessories": 4.0,
    "fashion - men": 5.0,
    "fashion - women": 6.0,
    "footwear": 7.0,
    "grocery": 8.0,
    "home & kitchen": 9.0,
    "mobiles": 10.0,
    "sports & fitness": 11.0,
    "toys & baby": 12.0,
}

SALE_EVENT_CODES: dict[str, float] = {
    "end of season sale": 1.0,
    "diwali sale": 2.0,
    "festive mega sale": 3.0,
    "independence day sale": 4.0,
    "republic day sale": 5.0,
}

# Exact feature contract shared between offline LightGBM training and ONNX serving.
COD_MODEL_FEATURES: tuple[str, ...] = (
    "order_hour",
    "is_weekend",
    "account_tenure_days",
    "is_plus_member",
    "coupon_used",
    "coupon_discount",
    "shipping_fee",
    "cod_fee",
    "items_count",
    "order_value",
    "log1p_order_value",
    "amount_paid",
    "discount_share",
    "unique_categories",
    "has_size_based_item",
    "min_product_rating",
    "avg_seller_rating",
    "has_seller_fulfilled_item",
    "promised_delivery_days_max",
    "city_tier_code",
    "region_code",
    "device_code",
    "fulfilled_by_code",
    "courier_partner_code",
    "primary_category_code",
    "sale_event_code",
    "cust_prior_orders_cnt",
    "cust_prior_cod_orders_cnt",
    "cust_prior_prepaid_share",
    "cust_prior_rto_rate_90d",
    "cust_prior_return_rate_90d",
    "cust_prior_cancel_rate_90d",
    "cust_prior_late_delivery_rate_90d",
    "city_tier_prior_rto_rate_90d",
    "category_prior_rto_rate_90d",
)


def encode_category_code(
    mapping: dict[str, float],
    raw_value: str | None,
    *,
    none_value: float = -1.0,
    unknown_value: float = -1.0,
) -> float:
    """Map raw string labels canonically to fixed numeric codes shared by train and serve."""
    if raw_value is None:
        return none_value
    normalized = " ".join(raw_value.split()).strip().lower()
    if not normalized:
        return none_value
    return mapping.get(normalized, unknown_value)


def cod_signals_to_feature_vector(signals: CodCheckoutSignals) -> NDArray[np.float32]:
    """Convert checkout-allowlist & lagged-history signals into a (1, 35) float32 tensor."""
    nan = float("nan")
    order_val = float(signals.order_value)
    values: list[float] = [
        float(signals.order_hour),
        1.0 if signals.is_weekend else 0.0,
        float(signals.account_tenure_days),
        1.0 if signals.is_plus_member else 0.0,
        1.0 if signals.coupon_used else 0.0,
        float(signals.coupon_discount),
        float(signals.shipping_fee),
        float(signals.cod_fee),
        float(signals.items_count),
        order_val,
        math.log1p(max(order_val, 0.0)),
        float(signals.amount_paid),
        float(signals.coupon_discount) / max(order_val, 1.0),
        float(signals.unique_categories),
        1.0 if signals.has_size_based_item else 0.0,
        float(signals.min_product_rating),
        float(signals.avg_seller_rating),
        1.0 if signals.has_seller_fulfilled_item else 0.0,
        float(signals.promised_delivery_days_max),
        encode_category_code(CITY_TIER_CODES, signals.city_tier),
        encode_category_code(REGION_CODES, signals.region),
        encode_category_code(DEVICE_CODES, signals.device),
        encode_category_code(FULFILLED_BY_CODES, signals.fulfilled_by_mode),
        encode_category_code(COURIER_PARTNER_CODES, signals.courier_partner_mode),
        encode_category_code(PRIMARY_CATEGORY_CODES, signals.primary_category),
        encode_category_code(
            SALE_EVENT_CODES, signals.sale_event, none_value=0.0, unknown_value=-1.0
        ),
        float(signals.cust_prior_orders_cnt),
        float(signals.cust_prior_cod_orders_cnt),
        (
            nan
            if signals.cust_prior_prepaid_share is None
            else float(signals.cust_prior_prepaid_share)
        ),
        nan if signals.cust_prior_rto_rate_90d is None else float(signals.cust_prior_rto_rate_90d),
        (
            nan
            if signals.cust_prior_return_rate_90d is None
            else float(signals.cust_prior_return_rate_90d)
        ),
        (
            nan
            if signals.cust_prior_cancel_rate_90d is None
            else float(signals.cust_prior_cancel_rate_90d)
        ),
        (
            nan
            if signals.cust_prior_late_delivery_rate_90d is None
            else float(signals.cust_prior_late_delivery_rate_90d)
        ),
        (
            nan
            if signals.city_tier_prior_rto_rate_90d is None
            else float(signals.city_tier_prior_rto_rate_90d)
        ),
        (
            nan
            if signals.category_prior_rto_rate_90d is None
            else float(signals.category_prior_rto_rate_90d)
        ),
    ]
    return np.asarray([values], dtype=np.float32)


class CodGatekeeper:
    """Two-layer Pillar 3 COD/RTO gatekeeper combining refusal history rules and CodScorerPort."""

    def __init__(
        self,
        scorer: CodScorerPort | None = None,
        *,
        rule_config: CodRuleConfig | None = None,
    ) -> None:
        self._scorer = scorer
        self._rules = rule_config or CodRuleConfig()

    def _evaluate_rules(self, signals: CodCheckoutSignals) -> tuple[bool, tuple[str, ...]]:
        """Evaluate deterministic prior-refusal and pre-shipment cancellation guardrails."""
        hits: list[str] = []
        hard_force_prepaid = False

        if (
            signals.cust_prior_cod_orders_cnt >= self._rules.repeat_rto_min_cod_orders
            and signals.cust_prior_rto_rate_90d is not None
            and signals.cust_prior_rto_rate_90d >= self._rules.repeat_rto_rate_threshold
        ):
            hits.append("REPEAT_RTO_HISTORY_FORCE_PREPAID")
            hard_force_prepaid = True

        if (
            signals.cust_prior_orders_cnt >= self._rules.extreme_cancel_min_orders
            and signals.cust_prior_cancel_rate_90d is not None
            and signals.cust_prior_cancel_rate_90d >= self._rules.extreme_cancel_rate_threshold
        ):
            hits.append("EXTREME_CANCEL_HISTORY_FORCE_PREPAID")
            hard_force_prepaid = True

        return hard_force_prepaid, tuple(hits)

    def evaluate(
        self,
        signals: CodCheckoutSignals,
        *,
        cod_requested: bool = True,
    ) -> CodDecision:
        """Return ALLOW_COD, FORCE_PREPAID_ONLY, or NOT_APPLICABLE (when COD is omitted)."""
        if not cod_requested:
            return CodDecision(
                action="NOT_APPLICABLE",
                rto_probability=None,
                rule_hits=(),
                model_version="not_requested",
                degraded=False,
            )

        hard_force, hits = self._evaluate_rules(signals)
        rto_prob: float | None = None
        degraded = False
        model_version = "rules_only_degraded"
        model_force = False

        if self._scorer is not None:
            model_version = self._scorer.metadata.model_version
            try:
                raw_prob = self._scorer.predict_one(signals)
                rto_prob = round(raw_prob, 6)
                if raw_prob >= self._scorer.metadata.force_prepaid_threshold:
                    model_force = True
            except Exception:
                degraded = True
        else:
            degraded = True

        if hard_force or model_force:
            action: CodPolicyAction = "FORCE_PREPAID_ONLY"
        elif (
            degraded
            and encode_category_code(CITY_TIER_CODES, signals.city_tier) == 3.0
            and signals.promised_delivery_days_max >= self._rules.degraded_slow_delivery_days
            and signals.order_value >= self._rules.degraded_high_value_inr
        ):
            action = "FORCE_PREPAID_ONLY"
            hits = (*hits, "DEGRADED_TIER3_SLOW_HIGH_VALUE_FORCE_PREPAID")
        else:
            action = "ALLOW_COD"

        return CodDecision(
            action=action,
            rto_probability=rto_prob,
            rule_hits=hits,
            model_version=model_version,
            degraded=degraded,
        )
