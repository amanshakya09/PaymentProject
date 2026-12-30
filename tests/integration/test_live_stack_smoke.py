"""Live Docker Stack Smoke Test: End-to-end Postgres, Redis, ClickHouse, Worker, and API."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from payment_project.config import Settings
from payment_project.dependencies import build_app_container
from payment_project.main import create_app

_LIVE_STACK_ENABLED = os.getenv("PAYMENT_PROJECT_LIVE_STACK") == "1"

pytestmark = [
    pytest.mark.live_stack,
    pytest.mark.skipif(
        not _LIVE_STACK_ENABLED,
        reason=(
            "Live Docker stack disabled "
            "(set PAYMENT_PROJECT_LIVE_STACK=1 after docker compose up --build -d)."
        ),
    ),
]


def _sign_razorpay(secret: str, body: bytes) -> str:
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def _sign_cashfree(secret: str, timestamp: str, body: bytes) -> str:
    msg = timestamp.encode("utf-8") + body
    return base64.b64encode(hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).digest()).decode(
        "ascii"
    )


def _eval_payload(rail: str, issuer_bank_code: str) -> dict[str, object]:
    uid = uuid4().hex[:12]
    payload: dict[str, object] = {
        "merchant_id": "m_live_smoke",
        "idempotency_key": f"smoke_{rail}_{uid}",
        "order_hash": hashlib.sha256(f"ord_{uid}".encode()).hexdigest(),
        "account_hash": hashlib.sha256(f"acc_{uid}".encode()).hexdigest(),
        "device_hash": hashlib.sha256(f"dev_{uid}".encode()).hexdigest(),
        "ip_subnet": "198.51.100.0/24",
        "payment_rail": rail,
        "allow_cod_option": rail == "COD",
        "issuer_bank_code": issuer_bank_code,
        "pincode_prefix": "560",
        "amount_paise": 180_000,
        "currency": "INR",
        "candidate_pgs": ["RAZORPAY", "CASHFREE", "PAYU"],
    }
    if rail == "CARD":
        payload["bin6"] = "411111"
    if rail == "COD":
        payload["cod_context"] = {
            "order_value_paise": 180_000,
            "city_tier": "Tier 1",
            "promised_delivery_days_max": 2,
        }
    return payload


def _wait_for_ready(client: httpx.Client, *, timeout_sec: float = 30.0) -> None:
    deadline = time.monotonic() + timeout_sec
    last_status = 0
    while time.monotonic() < deadline:
        try:
            health = client.get("/healthz")
            ready = client.get("/readyz")
            last_status = ready.status_code
            if health.status_code == 200 and ready.status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    raise AssertionError(
        f"Live API did not become ready within {timeout_sec}s (last={last_status})."
    )


def test_live_docker_stack_end_to_end() -> None:
    """Exercise /v1/evaluate, signed webhooks, worker->ClickHouse, and Redis fallback."""
    base_url = os.getenv("PAYMENT_PROJECT_BASE_URL", "http://localhost:8000")
    rzp_secret = os.getenv("PAYMENT_PROJECT_RAZORPAY_WEBHOOK_SECRET", "dev-razorpay-secret")
    cf_secret = os.getenv("PAYMENT_PROJECT_CASHFREE_WEBHOOK_SECRET", "dev-cashfree-secret")

    with httpx.Client(base_url=base_url, timeout=10.0) as client:
        _wait_for_ready(client)

        # 1. Live POST /v1/evaluate across COD, UPI, and CARD lanes
        cod_resp = client.post("/v1/evaluate", json=_eval_payload("COD", "COD"))
        assert cod_resp.status_code == 200
        assert cod_resp.json()["routing"] is None
        assert cod_resp.json()["cod_gatekeeper"]["action"] in {"ALLOW_COD", "FORCE_PREPAID_ONLY"}

        upi_resp = client.post("/v1/evaluate", json=_eval_payload("UPI", "HDFC"))
        assert upi_resp.status_code == 200
        upi_json = upi_resp.json()
        upi_intent_id = upi_json["payment_intent_id"]
        assert upi_json["ato_guard"] is not None
        assert upi_json["routing"]["selected_pg"] in {"RAZORPAY", "CASHFREE", "PAYU"}

        card_resp = client.post("/v1/evaluate", json=_eval_payload("CARD", "ICICI"))
        assert card_resp.status_code == 200
        card_json = card_resp.json()
        card_intent_id = card_json["payment_intent_id"]
        assert card_json["routing"]["selected_pg"] in {"RAZORPAY", "CASHFREE", "PAYU"}

        # Allow deferred background OLTP persistence of the above intents to commit.
        time.sleep(0.35)

        # 2. Signed Razorpay payment captured + official bank downtime webhook
        now = datetime.now(tz=UTC)
        rzp_pay_body = json.dumps(
            {
                "event": "payment.captured",
                "created_at": int(now.timestamp()),
                "payload": {
                    "payment": {
                        "entity": {
                            "id": f"pay_smoke_{uuid4().hex[:8]}",
                            "order_id": upi_intent_id,
                            "method": "upi",
                            "bank": "HDFC",
                            "status": "captured",
                            "notes": {"payment_intent_id": upi_intent_id},
                        }
                    }
                },
            }
        ).encode("utf-8")
        rzp_pay = client.post(
            "/v1/webhooks/razorpay",
            content=rzp_pay_body,
            headers={
                "x-razorpay-signature": _sign_razorpay(rzp_secret, rzp_pay_body),
                "x-razorpay-event-id": f"evt_rzp_pay_{uuid4().hex[:8]}",
            },
        )
        assert rzp_pay.status_code == 200
        assert rzp_pay.json()["status"] == "accepted"

        rzp_dt_body = json.dumps(
            {
                "event": "payment.downtime.started",
                "created_at": int(now.timestamp()),
                "payload": {
                    "downtime": {
                        "entity": {
                            "id": f"down_smoke_{uuid4().hex[:8]}",
                            "status": "started",
                            "severity": "HIGH",
                            "method": "upi",
                            "instrument": {"bank": "KOTAK"},
                            "begin": int((now - timedelta(minutes=1)).timestamp()),
                            "end": int((now + timedelta(minutes=10)).timestamp()),
                            "updated_at": int(now.timestamp()),
                        }
                    }
                },
            }
        ).encode("utf-8")
        rzp_dt = client.post(
            "/v1/webhooks/razorpay",
            content=rzp_dt_body,
            headers={
                "x-razorpay-signature": _sign_razorpay(rzp_secret, rzp_dt_body),
                "x-razorpay-event-id": f"evt_rzp_dt_{uuid4().hex[:8]}",
            },
        )
        assert rzp_dt.status_code == 200
        assert rzp_dt.json()["downtime_events_applied"] == 1

        # Verify KOTAK UPI now trips/quarantines RAZORPAY in /v1/evaluate
        kotak_eval = client.post("/v1/evaluate", json=_eval_payload("UPI", "KOTAK"))
        assert kotak_eval.status_code == 200
        assert "RAZORPAY" in kotak_eval.json()["routing"]["cusum_tripped_pgs"]

        # 3. Signed Cashfree payment technical-decline + HEALTH_ALERT webhook
        cf_ts = str(int(now.timestamp()))
        cf_pay_body = json.dumps(
            {
                "type": "PAYMENT_FAILED_WEBHOOK",
                "event_time": now.isoformat(),
                "data": {
                    "order": {
                        "order_id": card_intent_id,
                        "order_tags": {"payment_intent_id": card_intent_id},
                    },
                    "payment": {
                        "cf_payment_id": f"cf_pay_{uuid4().hex[:8]}",
                        "payment_status": "FAILED",
                        "payment_group": "credit_card",
                        "bank_name": "ICICI",
                        "error_details": {
                            "error_reason": "BANK_GATEWAY_TIMEOUT",
                            "error_code": "GATEWAY_TIMEOUT",
                        },
                    },
                },
            }
        ).encode("utf-8")
        cf_pay = client.post(
            "/v1/webhooks/cashfree",
            content=cf_pay_body,
            headers={
                "x-cashfree-timestamp": cf_ts,
                "x-cashfree-signature": _sign_cashfree(cf_secret, cf_ts, cf_pay_body),
            },
        )
        assert cf_pay.status_code == 200
        assert cf_pay.json()["status"] == "accepted"

        cf_dt_body = json.dumps(
            {
                "type": "HEALTH_ALERT",
                "event_time": now.isoformat(),
                "data": {
                    "alert_id": f"cf_down_{uuid4().hex[:8]}",
                    "status": "OPEN",
                    "type": "UNSCHEDULED",
                    "impact": "HIGH",
                    "payment_method": "UPI",
                    "instruments": ["SBI"],
                    "start_time": (now - timedelta(minutes=1)).isoformat(),
                    "end_time": (now + timedelta(minutes=10)).isoformat(),
                },
            }
        ).encode("utf-8")
        cf_dt = client.post(
            "/v1/webhooks/cashfree",
            content=cf_dt_body,
            headers={
                "x-cashfree-timestamp": cf_ts,
                "x-cashfree-signature": _sign_cashfree(cf_secret, cf_ts, cf_dt_body),
            },
        )
        assert cf_dt.status_code == 200
        assert cf_dt.json()["downtime_events_applied"] == 1

        sbi_eval = client.post("/v1/evaluate", json=_eval_payload("UPI", "SBI"))
        assert sbi_eval.status_code == 200
        assert "CASHFREE" in sbi_eval.json()["routing"]["cusum_tripped_pgs"]

        # 4. Poll ClickHouse-backed /v1/radar/banks until outbox-worker flushes telemetry
        deadline = time.monotonic() + 12.0
        radar_corridors: list[dict[str, object]] = []
        while time.monotonic() < deadline:
            radar_resp = client.get("/v1/radar/banks?lookback_minutes=60&limit=50")
            assert radar_resp.status_code == 200
            radar_corridors = list(radar_resp.json()["corridors"])
            if any(
                c.get("issuer_bank_code") in {"HDFC", "ICICI"}
                and int(str(c.get("total_count", 0))) >= 1
                for c in radar_corridors
            ):
                break
            time.sleep(0.3)

        assert any(
            c.get("issuer_bank_code") in {"HDFC", "ICICI"}
            and int(str(c.get("total_count", 0))) >= 1
            for c in radar_corridors
        )

    # 5. Graceful Redis unreachable fallback (<15ms socket -> 200 OK, degraded=True)
    pg_dsn = os.getenv(
        "PAYMENT_PROJECT_POSTGRES_DSN",
        "postgresql://payment:payment_dev_pass@localhost:5432/paymentproject",
    )
    degraded_cfg = Settings(
        postgres_dsn=pg_dsn,
        redis_url="redis://127.0.0.1:16399/0",
        redis_timeout_ms=10,
        clickhouse_host="",
    )
    container = build_app_container(degraded_cfg)
    try:
        with TestClient(create_app(container_override=container)) as degraded_client:
            deg_resp = degraded_client.post("/v1/evaluate", json=_eval_payload("UPI", "SBI"))
            assert deg_resp.status_code == 200
            deg_json = deg_resp.json()
            assert deg_json["degraded"] is True
            assert "redis_sr_fallback" in deg_json["degraded_mode_flags"]
    finally:
        container.close()
