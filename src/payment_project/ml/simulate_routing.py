"""Offline Simulator + SRP: Benchmarks Pillar 1 policies across outage and BD-surge traffic."""

from __future__ import annotations

import argparse
import random
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from payment_project.adapters.cache.in_memory_store import InMemoryPgStateStore
from payment_project.domain.models import (
    CusumConfig,
    PaymentGateway,
    PaymentOutcome,
    PaymentRail,
    RouterConfig,
    RoutingContext,
)
from payment_project.domain.routing.bandit_router import NpciPriorStore, SmartGatewayRouter
from payment_project.ml.fit_npci_priors import calibrate_priors_from_npci_parquet

PolicyName = Literal[
    "round_robin",
    "greedy_empirical",
    "naive_total_decline_breaker",
    "cusum_thompson_sampling",
]
_PGS: tuple[PaymentGateway, ...] = ("RAZORPAY", "CASHFREE", "PAYU")


@dataclass(frozen=True)
class PolicyBenchmarkResult:
    """Evaluation metrics for one routing policy across the simulated traffic stream."""

    policy: PolicyName
    total_txns: int
    ok_count: int
    bd_count: int
    td_count: int
    tech_success_rate_pct: float
    outage_window_td_count: int
    bd_surge_false_trips: int
    recovery_phase_primary_share_pct: float


@dataclass(frozen=True)
class _SimEvent:
    """Deterministic traffic event with per-PG latent (bd_prob, td_prob)."""

    step_idx: int
    now_ts: float
    phase: Literal["baseline", "pg_outage", "bd_surge", "recovery"]
    bank_code: str
    rail: PaymentRail
    amount_paise: int
    pg_rates: dict[PaymentGateway, tuple[float, float]]


def _build_scenario_events(
    prior_store: NpciPriorStore,
    *,
    tx_per_phase: int = 400,
) -> list[_SimEvent]:
    """Generate a 4-phase scenario: baseline -> Razorpay outage -> NSDL BD surge -> recovery."""
    banks = ("SBI", "HDFC", "ICICI", "NSDL")
    events: list[_SimEvent] = []
    idx = 0

    for phase in ("baseline", "pg_outage", "bd_surge", "recovery"):
        for step in range(tx_per_phase):
            bank = (
                "SBI"
                if phase == "pg_outage"
                else ("NSDL" if phase == "bd_surge" else banks[step % len(banks)])
            )
            base_prior = prior_store.get_prior(bank)
            base_td = base_prior.baseline_td_rate
            base_bd = max(0.02, 1.0 - base_prior.baseline_approved_rate - base_td)

            pg_rates: dict[PaymentGateway, tuple[float, float]] = {
                "RAZORPAY": (base_bd, base_td),
                "CASHFREE": (base_bd, min(base_td * 1.15 + 0.001, 0.25)),
                "PAYU": (base_bd, min(base_td * 1.30 + 0.002, 0.25)),
            }

            if phase == "pg_outage":
                # Razorpay suffers severe 65% Technical Decline outage on SBI UPI.
                pg_rates["RAZORPAY"] = (base_bd, 0.65)
            elif phase == "bd_surge":
                # Customer Business Declines spike to 55% across all PGs; TD stays tiny!
                pg_rates["RAZORPAY"] = (0.55, 0.002)
                pg_rates["CASHFREE"] = (0.55, 0.003)
                pg_rates["PAYU"] = (0.55, 0.004)
            elif phase == "recovery":
                # Razorpay recovers completely and is once again the fastest/most reliable PG.
                pg_rates["RAZORPAY"] = (base_bd, 0.001)
                pg_rates["CASHFREE"] = (base_bd, 0.005)
                pg_rates["PAYU"] = (base_bd, 0.008)

            events.append(
                _SimEvent(
                    step_idx=idx,
                    now_ts=1_700_000_000.0 + idx * 1.0,
                    phase=phase,
                    bank_code=bank,
                    rail="UPI",
                    amount_paise=150_000 if (step % 5) else 6_000_000,
                    pg_rates=pg_rates,
                )
            )
            idx += 1
    return events


def _sample_outcome(rng: random.Random, bd_prob: float, td_prob: float) -> PaymentOutcome:
    """Draw a mutually exclusive OK, BD, or TD outcome."""
    u = rng.random()
    if u < td_prob:
        return "TD"
    if u < td_prob + bd_prob:
        return "BD"
    return "OK"


def _evaluate_policy(
    policy: PolicyName,
    events: Sequence[_SimEvent],
    prior_store: NpciPriorStore,
    *,
    seed: int,
) -> PolicyBenchmarkResult:
    """Simulate one policy on the shared event stream and collect routing metrics."""
    rng = random.Random(seed)  # nosec B311
    ok_cnt = 0
    bd_cnt = 0
    td_cnt = 0
    outage_td = 0
    bd_surge_false_trips = 0
    recovery_total = 0
    recovery_razorpay = 0

    emp_ok: dict[tuple[PaymentGateway, str], int] = {}
    emp_tot: dict[tuple[PaymentGateway, str], int] = {}
    naive_cooldown_until: dict[tuple[PaymentGateway, str], float] = {}
    naive_declines: dict[tuple[PaymentGateway, str], int] = {}

    router: SmartGatewayRouter | None = None
    if policy == "cusum_thompson_sampling":
        router = SmartGatewayRouter(
            prior_store,
            InMemoryPgStateStore(window_decay=0.985),
            config=RouterConfig(
                live_window_cap=200.0,
                cusum=CusumConfig(
                    slack=0.05,
                    threshold_h=3.0,
                    cooldown_seconds=60.0,
                    half_open_successes_to_close=2,
                    half_open_probe_prob=0.10,
                ),
            ),
            seed=seed,
        )

    for ev in events:
        decision_was_tripped = False
        if policy == "round_robin":
            chosen = _PGS[ev.step_idx % len(_PGS)]
        elif policy == "greedy_empirical":
            chosen = max(
                _PGS,
                key=lambda g: (
                    (emp_ok.get((g, ev.bank_code), 1) + 1) / (emp_tot.get((g, ev.bank_code), 1) + 2)
                ),
            )
        elif policy == "naive_total_decline_breaker":
            healthy = [
                g for g in _PGS if ev.now_ts >= naive_cooldown_until.get((g, ev.bank_code), 0.0)
            ]
            pool = healthy if healthy else list(_PGS)
            chosen = max(
                pool,
                key=lambda g: (
                    (emp_ok.get((g, ev.bank_code), 1) + 1) / (emp_tot.get((g, ev.bank_code), 1) + 2)
                ),
            )
        else:
            assert router is not None
            ctx = RoutingContext(
                payment_rail=ev.rail,
                issuer_bank_code=ev.bank_code,
                amount_paise=ev.amount_paise,
                candidate_pgs=_PGS,
            )
            decision = router.select_gateway(ctx, now_ts=ev.now_ts)
            chosen = decision.selected_pg
            decision_was_tripped = any(
                d.pg == chosen and d.breaker_state == "OPEN" for d in decision.pg_details
            )

        bd_prob, td_prob = ev.pg_rates[chosen]
        outcome = _sample_outcome(rng, bd_prob, td_prob)

        if outcome == "OK":
            ok_cnt += 1
        elif outcome == "BD":
            bd_cnt += 1
        else:
            td_cnt += 1
            if ev.phase == "pg_outage":
                outage_td += 1

        if ev.phase == "recovery":
            recovery_total += 1
            if chosen == "RAZORPAY":
                recovery_razorpay += 1

        # Update policy trackers.
        emp_tot[(chosen, ev.bank_code)] = emp_tot.get((chosen, ev.bank_code), 0) + 1
        if outcome != "TD":
            emp_ok[(chosen, ev.bank_code)] = emp_ok.get((chosen, ev.bank_code), 0) + 1

        if policy == "naive_total_decline_breaker":
            key = (chosen, ev.bank_code)
            if outcome in {"BD", "TD"}:
                naive_declines[key] = naive_declines.get(key, 0) + 1
                if naive_declines[key] >= 5:
                    naive_cooldown_until[key] = ev.now_ts + 60.0
                    naive_declines[key] = 0
                    if ev.phase == "bd_surge":
                        bd_surge_false_trips += 1
            else:
                naive_declines[key] = 0
        elif router is not None:
            ctx = RoutingContext(
                payment_rail=ev.rail,
                issuer_bank_code=ev.bank_code,
                amount_paise=ev.amount_paise,
                candidate_pgs=_PGS,
            )
            snap = router.record_outcome(chosen, ctx, outcome, now_ts=ev.now_ts)
            if ev.phase == "bd_surge" and not decision_was_tripped and snap.cusum.tripped:
                bd_surge_false_trips += 1

    total = len(events)
    tech_ok = total - td_cnt
    return PolicyBenchmarkResult(
        policy=policy,
        total_txns=total,
        ok_count=ok_cnt,
        bd_count=bd_cnt,
        td_count=td_cnt,
        tech_success_rate_pct=round((tech_ok / total) * 100.0, 2) if total else 0.0,
        outage_window_td_count=outage_td,
        bd_surge_false_trips=bd_surge_false_trips,
        recovery_phase_primary_share_pct=(
            round((recovery_razorpay / recovery_total) * 100.0, 2) if recovery_total else 0.0
        ),
    )


def run_routing_benchmark(
    npci_parquet_dir: Path,
    *,
    tx_per_phase: int = 400,
    seed: int = 42,
) -> tuple[PolicyBenchmarkResult, ...]:
    """Run all 4 routing policies across an identical non-stationary outage + BD-surge stream."""
    priors = calibrate_priors_from_npci_parquet(npci_parquet_dir)
    events = _build_scenario_events(priors, tx_per_phase=tx_per_phase)
    policies: tuple[PolicyName, ...] = (
        "round_robin",
        "greedy_empirical",
        "naive_total_decline_breaker",
        "cusum_thompson_sampling",
    )
    return tuple(_evaluate_policy(p, events, priors, seed=seed) for p in policies)


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for the Pillar 1 routing simulator."""
    parser = argparse.ArgumentParser(description="Benchmark Pillar 1 Multi-PG routing policies.")
    parser.add_argument(
        "--npci-dir",
        type=Path,
        default=Path("data/processed/npci"),
        help="Directory of cleaned NPCI Parquet files.",
    )
    parser.add_argument(
        "--tx-per-phase",
        type=int,
        default=400,
        help="Transactions per simulation phase (default: 400).",
    )
    parser.add_argument("--seed", type=int, default=42, help="Random seed (default: 42).")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> None:
    """CLI entrypoint for benchmarking Pillar 1 Multi-PG routing."""
    args = _parse_args(argv)
    results = run_routing_benchmark(args.npci_dir, tx_per_phase=args.tx_per_phase, seed=args.seed)
    for res in results:
        print(
            f"{res.policy:28s} | tech_sr={res.tech_success_rate_pct:6.2f}% | "
            f"total_td={res.td_count:4d} | outage_td={res.outage_window_td_count:4d} | "
            f"bd_false_trips={res.bd_surge_false_trips:3d} | "
            f"recovery_rzp={res.recovery_phase_primary_share_pct:6.2f}%"
        )


if __name__ == "__main__":
    main()
