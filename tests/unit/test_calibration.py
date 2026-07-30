from __future__ import annotations

import numpy as np

from feedguard.matching.calibration import PlattCalibrator, select_review_threshold
from feedguard.matching.evaluation import review_budget_metrics


def test_lower_target_prevalence_reduces_adjusted_scores() -> None:
    raw = np.asarray([0.1, 0.2, 0.8, 0.9])
    labels = np.asarray([0, 0, 1, 1])
    calibrator = PlattCalibrator.fit(raw, labels)
    one_percent = calibrator.predict(raw, 0.01)
    ten_percent = calibrator.predict(raw, 0.10)
    assert np.all(one_percent < ten_percent)


def test_threshold_requires_precision_and_recall() -> None:
    scores = np.asarray([0.99, 0.95, 0.80, 0.10])
    labels = np.asarray([1, 1, 0, 0])
    threshold, metrics = select_review_threshold(scores, labels)
    assert threshold <= 0.95
    assert metrics["precision"] >= 0.90
    assert metrics["recall"] >= 0.10


def test_review_budgets_are_explicit() -> None:
    metrics = review_budget_metrics(
        np.asarray([1, 0, 1, 0]), np.asarray([0.9, 0.8, 0.7, 0.1]), budgets=(2, 3)
    )
    assert metrics["precision_at_2"] == 0.5
    assert metrics["matches_at_3"] == 2.0
