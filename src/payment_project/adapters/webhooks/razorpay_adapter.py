"""Adapter Pattern + SRP: Verifies Razorpay HMAC signatures and parses payment/downtime events."""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Mapping

from payment_project.adapters.webhooks._common import (
    as_dict,
    decode_json_object,
    lookup_header,
    normalize_downtime_severity,
    normalize_payment_rail,
    parse_utc_timestamp,
    parse_uuid_or_none,
    sha256_hex,
)
from payment_project.domain.models import (
    BankDowntimeEvent,
    CanonicalPaymentState,
    DowntimeStatus,
    ParsedWebhook,
    PaymentOutcome,
    WebhookPaymentEvent,
    WebhookProvider,
)

_TD_ERROR_SOURCES: frozenset[str] = frozenset({"bank", "gateway", "network", "internal"})
_PAYMENT_EVENT_STATES: dict[str, tuple[CanonicalPaymentState, PaymentOutcome | None]] = {
    "payment.authorized": ("AUTHORIZED", None),
    "payment.captured": ("CAPTURED", "OK"),
    "refund.processed": ("REFUNDED", None),
    "payment.dispute.created": ("CHARGEBACK_OPEN", None),
    "payment.dispute.won": ("CHARGEBACK_WON", None),
    "payment.dispute.lost": ("CHARGEBACK_LOST", None),
}
_DOWNTIME_EVENT_STATUS: dict[str, DowntimeStatus] = {
    "payment.downtime.scheduled": "SCHEDULED",
    "payment.downtime.started": "ACTIVE",
    "payment.downtime.resolved": "RESOLVED",
    "payment.downtime.cancelled": "CANCELLED",
}


class RazorpayWebhookAdapter:
    """WebhookParserPort implementation for Razorpay payments and payment.downtime.* alerts."""

    def __init__(self, webhook_secret: str) -> None:
        self._secret = webhook_secret.encode("utf-8")

    @property
    def provider(self) -> WebhookProvider:
        """Return canonical provider identifier."""
        return "RAZORPAY"

    def verify_signature(self, headers: Mapping[str, str], raw_body: bytes) -> bool:
        """Verify X-Razorpay-Signature HMAC-SHA256 digest over exact raw bytes."""
        sig = lookup_header(headers, "x-razorpay-signature")
        if not self._secret or not sig:
            return False
        expected = hmac.new(self._secret, raw_body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, sig.lower())

    def _resolve_downtime_status(self, event_type: str, entity_status: object) -> DowntimeStatus:
        """Map Razorpay downtime event suffix and entity status cleanly."""
        if event_type in _DOWNTIME_EVENT_STATUS:
            return _DOWNTIME_EVENT_STATUS[event_type]
        raw = str(entity_status or "").strip().lower()
        if raw in {"started", "active"}:
            return "ACTIVE"
        if raw == "resolved":
            return "RESOLVED"
        if raw == "cancelled":
            return "CANCELLED"
        return "SCHEDULED"

    def parse_webhook(self, headers: Mapping[str, str], raw_body: bytes) -> ParsedWebhook:
        """Parse Razorpay webhook bytes into canonical BankDowntimeEvent or WebhookPaymentEvent."""
        body_hash = sha256_hex(raw_body)
        root = decode_json_object(raw_body)
        event_type = str(root.get("event") or "").strip().lower()
        payload = as_dict(root.get("payload"))
        root_ts = parse_utc_timestamp(root.get("created_at"))

        header_event_id = lookup_header(headers, "x-razorpay-event-id")

        if event_type.startswith("payment.downtime."):
            dt_entity = as_dict(as_dict(payload.get("downtime")).get("entity"))
            downtime_id = str(dt_entity.get("id") or header_event_id or body_hash[:24])
            event_id = header_event_id or f"{downtime_id}:{event_type}"
            instrument = as_dict(dt_entity.get("instrument"))
            issuer = (
                instrument.get("bank")
                or instrument.get("issuer")
                or dt_entity.get("issuer")
                or "ALL"
            )
            begin_ts = parse_utc_timestamp(dt_entity.get("begin"), default=root_ts)
            end_raw = dt_entity.get("end")
            end_ts = parse_utc_timestamp(end_raw) if end_raw is not None else None
            updated_ts = parse_utc_timestamp(
                dt_entity.get("updated_at") or dt_entity.get("created_at"),
                default=root_ts,
            )
            dt_event = BankDowntimeEvent(
                provider="RAZORPAY",
                external_downtime_id=downtime_id,
                status=self._resolve_downtime_status(event_type, dt_entity.get("status")),
                severity=normalize_downtime_severity(dt_entity.get("severity")),
                payment_method=normalize_payment_rail(dt_entity.get("method")),
                issuer_bank_code=str(issuer).strip().upper(),
                window_start=begin_ts,
                window_end=end_ts,
                provider_updated_at=updated_ts,
            )
            return ParsedWebhook(
                provider="RAZORPAY",
                provider_event_id=event_id,
                event_type=event_type,
                kind="BANK_DOWNTIME",
                payload_sha256=body_hash,
                downtime_events=(dt_event,),
            )

        if event_type in _PAYMENT_EVENT_STATES or event_type == "payment.failed":
            pay_entity = as_dict(as_dict(payload.get("payment")).get("entity"))
            ref_entity = as_dict(as_dict(payload.get("refund")).get("entity"))
            disp_entity = as_dict(as_dict(payload.get("dispute")).get("entity"))
            entity = pay_entity or ref_entity or disp_entity
            notes = as_dict(entity.get("notes"))

            event_id = header_event_id or str(entity.get("id") or body_hash[:32])
            intent_id = parse_uuid_or_none(
                notes.get("payment_intent_id") or entity.get("payment_intent_id")
            )
            order_hash_raw = notes.get("order_hash")
            order_hash = str(order_hash_raw) if isinstance(order_hash_raw, str) else None

            if event_type == "payment.failed":
                err_source = str(entity.get("error_source") or "").strip().lower()
                err_reason = str(entity.get("error_reason") or "").strip().lower()
                if err_source in _TD_ERROR_SOURCES or "timeout" in err_reason:
                    target_state: CanonicalPaymentState = "FAILED_TD"
                    outcome: PaymentOutcome | None = "TD"
                else:
                    target_state = "FAILED_BD"
                    outcome = "BD"
            else:
                target_state, outcome = _PAYMENT_EVENT_STATES[event_type]

            event_ts = parse_utc_timestamp(entity.get("created_at"), default=root_ts)
            pay_event = WebhookPaymentEvent(
                provider="RAZORPAY",
                provider_event_id=event_id,
                payment_intent_id=intent_id,
                order_hash=order_hash,
                event_type=event_type,
                target_state=target_state,
                outcome=outcome,
                payment_rail=normalize_payment_rail(entity.get("method")),
                issuer_bank_code=str(entity.get("bank") or "UNKNOWN").strip().upper(),
                provider_event_ts=event_ts,
                payload_sha256=body_hash,
            )
            return ParsedWebhook(
                provider="RAZORPAY",
                provider_event_id=event_id,
                event_type=event_type,
                kind="PAYMENT",
                payload_sha256=body_hash,
                payment_event=pay_event,
            )

        return ParsedWebhook(
            provider="RAZORPAY",
            provider_event_id=header_event_id or body_hash[:32],
            event_type=event_type or "unknown",
            kind="IGNORED",
            payload_sha256=body_hash,
        )
