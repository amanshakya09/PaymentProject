"""One-command traffic & outage simulator populating GET /radar via live API & webhooks."""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
import time
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx


def _sign_razorpay(secret: str, body: bytes) -> str:
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def _sign_cashfree(secret: str, timestamp: str, body: bytes) -> str:
    msg = timestamp.encode("utf-8") + body
    return base64.b64encode(hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).digest()).decode(
        "ascii"
    )


def _send_eval(
    client: httpx.Client,
    *,
    rail: str,
    bank: str,
    tag: str,
    candidate_pgs: list[str] | None = None,
) -> tuple[str, str | None]:
    uid = f"{tag}_{uuid4().hex[:8]}"
    payload: dict[str, object] = {
        "merchant_id": "m_demo_d2c",
        "idempotency_key": f"demo_{uid}",
        "order_hash": hashlib.sha256(f"ord_{uid}".encode()).hexdigest(),
        "account_hash": hashlib.sha256(f"acc_{uid}".encode()).hexdigest(),
        "device_hash": hashlib.sha256(f"dev_{uid}".encode()).hexdigest(),
        "ip_subnet": "198.51.100.0/24",
        "payment_rail": rail,
        "allow_cod_option": rail == "COD",
        "issuer_bank_code": bank,
        "pincode_prefix": "560",
        "amount_paise": 240_000,
        "currency": "INR",
        "candidate_pgs": candidate_pgs or ["RAZORPAY", "CASHFREE", "PAYU"],
    }
    if rail == "CARD":
        payload["bin6"] = "411111"
    if rail == "COD":
        payload["cod_context"] = {
            "order_value_paise": 240_000,
            "city_tier": "Tier 1",
            "promised_delivery_days_max": 2,
        }
    resp = client.post("/v1/evaluate", json=payload)
    resp.raise_for_status()
    data = resp.json()
    routing = data.get("routing") or {}
    return str(data["payment_intent_id"]), routing.get("selected_pg")


def _send_rzp_payment(
    client: httpx.Client,
    secret: str,
    intent_id: str,
    *,
    event: str,
    bank: str,
    rail: str,
    error_code: str = "",
) -> None:
    now = datetime.now(tz=UTC)
    entity: dict[str, object] = {
        "id": f"pay_{uuid4().hex[:10]}",
        "order_id": intent_id,
        "method": rail.lower(),
        "bank": bank,
        "status": "captured" if event == "payment.captured" else "failed",
        "notes": {"payment_intent_id": intent_id},
    }
    if error_code:
        entity["error_code"] = error_code
        entity["error_reason"] = error_code
        entity["error_source"] = "customer" if error_code == "BAD_REQUEST_ERROR" else "bank"
    body = json.dumps(
        {
            "event": event,
            "created_at": int(now.timestamp()),
            "payload": {"payment": {"entity": entity}},
        }
    ).encode("utf-8")
    resp = client.post(
        "/v1/webhooks/razorpay",
        content=body,
        headers={
            "x-razorpay-signature": _sign_razorpay(secret, body),
            "x-razorpay-event-id": f"evt_demo_{uuid4().hex[:10]}",
        },
    )
    resp.raise_for_status()


def _send_cf_payment(
    client: httpx.Client,
    secret: str,
    intent_id: str,
    *,
    failed: bool,
    bank: str,
    error_reason: str = "",
) -> None:
    now = datetime.now(tz=UTC)
    ts = str(int(now.timestamp()))
    payment: dict[str, object] = {
        "cf_payment_id": f"cf_{uuid4().hex[:10]}",
        "payment_status": "FAILED" if failed else "SUCCESS",
        "payment_group": "upi",
        "bank_name": bank,
    }
    if error_reason:
        payment["error_details"] = {"error_reason": error_reason, "error_code": error_reason}
    body = json.dumps(
        {
            "type": "PAYMENT_FAILED_WEBHOOK" if failed else "PAYMENT_SUCCESS_WEBHOOK",
            "event_time": now.isoformat(),
            "data": {
                "order": {"order_id": intent_id, "order_tags": {"payment_intent_id": intent_id}},
                "payment": payment,
            },
        }
    ).encode("utf-8")
    resp = client.post(
        "/v1/webhooks/cashfree",
        content=body,
        headers={
            "x-cashfree-timestamp": ts,
            "x-cashfree-signature": _sign_cashfree(secret, ts, body),
        },
    )
    resp.raise_for_status()


def main() -> None:
    """Seed realistic healthy, BD-surge, and TD-outage traffic onto the live Docker stack."""
    parser = argparse.ArgumentParser(description="Light up /radar UI in one command.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    args = parser.parse_args()

    rzp_secret = os.getenv("PAYMENT_PROJECT_RAZORPAY_WEBHOOK_SECRET", "dev-razorpay-secret")
    cf_secret = os.getenv("PAYMENT_PROJECT_CASHFREE_WEBHOOK_SECRET", "dev-cashfree-secret")

    with httpx.Client(base_url=args.base_url, timeout=10.0) as client:
        health = client.get("/healthz")
        health.raise_for_status()

        # 1. Healthy baseline traffic (HDFC UPI + ICICI CARD + COD)
        healthy_intents: list[tuple[str, str]] = []
        for i in range(6):
            pid, _ = _send_eval(
                client, rail="UPI", bank="HDFC", tag=f"ok_upi_{i}", candidate_pgs=["RAZORPAY"]
            )
            healthy_intents.append((pid, "RAZORPAY"))
        for i in range(4):
            pid, _ = _send_eval(
                client, rail="CARD", bank="ICICI", tag=f"ok_card_{i}", candidate_pgs=["CASHFREE"]
            )
            healthy_intents.append((pid, "CASHFREE"))
        _send_eval(client, rail="COD", bank="COD", tag="cod_demo")

        # 2. Customer Business Decline (BD) surge on NSDL UPI (should NOT trip CUSUM!)
        bd_intents: list[str] = []
        for i in range(5):
            pid, _ = _send_eval(
                client, rail="UPI", bank="NSDL", tag=f"bd_nsdl_{i}", candidate_pgs=["RAZORPAY"]
            )
            bd_intents.append(pid)

        # 3. Technical Decline (TD) outage on SBI UPI (Razorpay) -> Radar RED Alert
        td_intents: list[str] = []
        for i in range(5):
            pid, _ = _send_eval(
                client, rail="UPI", bank="SBI", tag=f"td_sbi_{i}", candidate_pgs=["RAZORPAY"]
            )
            td_intents.append(pid)

        # Wait briefly so background OLTP audit commits all created intents before webhooks arrive.
        time.sleep(0.5)

        for pid, pg in healthy_intents:
            if pg == "RAZORPAY":
                _send_rzp_payment(
                    client, rzp_secret, pid, event="payment.captured", bank="HDFC", rail="UPI"
                )
            else:
                _send_cf_payment(client, cf_secret, pid, failed=False, bank="ICICI")

        for pid in bd_intents:
            _send_rzp_payment(
                client,
                rzp_secret,
                pid,
                event="payment.failed",
                bank="NSDL",
                rail="UPI",
                error_code="BAD_REQUEST_ERROR",
            )

        for pid in td_intents:
            _send_rzp_payment(
                client,
                rzp_secret,
                pid,
                event="payment.failed",
                bank="SBI",
                rail="UPI",
                error_code="GATEWAY_TIMEOUT",
            )

        # Official Razorpay bank downtime webhook for KOTAK UPI
        now = datetime.now(tz=UTC)
        dt_body = json.dumps(
            {
                "event": "payment.downtime.started",
                "created_at": int(now.timestamp()),
                "payload": {
                    "downtime": {
                        "entity": {
                            "id": f"down_demo_{uuid4().hex[:8]}",
                            "status": "started",
                            "severity": "HIGH",
                            "method": "upi",
                            "instrument": {"bank": "KOTAK"},
                            "begin": int((now - timedelta(minutes=1)).timestamp()),
                            "end": int((now + timedelta(minutes=15)).timestamp()),
                            "updated_at": int(now.timestamp()),
                        }
                    }
                },
            }
        ).encode("utf-8")
        client.post(
            "/v1/webhooks/razorpay",
            content=dt_body,
            headers={
                "x-razorpay-signature": _sign_razorpay(rzp_secret, dt_body),
                "x-razorpay-event-id": f"evt_dt_{uuid4().hex[:8]}",
            },
        ).raise_for_status()

        # Poll Radar endpoint until outbox-worker flushes into ClickHouse
        for _ in range(25):
            radar = client.get("/v1/radar/banks?lookback_minutes=60&limit=20").json()
            if radar.get("corridors"):
                time.sleep(0.5)
                radar = client.get("/v1/radar/banks?lookback_minutes=60&limit=20").json()
                break
            time.sleep(0.3)

        print("Demo telemetry ingested into ClickHouse Radar:")
        for row in radar.get("corridors", []):
            print(
                f"  {row['gateway']:8s} | {row['payment_rail']:4s} | "
                f"{row['issuer_bank_code']:5s} | OK={row['ok_count']} "
                f"BD={row['bd_count']} TD={row['td_count']} (td_rate={row['td_rate']:.1%})"
            )
        print(f"\nOpen Live Bank Outage Radar UI: {args.base_url}/radar")


if __name__ == "__main__":
    main()
