"""Shared LSP port contract suites running identical assertions on fakes and real adapters."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import numpy as np
import pytest

from payment_project.adapters.cache import InMemoryPgStateStore, RedisFeatureStore
from payment_project.adapters.db import ClickHouseTelemetryRepo, PostgresPaymentRepository
from payment_project.adapters.ml.onnx_inference import AtoOnnxScorer, CodOnnxScorer
from payment_project.adapters.webhooks import CashfreeWebhookAdapter, RazorpayWebhookAdapter
from payment_project.domain.cod import COD_MODEL_FEATURES, CodGatekeeper
from payment_project.domain.fraud import ATO_MODEL_FEATURES, AtoGuard
from payment_project.domain.models import (
    AtoVelocitySignals,
    BankDowntimeEvent,
    BetaPrior,
    CheckoutEvaluationCommand,
    CheckoutEvaluationResult,
    CodCheckoutSignals,
    CodDecision,
    CusumConfig,
)
from payment_project.domain.ports import (
    AtoScorerPort,
    CodScorerPort,
    DowntimeFlagPort,
    OutboxRelayPort,
    PaymentPersistencePort,
    PgStateStore,
    TelemetryReadPort,
    TelemetrySinkPort,
    WebhookDedupPort,
    WebhookParserPort,
)
from payment_project.ml.train_ato import train_ato_model
from payment_project.ml.train_cod import train_cod_model
from tests.fakes import (
    FakeAtoScorer,
    FakeClickHouseClient,
    FakeCodScorer,
    FakeDowntimeFlagStore,
    FakePersistenceStore,
    FakePgStateStore,
    FakeRedisClient,
    FakeSqlPool,
    FakeWebhookDedupStore,
    FakeWebhookParser,
)
from tests.unit.test_ato_guard import _write_synthetic_paysim_parquet
from tests.unit.test_cod_gatekeeper import _write_synthetic_cod_orders_parquet


@pytest.mark.parametrize("store_cls", [FakePgStateStore, InMemoryPgStateStore])
def test_pg_state_store_port_contract(
    store_cls: type[FakePgStateStore] | type[InMemoryPgStateStore],
) -> None:
    """Verify both FakePgStateStore and InMemoryPgStateStore obey identical PgStateStore laws."""
    store: PgStateStore = store_cls(window_decay=1.0)
    prior = BetaPrior(
        alpha_0=99.0,
        beta_0=1.0,
        baseline_td_rate=0.01,
        baseline_approved_rate=0.90,
        source="contract_test",
    )
    cfg = CusumConfig(slack=0.05, threshold_h=2.5, cooldown_seconds=30.0)

    initial = store.get_snapshot("RAZORPAY", "UPI", "SBI", prior)
    assert initial.live_ok == 0 and initial.live_td == 0 and initial.cusum.tripped is False

    # Business declines increment BD counter without advancing TD CUSUM.
    for i in range(5):
        snap_bd = store.record_outcome(
            "RAZORPAY", "UPI", "SBI", "BD", prior, now_ts=10.0 + i, cusum_config=cfg
        )
    assert snap_bd.live_bd == 5
    assert snap_bd.cusum.s_pos == 0.0
    assert snap_bd.cusum.tripped is False

    # Three rapid Technical Declines trip CUSUM consistently across implementations.
    for i in range(3):
        snap_td = store.record_outcome(
            "RAZORPAY", "UPI", "SBI", "TD", prior, now_ts=20.0 + i, cusum_config=cfg
        )
    assert snap_td.live_td == 3
    assert snap_td.cusum.tripped is True


@pytest.mark.parametrize("use_real_onnx", [False, True])
def test_ato_scorer_port_contract(tmp_path: Path, use_real_onnx: bool) -> None:
    """Verify both FakeAtoScorer and AtoOnnxScorer satisfy AtoScorerPort and AtoGuard LSP."""
    scorer: AtoScorerPort
    if use_real_onnx:
        pq = tmp_path / "paysim.parquet"
        onnx = tmp_path / "ato.onnx"
        _write_synthetic_paysim_parquet(pq)
        train_ato_model(pq, onnx, n_estimators=15, num_leaves=7)
        scorer = AtoOnnxScorer.from_model_dir(onnx)
    else:
        scorer = FakeAtoScorer()

    assert scorer.metadata.feature_names == ATO_MODEL_FEATURES
    assert 0.0 <= scorer.metadata.step_up_threshold <= scorer.metadata.block_threshold <= 1.0

    sig = AtoVelocitySignals(hour_of_day=12, tx_type="TRANSFER", amount_inr=5000.0)
    one_prob = scorer.predict_one(sig)
    batch_probs = scorer.predict_batch(np.zeros((2, len(ATO_MODEL_FEATURES)), dtype=np.float32))
    assert batch_probs.shape == (2,)
    assert 0.0 <= one_prob <= 1.0
    assert np.all((batch_probs >= 0.0) & (batch_probs <= 1.0))

    with pytest.raises(ValueError, match="Expected shape"):
        scorer.predict_batch(np.zeros((1, len(ATO_MODEL_FEATURES) - 1), dtype=np.float32))

    decision = AtoGuard(scorer).evaluate(sig)
    assert decision.model_version == scorer.metadata.model_version
    assert decision.degraded is False


def test_downtime_flag_port_contract() -> None:
    """Verify DowntimeFlagPort enforces ACTIVE-window gating and stale-event ordering."""
    store: DowntimeFlagPort = FakeDowntimeFlagStore()
    t0 = datetime(2026, 12, 30, 10, 0, tzinfo=UTC)

    active = BankDowntimeEvent(
        provider="RAZORPAY",
        external_downtime_id="down_abc",
        status="ACTIVE",
        severity="HIGH",
        payment_method="UPI",
        issuer_bank_code="SBI",
        window_start=t0 - timedelta(minutes=10),
        window_end=t0 + timedelta(minutes=20),
        provider_updated_at=t0,
    )
    store.apply_downtime_event(active, now=t0)
    assert store.is_bank_downtime_active("RAZORPAY", "UPI", "SBI", now=t0) is True
    assert (
        store.is_bank_downtime_active("RAZORPAY", "UPI", "SBI", now=t0 + timedelta(minutes=25))
        is False
    )

    # Stale SCHEDULED notification older than provider_updated_at must be ignored.
    stale = BankDowntimeEvent(
        provider="RAZORPAY",
        external_downtime_id="down_abc",
        status="RESOLVED",
        severity="LOW",
        payment_method="UPI",
        issuer_bank_code="SBI",
        window_start=t0 - timedelta(minutes=10),
        window_end=t0 + timedelta(minutes=20),
        provider_updated_at=t0 - timedelta(minutes=1),
    )
    store.apply_downtime_event(stale, now=t0)
    assert store.is_bank_downtime_active("RAZORPAY", "UPI", "SBI", now=t0) is True


@pytest.mark.parametrize("use_real_onnx", [False, True])
def test_cod_scorer_port_contract(tmp_path: Path, use_real_onnx: bool) -> None:
    """Verify both FakeCodScorer and CodOnnxScorer satisfy CodScorerPort and CodGatekeeper LSP."""
    scorer: CodScorerPort
    if use_real_onnx:
        pq = tmp_path / "cod_orders.parquet"
        onnx = tmp_path / "cod.onnx"
        _write_synthetic_cod_orders_parquet(pq)
        train_cod_model(pq, onnx, n_estimators=20, num_leaves=7)
        scorer = CodOnnxScorer.from_model_dir(onnx)
    else:
        scorer = FakeCodScorer()

    assert scorer.metadata.feature_names == COD_MODEL_FEATURES
    assert 0.0 <= scorer.metadata.force_prepaid_threshold <= 1.0

    sig = CodCheckoutSignals(order_hour=15, order_value=2500.0, amount_paid=2500.0)
    one_prob = scorer.predict_one(sig)
    batch_probs = scorer.predict_batch(np.zeros((2, len(COD_MODEL_FEATURES)), dtype=np.float32))
    assert batch_probs.shape == (2,)
    assert 0.0 <= one_prob <= 1.0
    assert np.all((batch_probs >= 0.0) & (batch_probs <= 1.0))

    with pytest.raises(ValueError, match="Expected shape"):
        scorer.predict_batch(np.zeros((1, len(COD_MODEL_FEATURES) - 1), dtype=np.float32))

    decision = CodGatekeeper(scorer).evaluate(sig)
    assert decision.model_version == scorer.metadata.model_version
    assert decision.degraded is False


@pytest.mark.parametrize(
    "parser",
    [
        FakeWebhookParser("sec"),
        RazorpayWebhookAdapter("sec"),
        CashfreeWebhookAdapter("sec"),
    ],
)
def test_webhook_parser_port_contract(parser: WebhookParserPort) -> None:
    """Verify FakeWebhookParser, Razorpay, and Cashfree adapters share WebhookParserPort laws."""
    raw = b'{"event":"unknown_test","type":"UNKNOWN_TEST"}'
    assert parser.verify_signature({}, raw) is False
    assert parser.verify_signature({"x-razorpay-signature": "bad"}, raw) is False

    parsed = parser.parse_webhook({}, raw)
    assert parsed.provider == parser.provider
    assert len(parsed.payload_sha256) == 64
    assert parsed.kind in {"PAYMENT", "BANK_DOWNTIME", "IGNORED"}

    with pytest.raises(ValueError):
        parser.parse_webhook({}, b"not-json")


def test_webhook_dedup_port_contract() -> None:
    """Verify WebhookDedupPort enforces claim-once semantics per (provider, event_id)."""
    fake_dedup: WebhookDedupPort = FakeWebhookDedupStore()
    redis_dedup: WebhookDedupPort = RedisFeatureStore(FakeRedisClient())
    for dedup in (fake_dedup, redis_dedup):
        assert dedup.claim_if_unseen("RAZORPAY", "evt_1") is True
        assert dedup.claim_if_unseen("RAZORPAY", "evt_1") is False
        assert dedup.claim_if_unseen("CASHFREE", "evt_1") is True


def test_redis_feature_store_contracts_ttls_and_timeout_fallback() -> None:
    """Verify RedisFeatureStore minute-boundary clock, TTL expiry, and <15ms timeout fallback."""
    # Fixed epoch at second :52 so +0..3s stays in Minute M and +10..12s crosses into M+1.
    base_ts = 1_700_000_092.0
    assert int(base_ts % 60) == 52
    assert int((base_ts + 12.0) // 60) == int(base_ts // 60) + 1

    fake_clock = [base_ts]
    client = FakeRedisClient(clock=lambda: fake_clock[0])
    store = RedisFeatureStore(
        client,
        default_downtime_ttl_seconds=1800,
        clock=lambda: fake_clock[0],
    )
    state_port: PgStateStore = store
    dt_port: DowntimeFlagPort = store

    prior = BetaPrior(
        alpha_0=99.0,
        beta_0=1.0,
        baseline_td_rate=0.01,
        baseline_approved_rate=0.90,
        source="redis_contract",
    )
    cfg = CusumConfig(slack=0.05, threshold_h=2.5, cooldown_seconds=30.0)

    # 4 BD outcomes in Minute M (:52..:55)
    for i in range(4):
        state_port.record_outcome(
            "RAZORPAY", "UPI", "SBI", "BD", prior, now_ts=base_ts + i, cusum_config=cfg
        )
    fake_clock[0] = base_ts + 3.0
    snap_bd = state_port.get_snapshot("RAZORPAY", "UPI", "SBI", prior, now_ts=base_ts + 3.0)
    assert snap_bd.live_bd == 4 and snap_bd.cusum.tripped is False

    # 3 TD outcomes crossing :59 -> :00 into Minute M+1 (:02..:04)
    for i in range(3):
        state_port.record_outcome(
            "RAZORPAY", "UPI", "SBI", "TD", prior, now_ts=base_ts + 10.0 + i, cusum_config=cfg
        )
    fake_clock[0] = base_ts + 12.0
    snap_explicit = state_port.get_snapshot("RAZORPAY", "UPI", "SBI", prior, now_ts=base_ts + 12.0)
    snap_clock = state_port.get_snapshot("RAZORPAY", "UPI", "SBI", prior)
    assert snap_explicit.live_bd == 4 and snap_explicit.live_td == 3
    assert snap_explicit.cusum.tripped is True
    assert snap_clock == snap_explicit

    # Mandatory Redis TTL on DowntimeFlagPort expires consistently with simulated clock
    t0 = datetime.fromtimestamp(fake_clock[0], tz=UTC)
    open_ended = BankDowntimeEvent(
        provider="CASHFREE",
        external_downtime_id="cf_open",
        status="ACTIVE",
        severity="HIGH",
        payment_method="UPI",
        issuer_bank_code="HDFC",
        window_start=t0 - timedelta(minutes=1),
        window_end=None,
        provider_updated_at=t0,
    )
    dt_port.apply_downtime_event(open_ended, now=t0)
    assert client.ttls["pg:downtime:CASHFREE:UPI:HDFC"] == 1800
    assert dt_port.is_bank_downtime_active("CASHFREE", "UPI", "HDFC", now=t0) is True

    # Advancing fake_clock beyond 1800s evicts expired Redis TTL key cleanly
    fake_clock[0] += 1801.0
    assert client.hgetall("pg:downtime:CASHFREE:UPI:HDFC") == {}
    assert (
        dt_port.is_bank_downtime_active("CASHFREE", "UPI", "HDFC", now=t0 + timedelta(seconds=1801))
        is False
    )

    # Re-apply then RESOLVED clears Redis flag immediately before TTL expiry
    t1 = datetime.fromtimestamp(fake_clock[0], tz=UTC)
    dt_port.apply_downtime_event(
        BankDowntimeEvent(
            provider="CASHFREE",
            external_downtime_id="cf_open_2",
            status="ACTIVE",
            severity="HIGH",
            payment_method="UPI",
            issuer_bank_code="HDFC",
            window_start=t1 - timedelta(minutes=1),
            window_end=None,
            provider_updated_at=t1,
        ),
        now=t1,
    )
    assert dt_port.is_bank_downtime_active("CASHFREE", "UPI", "HDFC", now=t1) is True
    dt_port.apply_downtime_event(
        BankDowntimeEvent(
            provider="CASHFREE",
            external_downtime_id="cf_open_2",
            status="RESOLVED",
            severity="LOW",
            payment_method="UPI",
            issuer_bank_code="HDFC",
            window_start=t1 - timedelta(minutes=1),
            window_end=None,
            provider_updated_at=t1 + timedelta(seconds=10),
        ),
        now=t1 + timedelta(seconds=10),
    )
    assert dt_port.is_bank_downtime_active("CASHFREE", "UPI", "HDFC", now=t1) is False

    # Timeout fallback (<15ms Redis degradation) safely falls back to NPCI baseline prior
    client.simulate_timeout = True
    assert store.ping() is False
    fallback = store.get_snapshot("RAZORPAY", "UPI", "SBI", prior, now_ts=fake_clock[0])
    assert fallback.live_ok == 0 and fallback.cusum.mu_0 == prior.baseline_td_rate
    assert fallback.degraded is True
    assert dt_port.is_bank_downtime_active("CASHFREE", "UPI", "HDFC", now=t1) is False
    assert store.claim_if_unseen("RAZORPAY", "evt_any") is True


def test_persistence_and_telemetry_port_contracts() -> None:
    """Verify FakePersistenceStore and PostgresPaymentRepository share OLTP & Outbox laws."""
    ports: list[tuple[PaymentPersistencePort, OutboxRelayPort]] = [
        (FakePersistenceStore(), FakePersistenceStore()),  # placeholder replaced below
    ]
    fake_store = FakePersistenceStore()
    pg_repo = PostgresPaymentRepository(FakeSqlPool())
    ports = [(fake_store, fake_store), (pg_repo, pg_repo)]

    t0 = datetime(2026, 12, 30, 15, 0, tzinfo=UTC)
    for write_port, outbox_port in ports:
        assert write_port.ping() is True
        cmd = CheckoutEvaluationCommand(
            merchant_id="m_contract",
            idempotency_key="idem_c1",
            order_hash="a" * 64,
            account_hash="b" * 64,
            payment_rail="COD",
            issuer_bank_code="COD",
            amount_paise=120_000,
            candidate_pgs=("RAZORPAY",),
        )
        pid = uuid4()
        eval_res = CheckoutEvaluationResult(
            decision_id=uuid4(),
            payment_intent_id=pid,
            routing=None,
            ato_guard=None,
            cod_gatekeeper=CodDecision(
                action="ALLOW_COD",
                rto_probability=0.04,
                rule_hits=(),
                model_version="cod_rto_lgbm_v1",
                degraded=False,
            ),
            model_versions={"cod_gatekeeper": "cod_rto_lgbm_v1"},
            degraded_mode_flags=(),
            latency_ms=1.2,
        )
        write_port.record_checkout_evaluation(cmd, eval_res)
        intent = write_port.get_payment_intent(pid)
        assert intent is not None and intent.canonical_state == "CREATED"

        assert write_port.claim_webhook_event(
            provider="RAZORPAY",
            provider_event_id="evt_c1",
            event_type="payment.captured",
            payload_sha256="c" * 64,
            sig_verified=True,
        )
        assert (
            write_port.claim_webhook_event(
                provider="RAZORPAY",
                provider_event_id="evt_c1",
                event_type="payment.captured",
                payload_sha256="c" * 64,
                sig_verified=True,
            )
            is False
        )
        assert (
            write_port.apply_payment_state_update(
                payment_intent_id=pid,
                new_state="CAPTURED",
                new_rank=60,
                event_ts=t0,
                outbox_event_type="PAYMENT_STATE_UPDATED",
                outbox_payload={
                    "selected_pg": "RAZORPAY",
                    "payment_rail": "UPI",
                    "issuer_bank_code": "SBI",
                    "new_state": "CAPTURED",
                },
            )
            is True
        )
        # Regressing back to PENDING_2FA (rank 30) must fail
        assert (
            write_port.apply_payment_state_update(
                payment_intent_id=pid,
                new_state="PENDING_2FA",
                new_rank=30,
                event_ts=t0,
                outbox_event_type="PAYMENT_STATE_UPDATED",
                outbox_payload={},
            )
            is False
        )

        # Outbox lease -> second concurrent claim gets empty -> ClickHouse sink -> relay ack
        claimed = outbox_port.claim_pending_outbox(10)
        assert len(claimed) == 2
        assert outbox_port.claim_pending_outbox(10) == ()
        ch = ClickHouseTelemetryRepo(FakeClickHouseClient())
        sink: TelemetrySinkPort = ch
        reader: TelemetryReadPort = ch
        assert sink.write_outbox_events(claimed) == 2
        outbox_port.mark_outbox_relayed(tuple(c.outbox_id for c in claimed))
        assert outbox_port.claim_pending_outbox(10) == ()
        radar = reader.get_bank_radar_summary()
        assert len(radar) >= 1
        assert any(r.ok_count == 1 and r.issuer_bank_code == "SBI" for r in radar)
