"""CI-safe tests for the Phase 5 concurrent load & Redis chaos benchmark harness."""

from __future__ import annotations

import asyncio
from collections import Counter
from pathlib import Path

import httpx
from benchmarks.load_benchmark import (
    build_realistic_payload,
    render_benchmark_markdown,
    run_load_benchmark,
)

from payment_project.adapters.cache import RedisFeatureStore
from payment_project.adapters.db import ClickHouseTelemetryRepo, PostgresPaymentRepository
from payment_project.application import EvaluatePaymentUseCase
from payment_project.config import Settings
from payment_project.dependencies import AppContainer
from payment_project.domain.cod import CodGatekeeper
from payment_project.domain.fraud import AtoGuard
from payment_project.domain.models import BetaPrior
from payment_project.domain.routing import NpciPriorStore, SmartGatewayRouter
from payment_project.main import create_app
from tests.fakes import (
    FakeAtoScorer,
    FakeClickHouseClient,
    FakeCodScorer,
    FakeRedisClient,
    FakeSqlPool,
)


def _make_asgi_app(*, redis_up: bool) -> httpx.ASGITransport:
    prior = BetaPrior(99.0, 1.0, 0.01, 0.90, "bench_test_npci")
    priors = NpciPriorStore({"state bank of india": prior}, ecosystem_default=prior)
    redis_store = RedisFeatureStore(FakeRedisClient(simulate_timeout=not redis_up))
    pg_repo = PostgresPaymentRepository(FakeSqlPool())
    ch_repo = ClickHouseTelemetryRepo(FakeClickHouseClient())
    router = SmartGatewayRouter(priors, redis_store, downtime_store=redis_store, seed=7)
    eval_uc = EvaluatePaymentUseCase(
        router,
        AtoGuard(FakeAtoScorer()),
        CodGatekeeper(FakeCodScorer()),
        persistence=pg_repo,
    )
    container = AppContainer(
        settings=Settings(),
        prior_store=priors,
        ato_onnx_loaded=True,
        cod_onnx_loaded=True,
        evaluate_use_case=eval_uc,
        webhook_use_cases={},
        telemetry_reader=ch_repo,
        redis_ping=redis_store.ping,
        postgres_ping=pg_repo.ping,
    )
    return httpx.ASGITransport(app=create_app(container_override=container))


def test_payload_mix_uniqueness_and_benchmark_harness(tmp_path: Path) -> None:
    """Verify 50/30/20 traffic mix, unique hashes, multi-tier latency stats, and Redis chaos."""
    payloads = [build_realistic_payload(i, run_tag="ut") for i in range(40)]
    rails = Counter(str(p["payment_rail"]) for p in payloads)
    assert rails == {"UPI": 20, "CARD": 12, "COD": 8}
    assert len({str(p["order_hash"]) for p in payloads}) == 40
    assert len({str(p["account_hash"]) for p in payloads}) == 40
    assert len({str(p["device_hash"]) for p in payloads}) == 40

    report = asyncio.run(
        run_load_benchmark(
            base_url="http://testserver",
            warmup_requests=5,
            concurrency_levels=(2, 5),
            requests_per_level=10,
            chaos_requests=10,
            chaos_concurrency=2,
            transport=_make_asgi_app(redis_up=True),
            chaos_transport=_make_asgi_app(redis_up=False),
        )
    )
    assert len(report.tiers) == 2
    for tier in report.tiers:
        assert tier.error_count == 0
        assert tier.status_counts == {200: 10}
        assert tier.degraded_count == 0
        assert tier.p50_ms <= tier.p95_ms <= tier.p99_ms

    assert report.chaos_tier is not None
    assert report.chaos_tier.status_counts == {200: 10}
    # 50% UPI + 30% Card = 80% hit Q3 Redis (degraded=True); 20% COD runs Q1 locally (unaffected).
    assert report.chaos_tier.degraded_count == 8

    md = render_benchmark_markdown(report)
    out_md = tmp_path / "bench.md"
    out_md.write_text(md, encoding="utf-8")
    assert "chaos_redis_down" in out_md.read_text(encoding="utf-8")
    assert "50% UPI / 30% Card / 20% COD" in md
