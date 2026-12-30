"""Shadow Evaluation + SRP: Compares Champion v1 vs. Challenger v2 ONNX against promotion gates."""

from __future__ import annotations

import argparse
import json
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Literal

import lightgbm as lgb
import numpy as np
from numpy.typing import NDArray
from onnxmltools import convert_lightgbm
from onnxmltools.convert.common.data_types import FloatTensorType
from pydantic import BaseModel, ConfigDict

from payment_project.adapters.ml.onnx_inference import AtoOnnxScorer, CodOnnxScorer
from payment_project.domain.cod import COD_MODEL_FEATURES
from payment_project.domain.evaluation import (
    calibrate_threshold_at_fpr,
    evaluate_at_threshold,
)
from payment_project.domain.fraud import ATO_MODEL_FEATURES
from payment_project.domain.models import AtoModelMetadata, CodModelMetadata
from payment_project.ml.train_ato import (
    _load_eligible_arrays as _load_ato_arrays,
)
from payment_project.ml.train_ato import (
    _resolve_chronological_cutoffs as _resolve_ato_cutoffs,
)
from payment_project.ml.train_cod import (
    _load_eligible_cod_arrays as _load_cod_arrays,
)
from payment_project.ml.train_cod import (
    _resolve_chronological_cutoffs as _resolve_cod_cutoffs,
)


class ShadowGateConfig(BaseModel):
    """Deterministic promotion thresholds protecting PR-AUC, Recall, stability, and latency."""

    model_config = ConfigDict(frozen=True)

    min_pr_auc_delta: float = 0.0
    min_recall_delta: float = 0.0
    max_brier_degradation: float = 0.005
    max_latency_overhead_ms: float = 5.0
    min_spearman_corr: float = 0.70
    max_action_flip_rate_pct: float = 15.0
    require_metric_improvement: bool = False


class ShadowComparisonResult(BaseModel):
    """Side-by-side offline/replay comparison between Champion v1 and Challenger v2 ONNX."""

    model_config = ConfigDict(frozen=True)

    dataset: Literal["ato", "cod"]
    champion_version: str
    challenger_version: str
    eval_rows: int
    positive_rows: int
    target_fpr: float
    spearman_corr: float
    action_flip_count: int
    action_flip_rate_pct: float
    champion_pr_auc: float
    challenger_pr_auc: float
    pr_auc_delta: float
    champion_recall_at_fpr: float
    challenger_recall_at_fpr: float
    recall_delta: float
    champion_brier: float
    challenger_brier: float
    brier_delta: float
    champion_avg_latency_ms: float
    challenger_avg_latency_ms: float
    challenger_p99_latency_ms: float
    latency_overhead_ms: float
    verdict: Literal["PROMOTE", "REJECT"]
    reasons: tuple[str, ...]


def _average_ranks(values: NDArray[np.float64]) -> NDArray[np.float64]:
    """Compute exact 1-based average ranks with tie handling in pure NumPy."""
    n = len(values)
    order = np.argsort(values, kind="mergesort")
    sorted_vals = values[order]
    ranks_sorted = np.empty(n, dtype=np.float64)
    idx = 0
    while idx < n:
        end = idx + 1
        while end < n and sorted_vals[end] == sorted_vals[idx]:
            end += 1
        avg_rank = 0.5 * ((idx + 1) + end)
        ranks_sorted[idx:end] = avg_rank
        idx = end
    ranks = np.empty(n, dtype=np.float64)
    ranks[order] = ranks_sorted
    return ranks


def compute_spearman_correlation(
    scores_a: NDArray[np.float64],
    scores_b: NDArray[np.float64],
) -> float:
    """Compute Spearman rank correlation between champion and challenger probability vectors."""
    if len(scores_a) != len(scores_b) or len(scores_a) < 2:
        return 0.0
    ra = _average_ranks(scores_a)
    rb = _average_ranks(scores_b)
    da = ra - float(np.mean(ra))
    db = rb - float(np.mean(rb))
    denom = float(np.sqrt(np.sum(da * da) * np.sum(db * db)))
    if denom <= 1e-12:
        return 0.0
    return float(max(-1.0, min(1.0, float(np.sum(da * db)) / denom)))


def _measure_onnx_latency(
    scorer: AtoOnnxScorer | CodOnnxScorer,
    x_eval: NDArray[np.float32],
    *,
    sample_rows: int = 128,
    repeats: int = 25,
) -> tuple[float, float]:
    """Measure average and p99 per-batch ONNX inference runtime latency in milliseconds."""
    subset = x_eval[: min(len(x_eval), max(1, sample_rows))]
    # Warm up ONNX Runtime buffers once before timing.
    scorer.predict_batch(subset[:1])
    timings_ms: list[float] = []
    for _ in range(max(1, repeats)):
        t0 = time.perf_counter()
        scorer.predict_batch(subset)
        timings_ms.append((time.perf_counter() - t0) * 1000.0)
    sorted_ms = sorted(timings_ms)
    avg_ms = sum(sorted_ms) / len(sorted_ms)
    p99_idx = min(len(sorted_ms) - 1, int(0.99 * (len(sorted_ms) - 1)))
    return round(avg_ms, 4), round(sorted_ms[p99_idx], 4)


def _evaluate_gate_verdict(
    *,
    spearman_corr: float,
    action_flip_rate_pct: float,
    pr_auc_delta: float,
    recall_delta: float,
    brier_delta: float,
    latency_overhead_ms: float,
    config: ShadowGateConfig,
) -> tuple[Literal["PROMOTE", "REJECT"], tuple[str, ...]]:
    """Evaluate deterministic Challenger v2 promotion/rejection gate invariants."""
    reasons: list[str] = []
    if pr_auc_delta < config.min_pr_auc_delta - 1e-9:
        reasons.append(f"PR-AUC regressed ({pr_auc_delta:+.6f} < {config.min_pr_auc_delta:+.6f})")
    if recall_delta < config.min_recall_delta - 1e-9:
        reasons.append(
            f"Recall @ FPR regressed ({recall_delta:+.6f} < {config.min_recall_delta:+.6f})"
        )
    if brier_delta > config.max_brier_degradation + 1e-9:
        reasons.append(
            f"Brier calibration degraded ({brier_delta:+.6f} > +{config.max_brier_degradation:.4f})"
        )
    if latency_overhead_ms > config.max_latency_overhead_ms:
        reasons.append(
            f"ONNX inference overhead exceeded budget ({latency_overhead_ms:.3f}ms > "
            f"{config.max_latency_overhead_ms:.3f}ms)"
        )
    if spearman_corr < config.min_spearman_corr:
        reasons.append(
            f"Spearman rank stability below floor ({spearman_corr:.4f} < "
            f"{config.min_spearman_corr:.2f})"
        )
    if action_flip_rate_pct > config.max_action_flip_rate_pct:
        reasons.append(
            f"Action flip rate exceeded cap ({action_flip_rate_pct:.2f}% > "
            f"{config.max_action_flip_rate_pct:.2f}%)"
        )
    if config.require_metric_improvement and pr_auc_delta <= 0.0 and recall_delta <= 0.0:
        reasons.append("Challenger showed zero PR-AUC or Recall lift over Champion.")

    if reasons:
        return "REJECT", tuple(reasons)
    return "PROMOTE", ("All offline quality, calibration, stability, and latency gates passed.",)


def train_challenger_onnx(
    *,
    dataset: Literal["ato", "cod"],
    x_train: NDArray[np.float32],
    y_train: NDArray[np.int32],
    x_val: NDArray[np.float32],
    y_val: NDArray[np.int32],
    challenger_onnx_path: Path,
    model_version: str = "challenger_lgbm_v2",
    n_estimators: int = 350,
    learning_rate: float = 0.03,
    num_leaves: int = 15,
    max_depth: int = 5,
    reg_lambda: float = 10.0,
    random_state: int = 99,
) -> Path:
    """Train an alternate-hyperparameter Challenger v2 LightGBM model and export ONNX."""
    pos_train = int(np.sum(y_train == 1))
    neg_train = int(np.sum(y_train == 0))
    scale_weight = (
        min(25.0, max(1.0, float(np.sqrt(max(neg_train, 1) / max(pos_train, 1)))))
        if dataset == "ato"
        else 1.0
    )
    feature_names = ATO_MODEL_FEATURES if dataset == "ato" else COD_MODEL_FEATURES
    eval_metric = "average_precision" if dataset == "ato" else "binary_logloss"

    clf = lgb.LGBMClassifier(
        objective="binary",
        n_estimators=n_estimators,
        learning_rate=learning_rate,
        num_leaves=num_leaves,
        max_depth=max_depth,
        min_child_samples=max(1, min(100, len(x_train) // 40)),
        reg_lambda=reg_lambda,
        subsample=0.85,
        subsample_freq=1,
        colsample_bytree=0.85,
        scale_pos_weight=scale_weight,
        random_state=random_state,
        n_jobs=-1,
        verbose=-1,
    )
    clf.fit(
        x_train,
        y_train,
        eval_X=x_val,
        eval_y=y_val,
        eval_metric=eval_metric,
        callbacks=[lgb.early_stopping(stopping_rounds=30, verbose=False)],
    )

    challenger_onnx_path.parent.mkdir(parents=True, exist_ok=True)
    onnx_model = convert_lightgbm(
        clf,
        initial_types=[("float_input", FloatTensorType([None, len(feature_names)]))],
        zipmap=False,
    )
    challenger_onnx_path.write_bytes(onnx_model.SerializeToString())

    if dataset == "ato":
        probe_ato = AtoOnnxScorer(
            challenger_onnx_path,
            AtoModelMetadata(
                model_version=model_version,
                feature_names=ATO_MODEL_FEATURES,
                block_threshold=0.9,
                step_up_threshold=0.5,
            ),
        )
        val_scores = probe_ato.predict_batch(x_val)
        block_thr = min(
            1.0,
            max(0.0, calibrate_threshold_at_fpr(y_val, val_scores, target_fpr=0.001)),
        )
        step_thr = min(
            block_thr,
            max(0.0, calibrate_threshold_at_fpr(y_val, val_scores, target_fpr=0.005)),
        )
        meta_json = AtoModelMetadata(
            model_version=model_version,
            feature_names=ATO_MODEL_FEATURES,
            block_threshold=block_thr,
            step_up_threshold=step_thr,
        ).model_dump_json(indent=2)
    else:
        probe_cod = CodOnnxScorer(
            challenger_onnx_path,
            CodModelMetadata(
                model_version=model_version,
                feature_names=COD_MODEL_FEATURES,
                force_prepaid_threshold=0.5,
            ),
        )
        val_scores = probe_cod.predict_batch(x_val)
        cod_thr = min(1.0, max(0.0, calibrate_threshold_at_fpr(y_val, val_scores, target_fpr=0.05)))
        meta_json = CodModelMetadata(
            model_version=model_version,
            feature_names=COD_MODEL_FEATURES,
            force_prepaid_threshold=cod_thr,
        ).model_dump_json(indent=2)

    challenger_onnx_path.with_suffix(".meta.json").write_text(meta_json + "\n", encoding="utf-8")
    return challenger_onnx_path


def evaluate_shadow_pair(
    *,
    dataset: Literal["ato", "cod"],
    champion: AtoOnnxScorer | CodOnnxScorer,
    challenger: AtoOnnxScorer | CodOnnxScorer,
    x_test: NDArray[np.float32],
    y_test: NDArray[np.int32],
    target_fpr: float,
    gate_config: ShadowGateConfig | None = None,
) -> ShadowComparisonResult:
    """Compare Champion v1 vs. Challenger v2 predictions and latency on identical test features."""
    cfg = gate_config or ShadowGateConfig()
    champ_scores = champion.predict_batch(x_test)
    chal_scores = challenger.predict_batch(x_test)

    if isinstance(champion, AtoOnnxScorer) and isinstance(challenger, AtoOnnxScorer):
        champ_thr = champion.metadata.block_threshold
        chal_thr = challenger.metadata.block_threshold
        champ_actions = np.where(
            champ_scores >= champ_thr,
            2,
            np.where(champ_scores >= champion.metadata.step_up_threshold, 1, 0),
        )
        chal_actions = np.where(
            chal_scores >= chal_thr,
            2,
            np.where(chal_scores >= challenger.metadata.step_up_threshold, 1, 0),
        )
    elif isinstance(champion, CodOnnxScorer) and isinstance(challenger, CodOnnxScorer):
        champ_thr = champion.metadata.force_prepaid_threshold
        chal_thr = challenger.metadata.force_prepaid_threshold
        champ_actions = (champ_scores >= champ_thr).astype(np.int32)
        chal_actions = (chal_scores >= chal_thr).astype(np.int32)
    else:
        raise TypeError("Champion and Challenger scorers must belong to the same pillar type.")

    champ_metrics = evaluate_at_threshold(
        y_test, champ_scores, threshold=champ_thr, target_fpr=target_fpr
    )
    chal_metrics = evaluate_at_threshold(
        y_test, chal_scores, threshold=chal_thr, target_fpr=target_fpr
    )

    spearman = compute_spearman_correlation(champ_scores, chal_scores)
    flip_count = int(np.sum(champ_actions != chal_actions))
    flip_rate_pct = (flip_count / max(1, len(y_test))) * 100.0

    champ_avg_ms, _ = _measure_onnx_latency(champion, x_test)
    chal_avg_ms, chal_p99_ms = _measure_onnx_latency(challenger, x_test)
    overhead_ms = chal_avg_ms - champ_avg_ms

    pr_delta = chal_metrics.pr_auc - champ_metrics.pr_auc
    rec_delta = chal_metrics.recall_at_target_fpr - champ_metrics.recall_at_target_fpr
    brier_delta = chal_metrics.brier_score - champ_metrics.brier_score

    verdict, reasons = _evaluate_gate_verdict(
        spearman_corr=spearman,
        action_flip_rate_pct=flip_rate_pct,
        pr_auc_delta=pr_delta,
        recall_delta=rec_delta,
        brier_delta=brier_delta,
        latency_overhead_ms=overhead_ms,
        config=cfg,
    )

    return ShadowComparisonResult(
        dataset=dataset,
        champion_version=champion.metadata.model_version,
        challenger_version=challenger.metadata.model_version,
        eval_rows=len(y_test),
        positive_rows=int(np.sum(y_test == 1)),
        target_fpr=target_fpr,
        spearman_corr=round(spearman, 6),
        action_flip_count=flip_count,
        action_flip_rate_pct=round(flip_rate_pct, 4),
        champion_pr_auc=round(champ_metrics.pr_auc, 6),
        challenger_pr_auc=round(chal_metrics.pr_auc, 6),
        pr_auc_delta=round(pr_delta, 6),
        champion_recall_at_fpr=round(champ_metrics.recall_at_target_fpr, 6),
        challenger_recall_at_fpr=round(chal_metrics.recall_at_target_fpr, 6),
        recall_delta=round(rec_delta, 6),
        champion_brier=round(champ_metrics.brier_score, 6),
        challenger_brier=round(chal_metrics.brier_score, 6),
        brier_delta=round(brier_delta, 6),
        champion_avg_latency_ms=champ_avg_ms,
        challenger_avg_latency_ms=chal_avg_ms,
        challenger_p99_latency_ms=chal_p99_ms,
        latency_overhead_ms=round(overhead_ms, 4),
        verdict=verdict,
        reasons=reasons,
    )


def run_shadow_evaluation(
    *,
    dataset: Literal["ato", "cod"],
    parquet_path: Path,
    champion_onnx_path: Path,
    challenger_onnx_path: Path,
    train_challenger_if_missing: bool = True,
    gate_config: ShadowGateConfig | None = None,
) -> ShadowComparisonResult:
    """Load chronological test slice, train Challenger v2 if needed, and return gate verdict."""
    if dataset == "ato":
        steps, x_all, y_all = _load_ato_arrays(parquet_path)
        t_cut, v_cut = _resolve_ato_cutoffs(steps, None, None)
        train_mask = steps <= t_cut
        val_mask = (steps > t_cut) & (steps <= v_cut)
        test_mask = steps > v_cut
        target_fpr = 0.001
        v2_name = "ato_lgbm_v2_shadow"
    else:
        epochs, x_all, y_all = _load_cod_arrays(parquet_path)
        t_cut, v_cut = _resolve_cod_cutoffs(epochs, None, None)
        train_mask = epochs <= t_cut
        val_mask = (epochs > t_cut) & (epochs <= v_cut)
        test_mask = epochs > v_cut
        target_fpr = 0.05
        v2_name = "cod_rto_lgbm_v2_shadow"

    x_train, y_train = x_all[train_mask], y_all[train_mask]
    x_val, y_val = x_all[val_mask], y_all[val_mask]
    x_test, y_test = x_all[test_mask], y_all[test_mask]

    if not challenger_onnx_path.is_file():
        if not train_challenger_if_missing:
            raise FileNotFoundError(f"Challenger ONNX model not found: {challenger_onnx_path}")
        train_challenger_onnx(
            dataset=dataset,
            x_train=x_train,
            y_train=y_train,
            x_val=x_val,
            y_val=y_val,
            challenger_onnx_path=challenger_onnx_path,
            model_version=v2_name,
        )

    champion = (
        AtoOnnxScorer.from_model_dir(champion_onnx_path)
        if dataset == "ato"
        else CodOnnxScorer.from_model_dir(champion_onnx_path)
    )
    challenger = (
        AtoOnnxScorer.from_model_dir(challenger_onnx_path)
        if dataset == "ato"
        else CodOnnxScorer.from_model_dir(challenger_onnx_path)
    )
    return evaluate_shadow_pair(
        dataset=dataset,
        champion=champion,
        challenger=challenger,
        x_test=x_test,
        y_test=y_test,
        target_fpr=target_fpr,
        gate_config=gate_config,
    )


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Shadow Model v2 ONNX evaluation harness.")
    parser.add_argument("--dataset", choices=("ato", "cod"), required=True)
    parser.add_argument("--parquet", type=Path, required=True)
    parser.add_argument("--champion-onnx", type=Path, required=True)
    parser.add_argument("--challenger-onnx", type=Path, required=True)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> None:
    """CLI entrypoint running Shadow Model v2 evaluation and printing JSON gate verdict."""
    args = _parse_args(argv)
    res = run_shadow_evaluation(
        dataset=args.dataset,
        parquet_path=args.parquet,
        champion_onnx_path=args.champion_onnx,
        challenger_onnx_path=args.challenger_onnx,
    )
    print(json.dumps(res.model_dump(), indent=2))


if __name__ == "__main__":
    main()
