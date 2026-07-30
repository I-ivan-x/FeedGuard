from __future__ import annotations

from collections.abc import Callable
from typing import Any

import numpy as np
from numpy.typing import NDArray
from sklearn.calibration import calibration_curve
from sklearn.metrics import (
    average_precision_score,
    brier_score_loss,
    f1_score,
    precision_recall_fscore_support,
)

Array = NDArray[Any]


def expected_calibration_error(labels: Array, scores: Array, bins: int = 10) -> float:
    fraction, mean = calibration_curve(labels, scores, n_bins=bins, strategy="uniform")
    if len(fraction) == 0:
        return 0.0
    bin_ids = np.minimum((scores * bins).astype(int), bins - 1)
    weights = np.asarray([(bin_ids == index).mean() for index in range(bins)])
    nonempty = weights > 0
    return float(np.sum(weights[nonempty] * np.abs(fraction - mean)))


def classification_metrics(labels: Array, scores: Array, threshold: float) -> dict[str, float]:
    predictions = scores >= threshold
    precision, recall, f1, _ = precision_recall_fscore_support(
        labels, predictions, average="binary", zero_division=0
    )
    return {
        "pr_auc": float(average_precision_score(labels, scores)),
        "precision": float(precision),
        "recall": float(recall),
        "f1": float(f1),
        "brier": float(brier_score_loss(labels, scores)),
        "ece": expected_calibration_error(labels, scores),
    }


def review_budget_metrics(
    labels: Array, scores: Array, budgets: tuple[int, ...] = (10, 20)
) -> dict[str, float]:
    order = np.argsort(-scores, kind="stable")
    positives = max(int(labels.sum()), 1)
    output: dict[str, float] = {}
    for budget in budgets:
        selected = order[: min(budget, len(order))]
        found = int(labels[selected].sum())
        output[f"precision_at_{budget}"] = found / max(len(selected), 1)
        output[f"recall_at_{budget}"] = found / positives
        output[f"matches_at_{budget}"] = float(found)
    return output


def queue_metrics(
    labels: Array, scores: Array, threshold: float, query_count: int
) -> dict[str, float]:
    selected = scores >= threshold
    queue_size = int(selected.sum())
    true_positive = int(labels[selected].sum()) if queue_size else 0
    false_positive = queue_size - true_positive
    return {
        "queue_size": float(queue_size),
        "queue_precision": true_positive / max(queue_size, 1),
        "false_alerts_per_100_queries": false_positive / max(query_count, 1) * 100,
    }


def bootstrap_ci(
    labels: Array,
    scores: Array,
    groups: Array,
    metric: Callable[[Array, Array], float],
    *,
    repetitions: int = 200,
    seed: int = 20260731,
) -> dict[str, float]:
    rng = np.random.default_rng(seed)
    unique = np.unique(groups)
    values: list[float] = []
    for _ in range(repetitions):
        sampled = rng.choice(unique, size=len(unique), replace=True)
        indices = np.concatenate([np.flatnonzero(groups == group) for group in sampled])
        if len(np.unique(labels[indices])) < 2:
            continue
        values.append(metric(labels[indices], scores[indices]))
    if not values:
        return {"low": float("nan"), "high": float("nan")}
    return {
        "low": float(np.percentile(values, 2.5)),
        "high": float(np.percentile(values, 97.5)),
    }


def paired_bootstrap_difference(
    labels: Array,
    score_a: Array,
    score_b: Array,
    groups: Array,
    metric: Callable[[Array, Array], float] = average_precision_score,
    *,
    repetitions: int = 200,
    seed: int = 20260731,
) -> dict[str, Any]:
    rng = np.random.default_rng(seed)
    unique = np.unique(groups)
    differences: list[float] = []
    for _ in range(repetitions):
        sampled = rng.choice(unique, size=len(unique), replace=True)
        indices = np.concatenate([np.flatnonzero(groups == group) for group in sampled])
        if len(np.unique(labels[indices])) < 2:
            continue
        differences.append(
            float(metric(labels[indices], score_b[indices]))
            - float(metric(labels[indices], score_a[indices]))
        )
    return {
        "mean_difference": float(np.mean(differences)),
        "low": float(np.percentile(differences, 2.5)),
        "high": float(np.percentile(differences, 97.5)),
        "probability_b_better": float(np.mean(np.asarray(differences) > 0)),
    }


def challenge_metrics(
    labels: Array,
    scores: Array,
    hard_negative: Array,
    threshold: float,
) -> dict[str, float]:
    predictions = scores >= threshold
    negatives = (labels == 0) & hard_negative
    hard_negative_fpr = float(predictions[negatives].mean()) if negatives.any() else 0.0
    challenge = (labels == 1) | hard_negative
    challenge_f1 = (
        float(f1_score(labels[challenge], predictions[challenge], zero_division=0))
        if challenge.any()
        else 0.0
    )
    return {
        "hard_negative_fpr": hard_negative_fpr,
        "challenge_f1": challenge_f1,
    }
