"""CI-safe tests for monotonic FSM, rescue paths, 3-lane eval, and bank downtime webhooks."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from payment_project.adapters.cache.in_memory_store import InMemoryPgStateStore
from payment_project.adapters.webhooks import CashfreeWebhookAdapter, RazorpayWebhookAdapter
from payment_project.application import EvaluatePaymentUseCase, IngestWebhookUseCase
from payment_project.domain.cod import CodGatekeeper
from payment_project.domain.fraud import AtoGuard
from payment_project.domain.models import (
    AtoVelocitySignals,
    BetaPrior,
    CanonicalPaymentState,
    CheckoutEvaluationCommand,
    CodCheckoutSignals,
    CusumConfig,
    PaymentIntentRecord,
)
from payment_project.domain.payments import (
    ALLOWED_TRANSITIONS,
    STATE_RANKS,
    attempt_payment_transition,
    recommend_failure_rescue,
)
from payment_project.domain.routing import NpciPriorStore, SmartGatewayRouter
from tests.fakes import (
    FakeAtoScorer,
    FakeCodScorer,
    FakeDowntimeFlagStore,
    FakePersistenceStore,
    FakeWebhookDedupStore,
)


def _sign_razorpay(secret: str, body: bytes) -> str:
    """Compute hex HMAC-SHA256 matching Razorpay webhooks."""
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def _sign_cashfree(secret: str, timestamp: str, body: bytes) -> str:
    """Compute base64 HMAC-SHA256(timestamp + raw_body) matching Cashfree webhooks."""
    msg = timestamp.encode("utf-8") + body
    return base64.b64encode(hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).digest()).decode(
        "ascii"
    )


def _make_prior_store() -> NpciPriorStore:
    """Build deterministic NPCI BetaPrior store for isolated unit tests."""
    prior = BetaPrior(
        alpha_0=99.0,
        beta_0=1.0,
        baseline_td_rate=0.01,
        baseline_approved_rate=0.90,
        source="test_prior",
    )
    return NpciPriorStore({"state bank of india": prior}, ecosystem_default=prior)


def test_canonical_fsm_monotonic_invariants_and_4_rescue_paths() -> None:
    """Verify monotonic state_rank enforcement, duplicate no-op, and 4 RBI-safe rescue paths."""
    # Valid progression: CREATED -> ROUTED -> PENDING_2FA -> AUTHORIZED -> CAPTURED -> REFUNDED
    r1 = attempt_payment_transition("CREATED", "ROUTED")
    assert r1.applied is True and r1.new_rank == STATE_RANKS["ROUTED"]
    assert attempt_payment_transition("ROUTED", "ROUTED").status == "NO_OP_DUPLICATE"
    assert attempt_payment_transition("PENDING_2FA", "CAPTURED").applied is True
    assert attempt_payment_transition("CAPTURED", "CHARGEBACK_OPEN").applied is True
    assert attempt_payment_transition("CHARGEBACK_OPEN", "CHARGEBACK_WON").applied is True

    # Terminal/post-capture regression protections.
    for stale_target in ("CREATED", "ROUTED", "PENDING_2FA", "AUTHORIZED", "FAILED_TD", "EXPIRED"):
        res = attempt_payment_transition("CAPTURED", stale_target)
        assert res.applied is False
        assert res.status == "IGNORED_STALE"

    # Mutually exclusive rank-90 sibling terminal states cannot overwrite each other.
    assert attempt_payment_transition("CHARGEBACK_WON", "CHARGEBACK_LOST").applied is False
    # Explicit transition matrix blocks illegal lateral/forward skips (even across higher ranks).
    illegal_jumps: list[tuple[CanonicalPaymentState, CanonicalPaymentState]] = [
        ("CREATED", "REFUNDED"),
        ("CREATED", "CHARGEBACK_OPEN"),
        ("ROUTED", "REFUNDED"),
        ("FAILED_BD", "REFUNDED"),
        ("FAILED_BD", "CHARGEBACK_OPEN"),
        ("FAILED_BD", "CAPTURED"),
        ("FAILED_TD", "AUTHORIZED"),
        ("FAILED_TD", "REFUNDED"),
        ("FAILED_TD", "CHARGEBACK_OPEN"),
        ("EXPIRED", "REFUNDED"),
        ("EXPIRED", "CHARGEBACK_OPEN"),
        ("REFUNDED", "CHARGEBACK_WON"),
    ]
    for src, dst in illegal_jumps:
        assert dst not in ALLOWED_TRANSITIONS[src]
        res_bad = attempt_payment_transition(src, dst)
        assert res_bad.applied is False
        assert res_bad.status == "IGNORED_STALE"

    # RBI/UPI late approvals from FAILED_TD / EXPIRED to CAPTURED remain allowed.
    assert attempt_payment_transition("FAILED_TD", "CAPTURED").applied is True
    assert attempt_payment_transition("EXPIRED", "CAPTURED").applied is True

    # 4 HLD Failure Rescue Paths:
    pre_otp = recommend_failure_rescue("FAILED_TD", otp_started=False, has_alternate_pg=True)
    assert pre_otp.strategy == "PRE_OTP_SILENT_FALLBACK"
    assert pre_otp.switch_pg is True and pre_otp.require_fresh_2fa is False

    post_otp = recommend_failure_rescue("FAILED_TD", otp_started=True, has_alternate_pg=True)
    assert post_otp.strategy == "POST_OTP_ONE_TAP_RETRY"
    assert post_otp.switch_pg is True and post_otp.require_fresh_2fa is True

    timeout_rec = recommend_failure_rescue("EXPIRED", otp_started=True, has_alternate_pg=True)
    assert timeout_rec.strategy == "TIMEOUT_VERIFY_BEFORE_RETRY"
    assert timeout_rec.verify_first is True and timeout_rec.switch_pg is False

    bd_rec = recommend_failure_rescue("FAILED_BD", otp_started=True, has_alternate_pg=True)
    assert bd_rec.strategy == "BD_USER_PROMPT"
    assert bd_rec.switch_pg is False and bd_rec.update_cusum is False

    terminal_rec = recommend_failure_rescue("CAPTURED", otp_started=True, has_alternate_pg=True)
    assert terminal_rec.strategy == "NO_RECOVERY_TERMINAL"


def test_razorpay_bank_downtime_lifecycle_and_routing_integration() -> None:
    """Verify SCHEDULED ignores premature block, ACTIVE blocks, stale rejected, RESOLVED frees."""
    secret = "rzp-test-secret"
    now = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
    parser = RazorpayWebhookAdapter(secret)
    persistence = FakePersistenceStore()
    pg_store = InMemoryPgStateStore()
    dt_flags = FakeDowntimeFlagStore()
    priors = _make_prior_store()
    router = SmartGatewayRouter(
        priors,
        pg_store,
        downtime_store=dt_flags,
        seed=42,
    )
    ingest_uc = IngestWebhookUseCase(
        parser,
        persistence,
        pg_store,
        dt_flags,
        priors,
        dedup_cache=FakeWebhookDedupStore(),
    )

    from payment_project.domain.models import RoutingContext

    ctx = RoutingContext(
        payment_rail="UPI",
        issuer_bank_code="SBI",
        amount_paise=150_000,
        candidate_pgs=("RAZORPAY", "CASHFREE", "PAYU"),
    )

    def _send(event_id: str, event_name: str, status: str, upd: datetime) -> bytes:
        body = json.dumps(
            {
                "event": event_name,
                "created_at": int(upd.timestamp()),
                "payload": {
                    "downtime": {
                        "entity": {
                            "id": "down_sbi_upi_01",
                            "status": status,
                            "severity": "HIGH",
                            "method": "upi",
                            "instrument": {"bank": "SBI"},
                            "begin": int((now - timedelta(minutes=5)).timestamp()),
                            "end": int((now + timedelta(minutes=30)).timestamp()),
                            "updated_at": int(upd.timestamp()),
                        }
                    }
                },
            }
        ).encode("utf-8")
        return body

    # 1. SCHEDULED does NOT block routing prematurely.
    sched_body = _send("evt_dt_1", "payment.downtime.scheduled", "scheduled", now)
    res1 = ingest_uc.ingest(
        {
            "X-Razorpay-Signature": _sign_razorpay(secret, sched_body),
            "X-Razorpay-Event-Id": "evt_dt_1",
        },
        sched_body,
        now=now,
    )
    assert res1.status == "accepted" and res1.downtime_events_applied == 1
    assert "RAZORPAY" not in router.select_gateway(ctx, now_ts=now.timestamp()).cusum_tripped_pgs
    assert persistence.outbox_events[-1][0] == "BANK_DOWNTIME_UPDATED"

    # 2. Duplicate replay of evt_dt_1 returns duplicate.
    dup = ingest_uc.ingest(
        {
            "X-Razorpay-Signature": _sign_razorpay(secret, sched_body),
            "X-Razorpay-Event-Id": "evt_dt_1",
        },
        sched_body,
        now=now,
    )
    assert dup.status == "duplicate"

    # 3. STARTED -> ACTIVE immediately quarantines RAZORPAY before shoppers fail!
    start_ts = now + timedelta(minutes=2)
    act_body = _send("evt_dt_2", "payment.downtime.started", "started", start_ts)
    res2 = ingest_uc.ingest(
        {
            "x-razorpay-signature": _sign_razorpay(secret, act_body),
            "x-razorpay-event-id": "evt_dt_2",
        },
        act_body,
        now=start_ts,
    )
    assert res2.status == "accepted"
    route_during = router.select_gateway(ctx, now_ts=start_ts.timestamp())
    assert "RAZORPAY" in route_during.cusum_tripped_pgs
    assert route_during.selected_pg in {"CASHFREE", "PAYU"}

    # 4. Stale RESOLVED with older timestamp must NOT lift the block!
    stale_body = _send("evt_dt_stale", "payment.downtime.resolved", "resolved", now)
    res_stale = ingest_uc.ingest(
        {
            "X-Razorpay-Signature": _sign_razorpay(secret, stale_body),
            "X-Razorpay-Event-Id": "evt_dt_stale",
        },
        stale_body,
        now=start_ts,
    )
    assert res_stale.status == "ignored_stale"
    assert "RAZORPAY" in router.select_gateway(ctx, now_ts=start_ts.timestamp()).cusum_tripped_pgs

    # 5. Fresh RESOLVED lifts quarantine cleanly.
    res_ts = now + timedelta(minutes=10)
    resolved_body = _send("evt_dt_3", "payment.downtime.resolved", "resolved", res_ts)
    res3 = ingest_uc.ingest(
        {
            "X-Razorpay-Signature": _sign_razorpay(secret, resolved_body),
            "X-Razorpay-Event-Id": "evt_dt_3",
        },
        resolved_body,
        now=res_ts,
    )
    assert res3.status == "accepted"
    assert "RAZORPAY" not in router.select_gateway(ctx, now_ts=res_ts.timestamp()).cusum_tripped_pgs


def test_cashfree_health_alert_and_payment_webhook_cusum_isolation() -> None:
    """Verify Cashfree base64 HMAC, multi-issuer expansion, invalid sig quarantine, and late TD."""
    cf_secret = "cf-secret-key"
    rzp_secret = "rzp-secret-key"
    t0 = datetime(2026, 12, 30, 14, 0, tzinfo=UTC)

    persistence = FakePersistenceStore()
    pg_store = InMemoryPgStateStore()
    dt_flags = FakeDowntimeFlagStore()
    priors = _make_prior_store()

    cf_ingest = IngestWebhookUseCase(
        CashfreeWebhookAdapter(cf_secret),
        persistence,
        pg_store,
        dt_flags,
        priors,
    )

    # 1. Tampered signature quarantines webhook cleanly without mutating state.
    cf_body = json.dumps(
        {
            "type": "HEALTH_ALERT",
            "event_time": t0.isoformat(),
            "data": {
                "alert_id": "cf_sbi_hdfc_01",
                "status": "OPEN",
                "type": "UNSCHEDULED",
                "impact": "HIGH",
                "start_time": (t0 - timedelta(minutes=2)).isoformat(),
                "end_time": (t0 + timedelta(minutes=25)).isoformat(),
                "instruments": [{"payment_method": "UPI", "issuers": ["SBI", "HDFC"]}],
            },
        }
    ).encode("utf-8")
    ts_str = str(int(t0.timestamp()))
    bad = cf_ingest.ingest(
        {"x-cashfree-timestamp": ts_str, "x-cashfree-signature": "bad-sig"},
        cf_body,
        now=t0,
    )
    assert bad.status == "invalid_signature"
    assert dt_flags.is_bank_downtime_active("CASHFREE", "UPI", "SBI", now=t0) is False

    # 2. Valid Cashfree HEALTH_ALERT blocks BOTH SBI and HDFC on CASHFREE UPI.
    good = cf_ingest.ingest(
        {
            "x-cashfree-timestamp": ts_str,
            "x-cashfree-signature": _sign_cashfree(cf_secret, ts_str, cf_body),
            "x-webhook-id": "cf_evt_1",
        },
        cf_body,
        now=t0,
    )
    assert good.status == "accepted" and good.downtime_events_applied == 2
    assert dt_flags.is_bank_downtime_active("CASHFREE", "UPI", "SBI", now=t0) is True
    assert dt_flags.is_bank_downtime_active("CASHFREE", "UPI", "HDFC", now=t0) is True

    # 3. Payment lifecycle webhook + late stale FAILED_TD does not poison CUSUM.
    intent_id = uuid4()
    persistence.intents[intent_id] = PaymentIntentRecord(
        payment_intent_id=intent_id,
        merchant_id="m_1",
        idempotency_key="idem_1",
        order_hash="a" * 64,
        account_hash="b" * 64,
        payment_rail="UPI",
        issuer_bank_code="SBI",
        amount_paise=100_000,
        selected_pg="PAYU",
        canonical_state="PENDING_2FA",
        state_rank=STATE_RANKS["PENDING_2FA"],
        last_event_at=t0,
    )
    rzp_ingest = IngestWebhookUseCase(
        RazorpayWebhookAdapter(rzp_secret),
        persistence,
        pg_store,
        dt_flags,
        priors,
        cusum_config=CusumConfig(slack=0.05, threshold_h=2.0),
    )

    cap_body = json.dumps(
        {
            "event": "payment.captured",
            "created_at": int(t0.timestamp()),
            "payload": {
                "payment": {
                    "entity": {
                        "id": "pay_ok_1",
                        "method": "upi",
                        "bank": "SBI",
                        "created_at": int(t0.timestamp()),
                        "notes": {"payment_intent_id": str(intent_id)},
                    }
                }
            },
        }
    ).encode("utf-8")
    cap_res = rzp_ingest.ingest(
        {"x-razorpay-signature": _sign_razorpay(rzp_secret, cap_body), "x-razorpay-event-id": "w1"},
        cap_body,
    )
    assert cap_res.status == "accepted" and cap_res.applied_state == "CAPTURED"

    # Late FAILED_TD arriving after CAPTURED is rejected as stale and never touches CUSUM.
    late_td_body = json.dumps(
        {
            "event": "payment.failed",
            "created_at": int((t0 + timedelta(seconds=1)).timestamp()),
            "payload": {
                "payment": {
                    "entity": {
                        "id": "pay_fail_late",
                        "method": "upi",
                        "bank": "SBI",
                        "error_source": "bank",
                        "error_reason": "gateway_timeout",
                        "created_at": int((t0 - timedelta(seconds=5)).timestamp()),
                        "notes": {"payment_intent_id": str(intent_id)},
                    }
                }
            },
        }
    ).encode("utf-8")
    late_res = rzp_ingest.ingest(
        {
            "x-razorpay-signature": _sign_razorpay(rzp_secret, late_td_body),
            "x-razorpay-event-id": "w2",
        },
        late_td_body,
    )
    assert late_res.status == "ignored_stale" and late_res.applied_state == "CAPTURED"
    snap = pg_store.get_snapshot("PAYU", "UPI", "SBI", priors.get_prior("SBI"))
    assert snap.live_ok == 1 and snap.live_td == 0


def test_evaluate_payment_use_case_3_lanes_and_oltp_degradation() -> None:
    """Verify COD-only lane, UPI BLOCK skips Q3, Card light velocity, and persistence isolation."""
    priors = _make_prior_store()
    persistence = FakePersistenceStore()
    router = SmartGatewayRouter(priors, InMemoryPgStateStore(), seed=1)
    use_case = EvaluatePaymentUseCase(
        router,
        AtoGuard(FakeAtoScorer()),
        CodGatekeeper(FakeCodScorer()),
        persistence=persistence,
    )

    # 1. COD lane: executes Q1 only.
    cod_cmd = CheckoutEvaluationCommand(
        merchant_id="m_d2c",
        idempotency_key="k1",
        order_hash="a" * 64,
        account_hash="b" * 64,
        payment_rail="COD",
        issuer_bank_code="COD",
        amount_paise=250_000,
        candidate_pgs=("RAZORPAY",),
        cod_signals=CodCheckoutSignals(order_hour=15, order_value=2500.0, amount_paid=2500.0),
    )
    cod_res = use_case.evaluate(cod_cmd, now_ts=1_700_000_000.0)
    assert cod_res.routing is None and cod_res.ato_guard is None
    assert cod_res.cod_gatekeeper.action in {"ALLOW_COD", "FORCE_PREPAID_ONLY"}

    # 2. UPI BLOCK: Q2 blocks -> Q3 skipped cleanly.
    block_cmd = cod_cmd.model_copy(
        update={
            "idempotency_key": "k2",
            "payment_rail": "UPI",
            "issuer_bank_code": "SBI",
            "candidate_pgs": ("RAZORPAY", "CASHFREE"),
            "ato_signals": AtoVelocitySignals(
                hour_of_day=3,
                amount_inr=10_000.0,
                device_tx_cnt_10m=12,
            ),
            "cod_signals": None,
        }
    )
    block_res = use_case.evaluate(block_cmd, now_ts=1_700_000_000.0)
    assert block_res.ato_guard is not None and block_res.ato_guard.action == "BLOCK"
    assert block_res.routing is None

    # 3. CARD lane with failing persistence still returns decision under degraded flag.
    degraded_uc = EvaluatePaymentUseCase(
        router,
        AtoGuard(FakeAtoScorer()),
        CodGatekeeper(FakeCodScorer()),
        persistence=FakePersistenceStore(fail_checkout_writes=True),
    )
    card_cmd = cod_cmd.model_copy(
        update={
            "idempotency_key": "k3",
            "payment_rail": "CARD",
            "issuer_bank_code": "HDFC",
            "candidate_pgs": ("RAZORPAY", "CASHFREE"),
            "cod_signals": None,
        }
    )
    card_res = degraded_uc.evaluate(card_cmd, now_ts=1_700_000_000.0)
    assert card_res.routing is not None
    assert card_res.ato_guard is not None
    assert card_res.cod_gatekeeper.action == "NOT_APPLICABLE"
    assert "oltp_audit_degraded" in card_res.degraded_mode_flags

    # 4. COD without signals falls back safely, and UPI with allow_cod_option scores both.
    cod_no_ctx = use_case.evaluate(
        cod_cmd.model_copy(update={"idempotency_key": "k4", "cod_signals": None}),
        now_ts=1_700_000_000.0,
    )
    assert cod_no_ctx.cod_gatekeeper.action == "ALLOW_COD"
    assert "cod_missing_context_allow_fallback" in cod_no_ctx.degraded_mode_flags

    both_cmd = cod_cmd.model_copy(
        update={
            "idempotency_key": "k5",
            "payment_rail": "UPI",
            "allow_cod_option": True,
            "issuer_bank_code": "SBI",
        }
    )
    both_res = use_case.evaluate(both_cmd, now_ts=1_700_000_000.0)
    assert both_res.routing is not None
    assert both_res.cod_gatekeeper.action in {"ALLOW_COD", "FORCE_PREPAID_ONLY"}


def test_webhook_parsers_full_lifecycle_and_dedup_edges() -> None:
    """Exercise Razorpay/Cashfree payment webhooks, BD vs TD rescue, and DB-level dedup."""
    rzp_secret = "rzp-s"
    cf_secret = "cf-s"
    t0 = datetime(2026, 12, 30, 16, 0, tzinfo=UTC)
    persistence = FakePersistenceStore()
    pg_store = InMemoryPgStateStore()
    dt_flags = FakeDowntimeFlagStore()
    priors = _make_prior_store()

    rzp_uc = IngestWebhookUseCase(
        RazorpayWebhookAdapter(rzp_secret), persistence, pg_store, dt_flags, priors
    )
    cf_uc = IngestWebhookUseCase(
        CashfreeWebhookAdapter(cf_secret), persistence, pg_store, dt_flags, priors
    )

    def _new_routed_intent() -> PaymentIntentRecord:
        pid = uuid4()
        rec = PaymentIntentRecord(
            payment_intent_id=pid,
            merchant_id="m_1",
            idempotency_key=str(pid),
            order_hash="a" * 64,
            account_hash="b" * 64,
            payment_rail="CARD",
            issuer_bank_code="HDFC",
            amount_paise=50_000,
            selected_pg="CASHFREE",
            canonical_state="ROUTED",
            state_rank=STATE_RANKS["ROUTED"],
            last_event_at=t0,
        )
        persistence.intents[pid] = rec
        return rec

    # Cashfree: PAYMENT_FAILED (SYSTEM -> FAILED_TD -> PRE_OTP rescue) + DB duplicate check.
    i1 = _new_routed_intent()
    cf_fail_body = json.dumps(
        {
            "type": "PAYMENT_FAILED_WEBHOOK",
            "event_time": int(t0.timestamp()),
            "data": {
                "order": {"order_tags": {"payment_intent_id": str(i1.payment_intent_id)}},
                "payment": {
                    "cf_payment_id": "cf_pay_1",
                    "payment_group": "credit_card",
                    "payment_method": {"card": {"bank_name": "HDFC"}},
                },
                "error_details": {"error_source": "SYSTEM"},
            },
        }
    ).encode("utf-8")
    ts_s = str(int(t0.timestamp()))
    cf_headers = {
        "x-cashfree-timestamp": ts_s,
        "x-cashfree-signature": _sign_cashfree(cf_secret, ts_s, cf_fail_body),
    }
    res_fail = cf_uc.ingest(cf_headers, cf_fail_body, now=t0)
    assert res_fail.status == "accepted" and res_fail.applied_state == "FAILED_TD"
    assert res_fail.rescue is not None and res_fail.rescue.strategy == "PRE_OTP_SILENT_FALLBACK"
    assert cf_uc.ingest(cf_headers, cf_fail_body, now=t0).status == "duplicate"

    # Cashfree: USER_DROPPED (BD -> BD_USER_PROMPT), SUCCESS, REFUND, UNKNOWN.
    i2 = _new_routed_intent()
    cf_bd_body = json.dumps(
        {
            "type": "PAYMENT_USER_DROPPED_WEBHOOK",
            "event_time": t0.isoformat(),
            "data": {
                "order": {"order_tags": {"payment_intent_id": str(i2.payment_intent_id)}},
                "payment": {"cf_payment_id": "cf_pay_2", "payment_group": "netbanking"},
            },
        }
    ).encode("utf-8")
    res_bd = cf_uc.ingest(
        {
            "x-cashfree-timestamp": ts_s,
            "x-cashfree-signature": _sign_cashfree(cf_secret, ts_s, cf_bd_body),
        },
        cf_bd_body,
        now=t0,
    )
    assert res_bd.applied_state == "FAILED_BD"
    assert res_bd.rescue is not None and res_bd.rescue.strategy == "BD_USER_PROMPT"

    i3 = _new_routed_intent()
    for ev_name, expected in (
        ("PAYMENT_SUCCESS_WEBHOOK", "CAPTURED"),
        ("REFUND_STATUS_WEBHOOK", "REFUNDED"),
    ):
        body = json.dumps(
            {
                "type": ev_name,
                "event_time": t0.isoformat(),
                "data": {
                    "order": {"order_tags": {"payment_intent_id": str(i3.payment_intent_id)}},
                    "payment": {"cf_payment_id": f"p_{ev_name}", "payment_group": "upi"},
                },
            }
        ).encode("utf-8")
        res = cf_uc.ingest(
            {
                "x-cashfree-timestamp": ts_s,
                "x-cashfree-signature": _sign_cashfree(cf_secret, ts_s, body),
                "x-webhook-id": f"id_{ev_name}",
            },
            body,
            now=t0,
        )
        assert res.applied_state == expected

    ign_body = json.dumps({"type": "SETTLEMENT_WEBHOOK", "event_time": ts_s}).encode("utf-8")
    ign_res = cf_uc.ingest(
        {
            "x-cashfree-timestamp": ts_s,
            "x-cashfree-signature": _sign_cashfree(cf_secret, ts_s, ign_body),
        },
        ign_body,
        now=t0,
    )
    assert ign_res.status == "ignored_event"

    # Razorpay: missing/unknown intent, payment.failed BD, authorized -> captured -> dispute flow.
    missing_intent_body = json.dumps(
        {
            "event": "payment.authorized",
            "payload": {"payment": {"entity": {"id": "p_none", "notes": {}}}},
        }
    ).encode("utf-8")
    assert (
        rzp_uc.ingest(
            {"x-razorpay-signature": _sign_razorpay(rzp_secret, missing_intent_body)},
            missing_intent_body,
        ).status
        == "ignored_event"
    )

    unknown_uuid_body = json.dumps(
        {
            "event": "payment.authorized",
            "payload": {
                "payment": {
                    "entity": {
                        "id": "p_unk",
                        "notes": {"payment_intent_id": str(uuid4())},
                    }
                }
            },
        }
    ).encode("utf-8")
    assert (
        rzp_uc.ingest(
            {"x-razorpay-signature": _sign_razorpay(rzp_secret, unknown_uuid_body)},
            unknown_uuid_body,
        ).status
        == "ignored_event"
    )

    i4 = _new_routed_intent()
    for idx, (ev, extra) in enumerate(
        [
            ("payment.authorized", {"method": "upi", "bank": "HDFC"}),
            ("payment.captured", {"method": "upi", "bank": "HDFC"}),
            ("payment.dispute.created", {"method": "upi", "bank": "HDFC"}),
            ("payment.dispute.won", {"method": "upi", "bank": "HDFC"}),
        ]
    ):
        payload = {
            "event": ev,
            "created_at": int((t0 + timedelta(seconds=idx)).timestamp()),
            "payload": {
                "payment": {
                    "entity": {
                        "id": f"pay_rzp_{idx}",
                        "notes": {"payment_intent_id": str(i4.payment_intent_id)},
                        **extra,
                    }
                }
            },
        }
        b = json.dumps(payload).encode("utf-8")
        out = rzp_uc.ingest(
            {
                "x-razorpay-signature": _sign_razorpay(rzp_secret, b),
                "x-razorpay-event-id": f"e{idx}",
            },
            b,
        )
        assert out.status == "accepted"

    # Razorpay downtime.updated & downtime.cancelled parsing.
    for ev_name, st_val, expected_status in [
        ("payment.downtime.updated", "active", "ACTIVE"),
        ("payment.downtime.cancelled", "cancelled", "CANCELLED"),
    ]:
        dt_b = json.dumps(
            {
                "event": ev_name,
                "created_at": int((t0 + timedelta(minutes=5)).timestamp()),
                "payload": {
                    "downtime": {
                        "entity": {
                            "id": "down_u1",
                            "status": st_val,
                            "method": "netbanking",
                            "issuer": "HDFC",
                        }
                    }
                },
            }
        ).encode("utf-8")
        parsed_dt = RazorpayWebhookAdapter(rzp_secret).parse_webhook(
            {"x-razorpay-event-id": ev_name}, dt_b
        )
        assert parsed_dt.downtime_events[0].status == expected_status
        assert parsed_dt.downtime_events[0].payment_method == "NETBANKING"
