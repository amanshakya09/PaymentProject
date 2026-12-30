"""CI-safe tests for GET /radar XSS-safe HTML and Shadow Model v2 evaluation gates."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from scripts.bootstrap_demo_models import bootstrap_demo_artifacts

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
from payment_project.ml.shadow_eval import (
    ShadowGateConfig,
    run_shadow_evaluation,
)
from payment_project.ml.shadow_eval import main as shadow_eval_main
from payment_project.ml.train_ato import train_ato_model
from payment_project.ml.train_cod import train_cod_model
from tests.fakes import (
    FakeAtoScorer,
    FakeClickHouseClient,
    FakeCodScorer,
    FakeRedisClient,
    FakeSqlPool,
)
from tests.unit.test_ato_guard import _write_synthetic_paysim_parquet
from tests.unit.test_cod_gatekeeper import _write_synthetic_cod_orders_parquet


def test_fresh_clone_demo_bootstrap_creates_valid_artifacts(tmp_path: Path) -> None:
    """Verify optional fresh-clone demo bootstrap generates valid NPCI + ONNX files."""
    out_dir = tmp_path / "processed"
    bootstrap_demo_artifacts(out_dir)
    assert (out_dir / "npci" / "npci_remitter_banks.parquet").is_file()
    assert (out_dir / "models" / "ato_lgbm_v1.onnx").is_file()
    assert (out_dir / "models" / "cod_rto_lgbm_v1.onnx").is_file()


def test_radar_ui_serves_safe_dom_html_without_innerhtml() -> None:
    """Verify GET /radar returns HTML polling /v1/radar/banks using textContent cleanly."""
    prior = BetaPrior(99.0, 1.0, 0.01, 0.90, "test_npci")
    priors = NpciPriorStore({"state bank of india": prior}, ecosystem_default=prior)
    redis_store = RedisFeatureStore(FakeRedisClient())
    pg_repo = PostgresPaymentRepository(FakeSqlPool())
    ch_repo = ClickHouseTelemetryRepo(FakeClickHouseClient())
    router = SmartGatewayRouter(priors, redis_store, downtime_store=redis_store, seed=1)
    container = AppContainer(
        settings=Settings(),
        prior_store=priors,
        ato_onnx_loaded=True,
        cod_onnx_loaded=True,
        evaluate_use_case=EvaluatePaymentUseCase(
            router, AtoGuard(FakeAtoScorer()), CodGatekeeper(FakeCodScorer()), persistence=pg_repo
        ),
        webhook_use_cases={},
        telemetry_reader=ch_repo,
        redis_ping=redis_store.ping,
        postgres_ping=pg_repo.ping,
    )
    with TestClient(create_app(container_override=container)) as client:
        resp = client.get("/radar")
        assert resp.status_code == 200
        html = resp.text
        assert "/v1/radar/banks" in html
        assert "textContent" in html
        assert "innerHTML" not in html
        assert "outerHTML" not in html


def test_shadow_model_v2_harness_promote_and_reject_gates(tmp_path: Path) -> None:
    """Exercise Shadow Model v2 against ATO and COD synthetic ONNX models cleanly in CI."""
    # 1. ATO Champion v1 vs Challenger v2
    ato_pq = tmp_path / "paysim.parquet"
    ato_v1 = tmp_path / "models" / "ato_v1.onnx"
    ato_v2 = tmp_path / "models" / "ato_v2.onnx"
    _write_synthetic_paysim_parquet(ato_pq)
    train_ato_model(ato_pq, ato_v1, n_estimators=20, num_leaves=7)

    ato_shadow = run_shadow_evaluation(
        dataset="ato",
        parquet_path=ato_pq,
        champion_onnx_path=ato_v1,
        challenger_onnx_path=ato_v2,
    )
    assert ato_v2.is_file()
    assert 0.0 <= ato_shadow.spearman_corr <= 1.0
    assert ato_shadow.verdict == "PROMOTE"

    # Strict gate forcing rejection when unrealistic lift / flip constraints fail
    rejected_ato = run_shadow_evaluation(
        dataset="ato",
        parquet_path=ato_pq,
        champion_onnx_path=ato_v1,
        challenger_onnx_path=ato_v2,
        gate_config=ShadowGateConfig(min_pr_auc_delta=0.90, max_latency_overhead_ms=0.0001),
    )
    assert rejected_ato.verdict == "REJECT"
    assert any("PR-AUC regressed" in r for r in rejected_ato.reasons)

    # 2. COD Champion v1 vs Challenger v2 + CLI entrypoint coverage
    cod_pq = tmp_path / "cod_orders.parquet"
    cod_v1 = tmp_path / "models" / "cod_v1.onnx"
    cod_v2 = tmp_path / "models" / "cod_v2.onnx"
    _write_synthetic_cod_orders_parquet(cod_pq)
    train_cod_model(cod_pq, cod_v1, n_estimators=20, num_leaves=7)

    cod_shadow = run_shadow_evaluation(
        dataset="cod",
        parquet_path=cod_pq,
        champion_onnx_path=cod_v1,
        challenger_onnx_path=cod_v2,
    )
    assert cod_v2.is_file()
    assert 0.0 <= cod_shadow.action_flip_rate_pct <= 100.0
    assert cod_shadow.verdict in {"PROMOTE", "REJECT"}

    shadow_eval_main(
        [
            "--dataset",
            "cod",
            "--parquet",
            str(cod_pq),
            "--champion-onnx",
            str(cod_v1),
            "--challenger-onnx",
            str(cod_v2),
        ]
    )
