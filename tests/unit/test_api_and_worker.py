"""FastAPI HTTP route, non-custodial Pydantic schema, readiness, and Outbox worker tests."""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from payment_project.adapters.cache import RedisFeatureStore
from payment_project.adapters.db import (
    ClickHouseTelemetryRepo,
    PostgresPaymentRepository,
    PostgresReadRepository,
)
from payment_project.adapters.webhooks import CashfreeWebhookAdapter, RazorpayWebhookAdapter
from payment_project.application import (
    EvaluatePaymentUseCase,
    IngestWebhookUseCase,
    OutboxRelayService,
)
from payment_project.config import Settings
from payment_project.dependencies import AppContainer, build_app_container
from payment_project.domain.cod import CodGatekeeper
from payment_project.domain.fraud import AtoGuard
from payment_project.domain.models import BankDowntimeEvent, BetaPrior
from payment_project.domain.routing import NpciPriorStore, SmartGatewayRouter
from payment_project.main import create_app
from tests.fakes import (
    FakeAtoScorer,
    FakeClickHouseClient,
    FakeCodScorer,
    FakeRedisClient,
    FakeSqlPool,
)


def _sign_rzp(secret: str, body: bytes) -> str:
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def _base_eval_payload(rail: str = "UPI") -> dict[str, object]:
    payload: dict[str, object] = {
        "merchant_id": "m_india_01",
        "idempotency_key": f"idem_{rail}",
        "order_hash": "a" * 64,
        "account_hash": "b" * 64,
        "device_hash": "c" * 64,
        "ip_subnet": "203.0.113.0/24",
        "payment_rail": rail,
        "allow_cod_option": rail == "COD",
        "issuer_bank_code": "SBI" if rail != "COD" else "COD",
        "pincode_prefix": "560",
        "amount_paise": 250_000,
        "currency": "INR",
        "candidate_pgs": ["RAZORPAY", "CASHFREE", "PAYU"],
    }
    if rail == "COD":
        payload["cod_context"] = {
            "order_value_paise": 250_000,
            "city_tier": "Tier 1",
            "promised_delivery_days_max": 2,
        }
    return payload


def _make_test_container(
    *,
    redis_up: bool = True,
    pg_up: bool = True,
    ch_up: bool = True,
) -> tuple[AppContainer, FakeSqlPool, FakeClickHouseClient]:
    prior = BetaPrior(99.0, 1.0, 0.01, 0.90, "test_npci")
    priors = NpciPriorStore({"state bank of india": prior}, ecosystem_default=prior)
    redis_client = FakeRedisClient(simulate_timeout=not redis_up)
    redis_store = RedisFeatureStore(redis_client)
    sql_pool = FakeSqlPool(fail_connection=not pg_up)
    pg_repo = PostgresPaymentRepository(sql_pool)
    ch_client = FakeClickHouseClient(fail_writes=not ch_up)
    ch_repo = ClickHouseTelemetryRepo(ch_client)

    router = SmartGatewayRouter(priors, redis_store, downtime_store=redis_store, seed=42)
    ato_guard = AtoGuard(FakeAtoScorer())
    cod_gatekeeper = CodGatekeeper(FakeCodScorer())
    eval_uc = EvaluatePaymentUseCase(router, ato_guard, cod_gatekeeper, persistence=pg_repo)
    webhook_ucs = {
        "razorpay": IngestWebhookUseCase(
            RazorpayWebhookAdapter("rzp-secret"),
            pg_repo,
            redis_store,
            redis_store,
            priors,
            dedup_cache=redis_store,
        ),
        "cashfree": IngestWebhookUseCase(
            CashfreeWebhookAdapter("cf-secret"),
            pg_repo,
            redis_store,
            redis_store,
            priors,
            dedup_cache=redis_store,
        ),
    }
    container = AppContainer(
        settings=Settings(
            razorpay_webhook_secret="rzp-secret",
            cashfree_webhook_secret="cf-secret",
        ),
        prior_store=priors,
        ato_onnx_loaded=True,
        cod_onnx_loaded=True,
        evaluate_use_case=eval_uc,
        webhook_use_cases=webhook_ucs,
        telemetry_reader=ch_repo,
        redis_ping=redis_store.ping,
        postgres_ping=pg_repo.ping,
    )
    return container, sql_pool, ch_client


def test_non_custodial_pan_and_cvv_rejected_with_422() -> None:
    """Reject raw card PANs, CVVs, UPI PINs, OTPs, and unexpected fields at ingress."""
    container, _, _ = _make_test_container()
    with TestClient(create_app(container_override=container)) as client:
        # 1. Extra forbidden secret key ('cvv')
        bad_cvv = _base_eval_payload("CARD")
        bad_cvv["cvv"] = "123"
        assert client.post("/v1/evaluate", json=bad_cvv).status_code == 422

        # 2. Raw 16-digit PAN inside any string value (including hyphenated PAN)
        bad_pan = _base_eval_payload("CARD")
        bad_pan["merchant_id"] = "4111-1111-1111-1111"
        r_pan = client.post("/v1/evaluate", json=bad_pan)
        assert r_pan.status_code == 422

        # 3. Valid 6-digit BIN + 64-char SHA-256 hex digest with >=13 numeric digits pass cleanly
        ok_card = _base_eval_payload("CARD")
        ok_card["bin6"] = "411111"
        ok_card["order_hash"] = "0" * 16 + "a" * 48
        r_ok = client.post("/v1/evaluate", json=ok_card)
        assert r_ok.status_code == 200
        assert r_ok.json()["routing"]["selected_pg"] in {"RAZORPAY", "CASHFREE", "PAYU"}


def test_api_evaluate_webhooks_outbox_radar_and_health_end_to_end() -> None:
    """Test /v1/evaluate -> /v1/webhooks/razorpay -> /v1/evaluate -> outbox -> /v1/radar/banks."""
    container, sql_pool, ch_client = _make_test_container()
    with TestClient(create_app(container_override=container)) as client:
        assert client.get("/healthz").json() == {"status": "ok"}
        assert client.get("/readyz").status_code == 200

        # 1. COD lane works via HTTP
        r_cod = client.post("/v1/evaluate", json=_base_eval_payload("COD"))
        assert r_cod.status_code == 200
        assert r_cod.json()["routing"] is None
        assert r_cod.json()["cod_gatekeeper"]["action"] == "ALLOW_COD"

        # 2. Razorpay ACTIVE bank downtime webhook for SBI quarantines RAZORPAY via Redis TTL flag
        now = datetime.now(tz=UTC)
        dt_body = json.dumps(
            {
                "event": "payment.downtime.started",
                "created_at": int(now.timestamp()),
                "payload": {
                    "downtime": {
                        "entity": {
                            "id": "down_api_1",
                            "status": "started",
                            "severity": "HIGH",
                            "method": "upi",
                            "instrument": {"bank": "SBI"},
                            "begin": int((now - timedelta(minutes=2)).timestamp()),
                            "end": int((now + timedelta(minutes=20)).timestamp()),
                            "updated_at": int(now.timestamp()),
                        }
                    }
                },
            }
        ).encode("utf-8")

        # Tampered signature -> 401
        bad_wh = client.post(
            "/v1/webhooks/razorpay",
            content=dt_body,
            headers={"x-razorpay-signature": "wrong", "x-razorpay-event-id": "evt_api_1"},
        )
        assert bad_wh.status_code == 401

        good_wh = client.post(
            "/v1/webhooks/razorpay",
            content=dt_body,
            headers={
                "x-razorpay-signature": _sign_rzp("rzp-secret", dt_body),
                "x-razorpay-event-id": "evt_api_1",
            },
        )
        assert good_wh.status_code == 200
        assert good_wh.json()["status"] == "accepted"

        # Subsequent /v1/evaluate on SBI UPI avoids quarantined RAZORPAY
        r_upi = client.post("/v1/evaluate", json=_base_eval_payload("UPI"))
        assert r_upi.status_code == 200
        upi_json = r_upi.json()
        assert "RAZORPAY" in upi_json["routing"]["cusum_tripped_pgs"]
        assert upi_json["routing"]["selected_pg"] in {"CASHFREE", "PAYU"}

        # Replay returns duplicate (200)
        replay_wh = client.post(
            "/v1/webhooks/razorpay",
            content=dt_body,
            headers={
                "x-razorpay-signature": _sign_rzp("rzp-secret", dt_body),
                "x-razorpay-event-id": "evt_api_1",
            },
        )
        assert replay_wh.status_code == 200 and replay_wh.json()["status"] == "duplicate"

        # PostgresReadRepository reads active downtime cleanly
        read_repo = PostgresReadRepository(sql_pool)
        assert len(read_repo.list_active_downtimes()) == 1

        # OutboxRelayService drains outbox events to ClickHouse -> /v1/radar/banks serves summary
        pg_repo = PostgresPaymentRepository(sql_pool)
        ch_repo = ClickHouseTelemetryRepo(ch_client)
        relay = OutboxRelayService(pg_repo, ch_repo)
        relayed_count = relay.run_once()
        assert relayed_count >= 2
        assert relay.run_once() == 0

        radar_resp = client.get("/v1/radar/banks?lookback_minutes=60&limit=10")
        assert radar_resp.status_code == 200
        assert len(radar_resp.json()["corridors"]) >= 1


def test_outbox_retry_dead_letter_and_degraded_app_startup(tmp_path: Path) -> None:
    """Verify OutboxRelayService dead-letters on persistent sink failures and degraded boot."""
    sql_pool = FakeSqlPool()
    pg_repo = PostgresPaymentRepository(sql_pool)
    t0 = datetime.now(tz=UTC)
    pg_repo.upsert_bank_downtime(
        BankDowntimeEvent(
            provider="RAZORPAY",
            external_downtime_id="down_dlq",
            status="ACTIVE",
            severity="HIGH",
            payment_method="UPI",
            issuer_bank_code="SBI",
            window_start=t0,
            window_end=None,
            provider_updated_at=t0,
        )
    )
    failing_ch = ClickHouseTelemetryRepo(FakeClickHouseClient(fail_writes=True))
    assert failing_ch.ping() is False
    relay = OutboxRelayService(pg_repo, failing_ch, max_attempts=2)
    assert relay.run_once() == 0
    assert sql_pool.outbox[0]["retry_count"] == 1
    assert sql_pool.outbox[0]["last_error"] is not None
    assert sql_pool.outbox[0]["status"] == "PENDING"
    assert sql_pool.outbox[0]["dead_lettered_at"] is None
    assert relay.run_once() == 0
    assert sql_pool.outbox[0]["retry_count"] == 2
    assert sql_pool.outbox[0]["status"] == "DEAD_LETTER"
    assert sql_pool.outbox[0]["dead_lettered_at"] is not None

    # Build container cleanly with missing ONNX/Redis/PG/CH (degraded safe startup)
    cfg = Settings(
        ato_model_path=tmp_path / "missing_ato.onnx",
        cod_model_path=tmp_path / "missing_cod.onnx",
        npci_parquet_dir=tmp_path / "missing_npci",
        redis_url="",
        postgres_dsn="",
        clickhouse_host="",
    )
    degraded_container = build_app_container(cfg)
    with TestClient(create_app(container_override=degraded_container)) as client:
        assert client.get("/readyz").status_code == 503
        assert client.get("/v1/radar/banks").status_code == 503
        wh_503 = client.post("/v1/webhooks/razorpay", content=b"{}")
        assert wh_503.status_code == 503
        r_eval = client.post("/v1/evaluate", json=_base_eval_payload("UPI"))
        assert r_eval.status_code == 200
        assert r_eval.json()["ato_guard"]["degraded"] is True
        assert r_eval.json()["degraded"] is True
    degraded_container.close()

    from payment_project.worker import run_worker_loop

    try:
        run_worker_loop(Settings(postgres_dsn="", clickhouse_host=""), max_iterations=1)
        raise AssertionError("Expected RuntimeError when DSNs are missing.")
    except RuntimeError as exc:
        assert "PAYMENT_PROJECT_POSTGRES_DSN" in str(exc)


def test_outbox_poison_pill_isolated_and_redis_timeout_degrades_gracefully() -> None:
    """Verify poison rows never block batch siblings and Redis timeouts set degraded=True."""
    sql_pool = FakeSqlPool()
    pg_repo = PostgresPaymentRepository(sql_pool)
    t0 = datetime.now(tz=UTC)
    pg_repo.upsert_bank_downtime(
        BankDowntimeEvent(
            provider="RAZORPAY",
            external_downtime_id="ok_1",
            status="ACTIVE",
            severity="HIGH",
            payment_method="UPI",
            issuer_bank_code="SBI",
            window_start=t0,
            window_end=None,
            provider_updated_at=t0,
        )
    )
    # Inject a poisoned outbox row directly alongside healthy downtime rows
    with sql_pool.connection() as conn:
        conn.execute(
            "INSERT INTO domain_outbox_events VALUES ...",
            {
                "aggregate_type": "PAYMENT_INTENT",
                "aggregate_id": "bad_intent",
                "event_type": "POISON_EVENT",
                "payload": json.dumps({"issuer_bank_code": "BAD"}),
            },
        )
    pg_repo.upsert_bank_downtime(
        BankDowntimeEvent(
            provider="CASHFREE",
            external_downtime_id="ok_2",
            status="ACTIVE",
            severity="LOW",
            payment_method="UPI",
            issuer_bank_code="HDFC",
            window_start=t0,
            window_end=None,
            provider_updated_at=t0,
        )
    )

    poison_ch_client = FakeClickHouseClient(poison_event_types={"POISON_EVENT"})
    relay = OutboxRelayService(pg_repo, ClickHouseTelemetryRepo(poison_ch_client), max_attempts=2)
    relayed = relay.run_once()
    assert relayed == 2
    assert len(poison_ch_client.inserted_rows) == 2

    statuses = {r["event_type"]: r for r in sql_pool.outbox}
    assert statuses["POISON_EVENT"]["status"] == "PENDING"
    assert statuses["POISON_EVENT"]["retry_count"] == 1
    assert "POISON_EVENT" in str(statuses["POISON_EVENT"]["last_error"])

    # Second run dead-letters only the poison row
    assert relay.run_once() == 0
    assert statuses["POISON_EVENT"]["status"] == "DEAD_LETTER"
    assert statuses["POISON_EVENT"]["dead_lettered_at"] is not None

    # Redis timeout during live HTTP /v1/evaluate returns 200 OK with degraded=True
    container, _, _ = _make_test_container(redis_up=False)
    with TestClient(create_app(container_override=container)) as client:
        assert client.get("/readyz").status_code == 503
        resp = client.post("/v1/evaluate", json=_base_eval_payload("UPI"))
        assert resp.status_code == 200
        body = resp.json()
        assert body["degraded"] is True
        assert "redis_sr_fallback" in body["degraded_mode_flags"]
        assert body["routing"]["selected_pg"] in {"RAZORPAY", "CASHFREE", "PAYU"}
