"""Adapter Pattern + SRP: Verifies Cashfree signatures and parses HEALTH_ALERT/payment events."""

from __future__ import annotations

import base64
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

_TD_CF_SOURCES: frozenset[str] = frozenset({"SYSTEM", "GATEWAY", "BANK", "NETWORK"})


class CashfreeWebhookAdapter:
    """WebhookParserPort implementation for Cashfree payment events and HEALTH_ALERT notices."""

    def __init__(self, webhook_secret: str) -> None:
        self._secret = webhook_secret.encode("utf-8")

    @property
    def provider(self) -> WebhookProvider:
        """Return canonical provider identifier."""
        return "CASHFREE"

    def verify_signature(self, headers: Mapping[str, str], raw_body: bytes) -> bool:
        """Verify X-Cashfree-Signature base64 HMAC-SHA256 over timestamp + raw bytes."""
        ts = lookup_header(headers, "x-cashfree-timestamp")
        sig = lookup_header(headers, "x-cashfree-signature")
        if not self._secret or not ts or not sig:
            return False
        signed_payload = ts.encode("utf-8") + raw_body
        digest = hmac.new(self._secret, signed_payload, hashlib.sha256).digest()
        expected_b64 = base64.b64encode(digest).decode("ascii")
        return hmac.compare_digest(expected_b64, sig)

    def _resolve_health_status(
        self,
        raw_status: object,
        alert_type: object,
        *,
        window_start_gt_event: bool,
    ) -> DowntimeStatus:
        """Map Cashfree HEALTH_ALERT status and SCHEDULED/UNSCHEDULED type cleanly."""
        status_str = str(raw_status or "").strip().upper()
        if status_str == "RESOLVED":
            return "RESOLVED"
        if status_str == "CANCELLED":
            return "CANCELLED"
        type_str = str(alert_type or "").strip().upper()
        if status_str == "SCHEDULED" or (type_str == "SCHEDULED" and window_start_gt_event):
            return "SCHEDULED"
        return "ACTIVE"

    def _extract_health_events(
        self,
        data: dict[str, object],
        *,
        event_ts: object,
    ) -> tuple[BankDowntimeEvent, ...]:
        """Expand Cashfree HEALTH_ALERT instruments list into canonical BankDowntimeEvents."""
        updated_dt = parse_utc_timestamp(event_ts)
        window_start = parse_utc_timestamp(
            data.get("start_time") or data.get("window_start"), default=updated_dt
        )
        end_raw = data.get("end_time") or data.get("window_end")
        window_end = parse_utc_timestamp(end_raw) if end_raw is not None else None
        status = self._resolve_health_status(
            data.get("status"),
            data.get("type"),
            window_start_gt_event=window_start > updated_dt,
        )
        severity = normalize_downtime_severity(data.get("impact") or data.get("severity"))
        alert_id = str(data.get("alert_id") or data.get("id") or "cf_alert")

        instruments = data.get("instruments")
        parsed_events: list[BankDowntimeEvent] = []
        if isinstance(instruments, list) and instruments:
            for item in instruments:
                if isinstance(item, dict):
                    inst = as_dict(item)
                    method = normalize_payment_rail(
                        inst.get("payment_method") or inst.get("method") or data.get("method")
                    )
                    issuers_raw = inst.get("issuers")
                    issuer_list = (
                        [str(x) for x in issuers_raw]
                        if isinstance(issuers_raw, list) and issuers_raw
                        else [str(inst.get("issuer") or inst.get("bank_code") or "ALL")]
                    )
                else:
                    method = normalize_payment_rail(data.get("payment_method") or "UPI")
                    issuer_list = [str(item)]

                for issuer_code in issuer_list:
                    parsed_events.append(
                        BankDowntimeEvent(
                            provider="CASHFREE",
                            external_downtime_id=alert_id,
                            status=status,
                            severity=severity,
                            payment_method=method,
                            issuer_bank_code=issuer_code.strip().upper(),
                            window_start=window_start,
                            window_end=window_end,
                            provider_updated_at=updated_dt,
                        )
                    )
            return tuple(parsed_events)

        method = normalize_payment_rail(data.get("payment_method") or data.get("method"))
        issuer = str(data.get("issuer_bank_code") or data.get("issuer") or "ALL").strip().upper()
        return (
            BankDowntimeEvent(
                provider="CASHFREE",
                external_downtime_id=alert_id,
                status=status,
                severity=severity,
                payment_method=method,
                issuer_bank_code=issuer,
                window_start=window_start,
                window_end=window_end,
                provider_updated_at=updated_dt,
            ),
        )

    def parse_webhook(self, headers: Mapping[str, str], raw_body: bytes) -> ParsedWebhook:
        """Parse Cashfree webhook bytes into BankDowntimeEvent or WebhookPaymentEvent."""
        body_hash = sha256_hex(raw_body)
        root = decode_json_object(raw_body)
        event_type = str(root.get("type") or root.get("event_type") or "").strip().upper()
        data = as_dict(root.get("data"))
        event_ts = parse_utc_timestamp(root.get("event_time") or data.get("event_time"))
        header_id = lookup_header(headers, "x-cashfree-idempotency-key") or lookup_header(
            headers, "x-webhook-id"
        )

        if event_type == "HEALTH_ALERT":
            events = self._extract_health_events(data, event_ts=event_ts)
            alert_id = events[0].external_downtime_id if events else "cf_alert"
            ev_id = header_id or f"{alert_id}:{int(event_ts.timestamp())}"
            return ParsedWebhook(
                provider="CASHFREE",
                provider_event_id=ev_id,
                event_type=event_type,
                kind="BANK_DOWNTIME",
                payload_sha256=body_hash,
                downtime_events=events,
            )

        if event_type in {
            "PAYMENT_SUCCESS_WEBHOOK",
            "PAYMENT_FAILED_WEBHOOK",
            "PAYMENT_USER_DROPPED_WEBHOOK",
            "REFUND_STATUS_WEBHOOK",
        }:
            order = as_dict(data.get("order"))
            payment = as_dict(data.get("payment"))
            refund = as_dict(data.get("refund"))
            tags = as_dict(order.get("order_tags"))

            ev_id = header_id or str(
                payment.get("cf_payment_id") or refund.get("cf_refund_id") or body_hash[:32]
            )
            intent_id = parse_uuid_or_none(tags.get("payment_intent_id"))
            order_hash_raw = tags.get("order_hash")
            order_hash = str(order_hash_raw) if isinstance(order_hash_raw, str) else None

            method_group = str(payment.get("payment_group") or "upi")
            pm_obj = as_dict(payment.get("payment_method"))
            bank_code = "UNKNOWN"
            for sub in pm_obj.values():
                if isinstance(sub, dict):
                    bank_raw = sub.get("upi_payer_bank") or sub.get("bank_name") or sub.get("bank")
                    if bank_raw:
                        bank_code = str(bank_raw).strip().upper()
                        break

            if event_type == "PAYMENT_SUCCESS_WEBHOOK":
                target_state: CanonicalPaymentState = "CAPTURED"
                outcome: PaymentOutcome | None = "OK"
            elif event_type == "PAYMENT_USER_DROPPED_WEBHOOK":
                target_state = "FAILED_BD"
                outcome = "BD"
            elif event_type == "REFUND_STATUS_WEBHOOK":
                target_state = "REFUNDED"
                outcome = None
            else:
                err_details = as_dict(data.get("error_details"))
                err_source = str(err_details.get("error_source") or "").strip().upper()
                if err_source in _TD_CF_SOURCES:
                    target_state = "FAILED_TD"
                    outcome = "TD"
                else:
                    target_state = "FAILED_BD"
                    outcome = "BD"

            pay_event = WebhookPaymentEvent(
                provider="CASHFREE",
                provider_event_id=ev_id,
                payment_intent_id=intent_id,
                order_hash=order_hash,
                event_type=event_type,
                target_state=target_state,
                outcome=outcome,
                payment_rail=normalize_payment_rail(method_group),
                issuer_bank_code=bank_code,
                provider_event_ts=event_ts,
                payload_sha256=body_hash,
            )
            return ParsedWebhook(
                provider="CASHFREE",
                provider_event_id=ev_id,
                event_type=event_type,
                kind="PAYMENT",
                payload_sha256=body_hash,
                payment_event=pay_event,
            )

        return ParsedWebhook(
            provider="CASHFREE",
            provider_event_id=header_id or body_hash[:32],
            event_type=event_type or "UNKNOWN",
            kind="IGNORED",
            payload_sha256=body_hash,
        )
