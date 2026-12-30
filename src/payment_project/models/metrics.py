"""Honest evaluation metrics for severely imbalanced fraud and RTO models."""

from __future__ import annotations

import math

import numpy as np
from numpy.typing import NDArray
from pydantic import BaseModel, ConfigDict


class FraudEvalMetrics(BaseModel):
    """Imbalanced binary-classification evaluation summary anchored at strict FPR."""

    model_config = ConfigDict(frozen=True)

    total_rows: int
    positive_rows: int
    negative_rows: int
    positive_rate_pct: float
    pr_auc: float
    roc_auc: float
    brier_score: float
    target_fpr: float
    calibrated_threshold: float
    actual_fpr: float
    recall_at_target_fpr: float
    precision_at_target_fpr: float
    tp: int
    fp: int
    fn: int
    tn: int


def _average_precision_pure(y_true: NDArray[np.int32], y_score: NDArray[np.float64]) -> float:
    """Compute exact step-wise Precision-Recall AUC without requiring scikit-learn at runtime."""
    n_pos = int(np.sum(y_true == 1))
    if n_pos == 0:
        return 0.0
    order = np.argsort(-y_score, kind="mergesort")
    y_sorted = y_true[order]
    tp_cum = np.cumsum(y_sorted == 1, dtype=np.float64)
    ranks = np.arange(1, len(y_sorted) + 1, dtype=np.float64)
    precisions = tp_cum / ranks
    pos_mask = y_sorted == 1
    return float(np.sum(precisions[pos_mask]) / float(n_pos))


def _roc_auc_pure(y_true: NDArray[np.int32], y_score: NDArray[np.float64]) -> float:
    """Compute exact Mann-Whitney U ROC-AUC with average tie handling."""
    n_pos = int(np.sum(y_true == 1))
    n_neg = int(np.sum(y_true == 0))
    if n_pos == 0 or n_neg == 0:
        return 0.5
    order = np.argsort(y_score, kind="mergesort")
    y_sorted = y_true[order]
    s_sorted = y_score[order]

    # Assign average 1-based ranks across tied score groups.
    ranks = np.empty(len(s_sorted), dtype=np.float64)
    idx = 0
    n = len(s_sorted)
    while idx < n:
        end = idx + 1
        while end < n and s_sorted[end] == s_sorted[idx]:
            end += 1
        avg_rank = 0.5 * ((idx + 1) + end)
        ranks[idx:end] = avg_rank
        idx = end

    sum_pos_ranks = float(np.sum(ranks[y_sorted == 1]))
    u_stat = sum_pos_ranks - (n_pos * (n_pos + 1)) / 2.0
    return float(u_stat / float(n_pos * n_neg))


def calibrate_threshold_at_fpr(
    y_true: NDArray[np.int32],
    y_score: NDArray[np.float64],
    *,
    target_fpr: float = 0.001,
) -> float:
    """Find the lowest score threshold whose empirical negative FPR does not exceed target_fpr."""
    if not (0.0 < target_fpr < 1.0):
        raise ValueError("target_fpr must lie strictly inside (0.0, 1.0).")
    neg_scores = y_score[y_true == 0]
    if len(neg_scores) == 0:
        return 1.0

    neg_desc = np.sort(neg_scores)[::-1]
    max_fp = math.floor(target_fpr * len(neg_desc))
    if max_fp <= 0:
        return float(min(1.0 + 1e-6, float(neg_desc[0]) + 1e-6))

    # Respect exact tie boundaries so `y_score >= threshold` never exceeds max_fp negatives.
    cutoff_val = float(neg_desc[max_fp - 1])
    if max_fp < len(neg_desc) and float(neg_desc[max_fp]) == cutoff_val:
        higher_idx = np.where(neg_desc > cutoff_val)[0]
        if len(higher_idx) == 0:
            return float(min(1.0 + 1e-6, cutoff_val + 1e-6))
        return float(neg_desc[int(higher_idx[-1])])
    return cutoff_val


def evaluate_at_threshold(
    y_true: NDArray[np.int32],
    y_score: NDArray[np.float64],
    *,
    threshold: float,
    target_fpr: float = 0.001,
) -> FraudEvalMetrics:
    """Compute PR-AUC, ROC-AUC, Brier score, and confusion metrics at a fixed threshold."""
    if len(y_true) != len(y_score):
        raise ValueError("y_true and y_score must have the same length.")
    if len(y_true) == 0:
        raise ValueError("Cannot evaluate empty prediction arrays.")

    y_bin = y_true.astype(np.int32)
    scores = y_score.astype(np.float64)
    preds = scores >= threshold

    tp = int(np.sum((y_bin == 1) & preds))
    fp = int(np.sum((y_bin == 0) & preds))
    fn = int(np.sum((y_bin == 1) & (~preds)))
    tn = int(np.sum((y_bin == 0) & (~preds)))

    n_pos = tp + fn
    n_neg = fp + tn
    total = n_pos + n_neg

    actual_fpr = (fp / n_neg) if n_neg > 0 else 0.0
    recall = (tp / n_pos) if n_pos > 0 else 0.0
    precision = (tp / (tp + fp)) if (tp + fp) > 0 else 0.0
    brier = float(np.mean((scores - y_bin.astype(np.float64)) ** 2))

    return FraudEvalMetrics(
        total_rows=total,
        positive_rows=n_pos,
        negative_rows=n_neg,
        positive_rate_pct=round((n_pos / total) * 100.0, 4),
        pr_auc=round(_average_precision_pure(y_bin, scores), 6),
        roc_auc=round(_roc_auc_pure(y_bin, scores), 6),
        brier_score=round(brier, 6),
        target_fpr=target_fpr,
        calibrated_threshold=round(threshold, 8),
        actual_fpr=round(actual_fpr, 6),
        recall_at_target_fpr=round(recall, 6),
        precision_at_target_fpr=round(precision, 6),
        tp=tp,
        fp=fp,
        fn=fn,
        tn=tn,
    )
