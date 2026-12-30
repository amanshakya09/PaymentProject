"""Shared LSP port contract suites running identical assertions on fakes and real adapters."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from payment_project.adapters.cache.in_memory_store import InMemoryPgStateStore
from payment_project.adapters.ml.onnx_inference import AtoOnnxScorer, CodOnnxScorer
from payment_project.adapters.webhooks import CashfreeWebhookAdapter, RazorpayWebhookAdapter
from payment_project.domain.cod import COD_MODEL_FEATURES, CodGatekeeper
from payment_project.domain.fraud import ATO_MODEL_FEATURES, AtoGuard
from payment_project.domain.models import (
    AtoVelocitySignals,
    BankDowntimeEvent,
    BetaPrior,
    CodCheckoutSignals,
    CusumConfig,
)
from payment_project.domain.ports import (
    AtoScorerPort,
    CodScorerPort,
    DowntimeFlagPort,
    PgStateStore,
    WebhookDedupPort,
    WebhookParserPort,
)
from payment_project.ml.train_ato import train_ato_model
from payment_project.ml.train_cod import train_cod_model
from tests.fakes import (
    FakeAtoScorer,
    FakeCodScorer,
    FakeDowntimeFlagStore,
    FakePgStateStore,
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
    dedup: WebhookDedupPort = FakeWebhookDedupStore()
    assert dedup.claim_if_unseen("RAZORPAY", "evt_1") is True
    assert dedup.claim_if_unseen("RAZORPAY", "evt_1") is False
    assert dedup.claim_if_unseen("CASHFREE", "evt_1") is True
