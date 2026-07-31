from __future__ import annotations

import math
from collections import Counter
from typing import Any

import numpy as np

from feedguard.config import MONITORING_CONFIG
from feedguard.domain.models import DriftMetric, DriftReport, DriftStatus
from feedguard.monitoring.profile import MISSING, payload_checksum, verify_baseline
from feedguard.monitoring.schema import MonitoringBaseline, MonitoringObservation

EPSILON = 1e-6
STATUS_ORDER = {
    DriftStatus.INSUFFICIENT_DATA: -1,
    DriftStatus.OK: 0,
    DriftStatus.WARNING: 1,
    DriftStatus.CRITICAL: 2,
}


class PromotionBlockedError(RuntimeError):
    """Raised when a monitoring report is not safe for automatic promotion."""


def require_promotion_eligible(report: DriftReport) -> None:
    """Fail closed unless the complete monitoring window is healthy."""
    if report.promotion_blocked:
        raise PromotionBlockedError(
            "automatic promotion blocked by monitoring "
            f"status={report.status.value} window={report.window_version}"
        )


def _status(value: float, warning: float, critical: float) -> DriftStatus:
    if value >= critical:
        return DriftStatus.CRITICAL
    if value >= warning:
        return DriftStatus.WARNING
    return DriftStatus.OK


def _smoothed(values: list[float]) -> list[float]:
    adjusted = [max(float(value), EPSILON) for value in values]
    total = sum(adjusted)
    return [value / total for value in adjusted]


def population_stability_index(expected: list[float], actual: list[float]) -> float:
    expected_values = _smoothed(expected)
    actual_values = _smoothed(actual)
    return sum(
        (actual_value - expected_value) * math.log(actual_value / expected_value)
        for expected_value, actual_value in zip(expected_values, actual_values, strict=True)
    )


def jensen_shannon_divergence(
    expected: dict[str, float],
    actual: dict[str, float],
) -> float:
    categories = sorted(set(expected) | set(actual))
    left = _smoothed([expected.get(key, 0.0) for key in categories])
    right = _smoothed([actual.get(key, 0.0) for key in categories])
    midpoint = [
        (left_value + right_value) / 2.0
        for left_value, right_value in zip(left, right, strict=True)
    ]
    left_kl = sum(
        value * math.log(value / middle) for value, middle in zip(left, midpoint, strict=True)
    )
    right_kl = sum(
        value * math.log(value / middle) for value, middle in zip(right, midpoint, strict=True)
    )
    return (left_kl + right_kl) / 2.0


def _window_checksum(observations: list[MonitoringObservation]) -> str:
    payload = [item.model_dump(mode="json") for item in observations]
    return payload_checksum(payload)


def _insufficient_report(
    *,
    baseline_version: str,
    window_version: str,
    sample_count: int,
    window_checksum: str,
    reason: str,
    baseline_checksum: str | None = None,
    synthetic: bool = False,
) -> DriftReport:
    return DriftReport(
        baseline_version=baseline_version,
        window_version=window_version,
        sample_count=sample_count,
        status=DriftStatus.INSUFFICIENT_DATA,
        metrics=[
            DriftMetric(
                name="window_eligibility",
                status=DriftStatus.INSUFFICIENT_DATA,
                details={"reason": reason},
            )
        ],
        baseline_checksum=baseline_checksum,
        window_checksum=window_checksum,
        promotion_blocked=True,
        synthetic=synthetic,
    )


def _categorical_distribution(values: list[str]) -> dict[str, float]:
    counts = Counter(values)
    return {key: value / len(values) for key, value in sorted(counts.items())}


def analyze_drift(
    baseline: MonitoringBaseline | None,
    observations: list[MonitoringObservation],
    *,
    window_version: str,
    synthetic: bool = False,
) -> DriftReport:
    checksum = _window_checksum(observations)
    if baseline is None:
        return _insufficient_report(
            baseline_version="missing",
            window_version=window_version,
            sample_count=len(observations),
            window_checksum=checksum,
            reason="monitoring_baseline_missing",
            synthetic=synthetic,
        )
    if not verify_baseline(baseline):
        return _insufficient_report(
            baseline_version=baseline.baseline_version,
            window_version=window_version,
            sample_count=len(observations),
            window_checksum=checksum,
            baseline_checksum=baseline.checksum,
            reason="monitoring_baseline_checksum_invalid",
            synthetic=synthetic,
        )
    minimum = int(MONITORING_CONFIG["minimum_window_size"])
    if len(observations) < minimum:
        return _insufficient_report(
            baseline_version=baseline.baseline_version,
            window_version=window_version,
            sample_count=len(observations),
            window_checksum=checksum,
            baseline_checksum=baseline.checksum,
            reason=f"sample_count_below_{minimum}",
            synthetic=synthetic,
        )

    metrics: list[DriftMetric] = []
    psi_thresholds = MONITORING_CONFIG["thresholds"]["psi"]
    for name, reference in baseline.numeric.items():
        if not reference.enabled:
            metrics.append(
                DriftMetric(
                    name=f"psi:{name}",
                    status=DriftStatus.INSUFFICIENT_DATA,
                    details={"reason": "baseline_feature_not_eligible"},
                )
            )
            continue
        values = [
            float(value)
            for observation in observations
            if (value := getattr(observation, name)) is not None
        ]
        if not values:
            metrics.append(
                DriftMetric(
                    name=f"psi:{name}",
                    status=DriftStatus.INSUFFICIENT_DATA,
                    details={"reason": "window_feature_missing"},
                )
            )
            continue
        histogram, _ = np.histogram(
            np.asarray(values),
            bins=[-np.inf, *reference.bin_edges, np.inf],
        )
        actual = (histogram / histogram.sum()).astype(float).tolist()
        value = population_stability_index(reference.probabilities, actual)
        metrics.append(
            DriftMetric(
                name=f"psi:{name}",
                value=value,
                threshold_warning=float(psi_thresholds["warning"]),
                threshold_critical=float(psi_thresholds["critical"]),
                status=_status(
                    value,
                    float(psi_thresholds["warning"]),
                    float(psi_thresholds["critical"]),
                ),
                details={"observed_count": len(values)},
            )
        )

    jsd_thresholds = MONITORING_CONFIG["thresholds"]["jensen_shannon"]
    for name, categorical_reference in baseline.categorical.items():
        if not categorical_reference.enabled:
            metrics.append(
                DriftMetric(
                    name=f"jsd:{name}",
                    status=DriftStatus.INSUFFICIENT_DATA,
                    details={"reason": "baseline_feature_not_eligible"},
                )
            )
            continue
        category_values = [
            str(getattr(observation, name) or MISSING) for observation in observations
        ]
        actual = _categorical_distribution(category_values)
        value = jensen_shannon_divergence(categorical_reference.probabilities, actual)
        metrics.append(
            DriftMetric(
                name=f"jsd:{name}",
                value=value,
                threshold_warning=float(jsd_thresholds["warning"]),
                threshold_critical=float(jsd_thresholds["critical"]),
                status=_status(
                    value,
                    float(jsd_thresholds["warning"]),
                    float(jsd_thresholds["critical"]),
                ),
                details={"categories": sorted(actual)},
            )
        )

    missing_thresholds = MONITORING_CONFIG["thresholds"]["missingness_absolute_change"]
    references: dict[str, Any] = {**baseline.numeric, **baseline.categorical}
    for name, reference in references.items():
        if not reference.enabled:
            continue
        missing = sum(
            getattr(observation, name) is None or getattr(observation, name) == MISSING
            for observation in observations
        ) / len(observations)
        value = abs(missing - reference.missing_rate)
        metrics.append(
            DriftMetric(
                name=f"missingness:{name}",
                value=value,
                threshold_warning=float(missing_thresholds["warning"]),
                threshold_critical=float(missing_thresholds["critical"]),
                status=_status(
                    value,
                    float(missing_thresholds["warning"]),
                    float(missing_thresholds["critical"]),
                ),
                details={
                    "baseline_rate": reference.missing_rate,
                    "window_rate": missing,
                },
            )
        )

    behavior = {
        "review_candidate_rate": sum(
            item.match_decision == "review_candidate" for item in observations
        )
        / len(observations),
        "disagreement_rate": sum(item.disagreement for item in observations) / len(observations),
        "fallback_rate": sum(item.fallback for item in observations) / len(observations),
    }
    for name, current in behavior.items():
        expected = baseline.behavior_rates[name]
        value = abs(current - expected)
        metrics.append(
            DriftMetric(
                name=f"behavior:{name}",
                value=value,
                threshold_warning=float(missing_thresholds["warning"]),
                threshold_critical=float(missing_thresholds["critical"]),
                status=_status(
                    value,
                    float(missing_thresholds["warning"]),
                    float(missing_thresholds["critical"]),
                ),
                details={"baseline_rate": expected, "window_rate": current},
            )
        )

    evaluated = [
        metric.status for metric in metrics if metric.status != DriftStatus.INSUFFICIENT_DATA
    ]
    overall = (
        max(evaluated, key=lambda item: STATUS_ORDER[item])
        if evaluated
        else DriftStatus.INSUFFICIENT_DATA
    )
    scope = (
        "Synthetic perturbation used only to verify monitoring response; "
        "not evidence of real production drift."
        if synthetic
        else "Local window compared with the frozen baseline; not an online statistical claim."
    )
    return DriftReport(
        baseline_version=baseline.baseline_version,
        window_version=window_version,
        sample_count=len(observations),
        status=overall,
        metrics=metrics,
        baseline_checksum=baseline.checksum,
        window_checksum=checksum,
        promotion_blocked=overall != DriftStatus.OK,
        synthetic=synthetic,
        scope_statement=scope,
    )
