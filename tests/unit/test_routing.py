"""CI-safe unit tests for Pillar 1 Hexagonal routing, priors calibration, CUSUM, and simulator."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import duckdb
import pytest
from pydantic import ValidationError

from payment_project.adapters.cache.in_memory_store import InMemoryPgStateStore
from payment_project.domain.models import (
    BankDowntimeEvent,
    BetaPrior,
    CusumConfig,
    CusumState,
    RouterConfig,
    RoutingContext,
)
from payment_project.domain.routing import (
    NpciPriorStore,
    SmartGatewayRouter,
    breaker_status,
    evaluate_corridor_breaker,
    is_downtime_event_active,
    update_cusum_state,
)
from payment_project.ml.fit_npci_priors import calibrate_priors_from_npci_parquet
from payment_project.ml.simulate_routing import main as simulator_main
from payment_project.ml.simulate_routing import run_routing_benchmark


def _write_synthetic_npci_parquets(out_dir: Path) -> None:
    """Create minimal synthetic NPCI Parquet files for CI-safe prior calibration tests."""
    out_dir.mkdir(parents=True, exist_ok=True)
    conn = duckdb.connect(":memory:")
    try:
        conn.execute(
            """
            CREATE TEMP TABLE rem (
                report_month DATE,
                bank_canonical VARCHAR,
                total_volume_mn DOUBLE,
                approved_rate DOUBLE,
                td_rate DOUBLE
            )
            """
        )
        conn.executemany(
            "INSERT INTO rem VALUES (?, ?, ?, ?, ?)",
            [
                (date(2026, 9, 1), "State Bank of India", 6700.0, 0.90, 0.004),
                (date(2026, 10, 1), "State Bank of India", 7160.0, 0.8918, 0.0109),
                (date(2026, 10, 1), "HDFC Bank Ltd.", 1858.0, 0.9266, 0.0005),
                (date(2026, 10, 1), "ICICI Bank Ltd.", 1200.0, 0.92, 0.002),
            ],
        )
        conn.table("rem").to_parquet(str(out_dir / "npci_remitter_banks.parquet"))

        conn.execute(
            """
            CREATE TEMP TABLE psp (
                report_month DATE,
                psp_role VARCHAR,
                psp_canonical VARCHAR,
                total_volume_mn DOUBLE,
                approved_rate DOUBLE,
                td_rate DOUBLE
            )
            """
        )
        conn.executemany(
            "INSERT INTO psp VALUES (?, ?, ?, ?, ?, ?)",
            [
                (date(2026, 10, 1), "PAYEE", "Nsdl Payments Bank Limited", 389.0, 0.4288, 0.0013),
                (date(2026, 10, 1), "PAYEE", "State Bank of India", 1279.0, 0.955, 0.002),
            ],
        )
        conn.table("psp").to_parquet(str(out_dir / "npci_psp_performance.parquet"))

        conn.execute("CREATE TEMP TABLE cb (bank_code VARCHAR, bank_canonical VARCHAR)")
        conn.executemany(
            "INSERT INTO cb VALUES (?, ?)",
            [("SBI", "State Bank of India"), ("HDF", "HDFC Bank Ltd.")],
        )
        conn.table("cb").to_parquet(str(out_dir / "npci_chargebacks.parquet"))
    finally:
        conn.close()


def test_npci_prior_calibration_aliases_and_fallback(tmp_path: Path) -> None:
    """Verify recency weighting, PSP backfill, bank-code resolution, and cold-start fallback."""
    npci_dir = tmp_path / "npci"
    _write_synthetic_npci_parquets(npci_dir)

    store = calibrate_priors_from_npci_parquet(npci_dir, prior_strength=100.0, monthly_decay=0.5)
    assert store.bank_count == 4  # 3 remitter banks + NSDL backfilled from PSP

    sbi = store.get_prior("SBI")
    assert 0.007 < sbi.baseline_td_rate < 0.0105
    assert sbi.alpha_0 + sbi.beta_0 == pytest.approx(100.0, abs=1e-4)

    hdfc = store.get_prior("HDF")
    assert hdfc.baseline_td_rate == pytest.approx(0.0005)

    nsdl = store.get_prior("NSDL")
    assert nsdl.baseline_td_rate == pytest.approx(0.0013)
    assert nsdl.baseline_approved_rate == pytest.approx(0.4288)

    unknown = store.get_prior("UNKNOWN_BANK")
    assert unknown == store.ecosystem_default

    missing_store = calibrate_priors_from_npci_parquet(tmp_path / "missing")
    assert missing_store.bank_count == 0
    assert missing_store.get_prior("SBI") == missing_store.ecosystem_default


def test_cusum_ignores_business_declines_and_recovers_via_half_open() -> None:
    """Verify BD outcomes never accumulate CUSUM while TD spikes trip, cool down, and recover."""
    cfg = CusumConfig(
        slack=0.05,
        threshold_h=2.5,
        cooldown_seconds=30.0,
        half_open_successes_to_close=2,
    )
    state = CusumState(mu_0=0.01)

    for idx in range(100):
        state = update_cusum_state(state, "BD", now_ts=100.0 + idx, config=cfg)
    assert state.s_pos == 0.0
    assert state.tripped is False
    assert breaker_status(state, now_ts=200.0) == "CLOSED"

    state = update_cusum_state(state, "TD", now_ts=201.0, config=cfg)
    assert state.tripped is False
    state = update_cusum_state(state, "TD", now_ts=202.0, config=cfg)
    assert state.tripped is False
    state = update_cusum_state(state, "TD", now_ts=203.0, config=cfg)
    assert state.tripped is True
    assert breaker_status(state, now_ts=210.0) == "OPEN"
    assert breaker_status(state, now_ts=233.0) == "HALF_OPEN"

    state = update_cusum_state(state, "TD", now_ts=233.0, config=cfg)
    assert breaker_status(state, now_ts=240.0) == "OPEN"

    state = update_cusum_state(state, "OK", now_ts=263.0, config=cfg)
    assert breaker_status(state, now_ts=263.5) == "HALF_OPEN"
    state = update_cusum_state(state, "OK", now_ts=264.0, config=cfg)
    assert state.tripped is False
    assert state.s_pos == 0.0
    assert breaker_status(state, now_ts=264.0) == "CLOSED"


def test_multi_signal_circuit_breaker_downtime_rules() -> None:
    """Verify only in-window ACTIVE downtime events trip Signal A alongside CUSUM."""
    now = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
    active_ev = BankDowntimeEvent(
        provider="RAZORPAY",
        external_downtime_id="down_1",
        status="ACTIVE",
        severity="HIGH",
        payment_method="UPI",
        issuer_bank_code="SBI",
        window_start=now - timedelta(minutes=5),
        window_end=now + timedelta(minutes=15),
        provider_updated_at=now,
    )
    scheduled_ev = BankDowntimeEvent(
        provider="CASHFREE",
        external_downtime_id="alert_2",
        status="SCHEDULED",
        severity="MEDIUM",
        payment_method="UPI",
        issuer_bank_code="HDFC",
        window_start=now + timedelta(hours=1),
        window_end=now + timedelta(hours=2),
        provider_updated_at=now,
    )

    assert is_downtime_event_active(active_ev, now=now) is True
    assert is_downtime_event_active(scheduled_ev, now=now) is False
    assert (
        evaluate_corridor_breaker(CusumState(mu_0=0.01), now_ts=100.0, downtime_active=True)
        == "OPEN"
    )
    assert (
        evaluate_corridor_breaker(CusumState(mu_0=0.01), now_ts=100.0, downtime_active=False)
        == "CLOSED"
    )


def test_smart_router_avoids_tripped_pg_and_handles_all_tripped_fallback() -> None:
    """Verify router avoids OPEN PGs, handles all-tripped fallback, and validates input."""
    prior = BetaPrior(
        alpha_0=99.0,
        beta_0=1.0,
        baseline_td_rate=0.01,
        baseline_approved_rate=0.90,
        source="test",
    )
    priors = NpciPriorStore({"state bank of india": prior}, ecosystem_default=prior)
    store = InMemoryPgStateStore()
    router = SmartGatewayRouter(
        priors,
        store,
        config=RouterConfig(
            live_window_cap=50.0,
            cusum=CusumConfig(
                slack=0.05,
                threshold_h=2.0,
                cooldown_seconds=60.0,
                half_open_probe_prob=0.0,
            ),
        ),
        seed=7,
    )
    ctx = RoutingContext(
        payment_rail="UPI",
        issuer_bank_code="SBI",
        amount_paise=250_000,
        candidate_pgs=("RAZORPAY", "CASHFREE", "PAYU"),
        pincode_prefix="560",
    )

    for i in range(3):
        router.record_outcome("RAZORPAY", ctx, "TD", now_ts=100.0 + i)

    decision = router.select_gateway(ctx, now_ts=110.0)
    assert "RAZORPAY" in decision.cusum_tripped_pgs
    assert decision.selected_pg in {"CASHFREE", "PAYU"}
    assert decision.all_pgs_tripped_fallback is False

    for i in range(3):
        router.record_outcome("CASHFREE", ctx, "TD", now_ts=110.0 + i)
        router.record_outcome("PAYU", ctx, "TD", now_ts=110.0 + i)

    emergency = router.select_gateway(ctx, now_ts=115.0)
    assert emergency.all_pgs_tripped_fallback is True
    assert len(emergency.ranked_pgs) == 3

    ho_decision = router.select_gateway(ctx, now_ts=165.0)
    assert ho_decision.half_open_probed_pg is not None

    with pytest.raises(ValidationError):
        RoutingContext(
            payment_rail="UPI",
            issuer_bank_code="SBI",
            amount_paise=-1,
            candidate_pgs=("RAZORPAY",),
        )


def test_routing_simulator_beats_baselines_and_cli(tmp_path: Path) -> None:
    """Verify CUSUM + Thompson Sampling outperforms baselines with zero BD false trips."""
    npci_dir = tmp_path / "npci"
    _write_synthetic_npci_parquets(npci_dir)

    results = run_routing_benchmark(npci_dir, tx_per_phase=250, seed=42)
    by_policy = {r.policy: r for r in results}

    rr = by_policy["round_robin"]
    naive = by_policy["naive_total_decline_breaker"]
    ts = by_policy["cusum_thompson_sampling"]

    assert ts.tech_success_rate_pct > rr.tech_success_rate_pct
    assert ts.outage_window_td_count < rr.outage_window_td_count
    assert ts.bd_surge_false_trips == 0
    assert naive.bd_surge_false_trips > 0

    simulator_main(["--npci-dir", str(npci_dir), "--tx-per-phase", "50", "--seed", "7"])
