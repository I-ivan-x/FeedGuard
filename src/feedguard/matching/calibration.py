from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
from numpy.typing import NDArray
from sklearn.linear_model import LogisticRegression

Array = NDArray[Any]


def _clip(values: Array) -> Array:
    return np.clip(values.astype(float), 1e-6, 1 - 1e-6)


@dataclass
class PlattCalibrator:
    model: LogisticRegression
    fit_prevalence: float

    @classmethod
    def fit(cls, raw_scores: Array, labels: Array) -> PlattCalibrator:
        model = LogisticRegression(random_state=20260731, solver="lbfgs")
        model.fit(raw_scores.reshape(-1, 1), labels)
        return cls(model=model, fit_prevalence=float(labels.mean()))

    def predict(self, raw_scores: Array, target_prevalence: float) -> Array:
        base = _clip(self.model.predict_proba(raw_scores.reshape(-1, 1))[:, 1])
        base_prior = np.clip(self.fit_prevalence, 1e-6, 1 - 1e-6)
        target = np.clip(target_prevalence, 1e-6, 1 - 1e-6)
        odds = base / (1 - base)
        adjustment = (target / (1 - target)) / (base_prior / (1 - base_prior))
        adjusted = odds * adjustment
        return np.asarray(adjusted / (1 + adjusted), dtype=float)


def select_review_threshold(
    scores: Array,
    labels: Array,
    *,
    minimum_precision: float = 0.90,
    minimum_recall: float = 0.10,
) -> tuple[float, dict[str, float]]:
    candidates = np.unique(np.concatenate([scores, np.array([1.0])]))
    feasible: list[tuple[float, float, float, int]] = []
    positives = max(int(labels.sum()), 1)
    for threshold in candidates:
        predicted = scores >= threshold
        selected = int(predicted.sum())
        if selected == 0:
            continue
        true_positive = int(labels[predicted].sum())
        precision = true_positive / selected
        recall = true_positive / positives
        if precision >= minimum_precision and recall >= minimum_recall:
            feasible.append((float(threshold), precision, recall, selected))
    if not feasible:
        return 1.0, {"precision": 0.0, "recall": 0.0, "selected": 0.0}
    threshold, precision, recall, selected = min(feasible, key=lambda item: item[0])
    return threshold, {
        "precision": precision,
        "recall": recall,
        "selected": float(selected),
    }
