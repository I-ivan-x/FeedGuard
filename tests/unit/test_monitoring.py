from __future__ import annotations

from feedguard.domain.models import DriftStatus
from feedguard.monitoring.drift import (
    PromotionBlockedError,
    analyze_drift,
    jensen_shannon_divergence,
    population_stability_index,
    require_promotion_eligible,
)
from feedguard.monitoring.profile import MISSING, build_baseline, verify_baseline
from feedguard.monitoring.schema import MonitoringObservation


def _observations(count: int = 120) -> list[MonitoringObservation]:
    return [
        MonitoringObservation(
            title_length=float(20 + index % 10),
            description_length=float(40 + index % 15),
            candidate_count=float(6 + index % 3),
            blocking_top_score=0.4 + (index % 10) / 25,
            champion_score=0.2 + (index % 20) / 40,
            challenger_score=None,
            brand_known="known",
            currency="USD",
            availability=MISSING,
            match_decision=(
                "review_candidate" if index % 10 == 0 else "insufficient_duplicate_evidence"
            ),
            challenger_status="offline_shadow",
            disagreement=False,
            fallback=False,
        )
        for index in range(count)
    ]


def _baseline():
    return build_baseline(
        _observations(),
        baseline_version="unit-baseline-v2",
        source_version="unit-real-like-window-v1",
        lineage={"synthetic": False, "source_type": "UNIT_FIXTURE"},
    )


def test_distribution_metrics_are_zero_for_identical_distributions() -> None:
    assert population_stability_index([0.2, 0.8], [0.2, 0.8]) == 0.0
    assert jensen_shannon_divergence({"a": 0.2, "b": 0.8}, {"a": 0.2, "b": 0.8}) == 0.0


def test_no_drift_window_is_ok_and_checksummed() -> None:
    baseline = _baseline()
    assert verify_baseline(baseline) is True
    report = analyze_drift(
        baseline,
        _observations(),
        window_version="unit-window-no-drift",
    )
    assert report.status == DriftStatus.OK
    assert report.promotion_blocked is False
    assert report.baseline_checksum == baseline.checksum
    assert len(report.window_checksum) == 64
    evaluated = [
        metric.value for metric in report.metrics if metric.status != DriftStatus.INSUFFICIENT_DATA
    ]
    assert evaluated
    assert max(evaluated) == 0.0
    require_promotion_eligible(report)


def test_synthetic_drift_is_critical_and_explicitly_not_a_real_claim() -> None:
    shifted = [
        observation.model_copy(
            update={
                "title_length": 500.0,
                "description_length": None,
                "blocking_top_score": 0.99,
                "champion_score": 0.99,
                "brand_known": MISSING,
                "currency": "EUR",
                "match_decision": "review_candidate",
                "disagreement": True,
                "fallback": True,
            }
        )
        for observation in _observations()
    ]
    report = analyze_drift(
        _baseline(),
        shifted,
        window_version="synthetic-shift-response-test",
        synthetic=True,
    )
    assert report.status == DriftStatus.CRITICAL
    assert report.promotion_blocked is True
    assert report.synthetic is True
    assert "not evidence of real production drift" in report.scope_statement
    assert any(metric.status == DriftStatus.CRITICAL for metric in report.metrics)


def test_small_window_and_missing_baseline_report_no_pseudo_precision() -> None:
    small = analyze_drift(
        _baseline(),
        _observations(20),
        window_version="small-window",
    )
    assert small.status == DriftStatus.INSUFFICIENT_DATA
    assert small.metrics[0].value is None
    assert small.metrics[0].details["reason"] == "sample_count_below_100"
    assert small.promotion_blocked is True

    missing = analyze_drift(
        None,
        _observations(),
        window_version="missing-baseline",
    )
    assert missing.status == DriftStatus.INSUFFICIENT_DATA
    assert missing.metrics[0].details["reason"] == "monitoring_baseline_missing"


def test_invalid_baseline_checksum_fails_closed() -> None:
    tampered = _baseline().model_copy(update={"checksum": "0" * 64})
    report = analyze_drift(
        tampered,
        _observations(),
        window_version="invalid-baseline",
    )
    assert report.status == DriftStatus.INSUFFICIENT_DATA
    assert report.promotion_blocked is True
    assert report.metrics[0].details["reason"] == "monitoring_baseline_checksum_invalid"

    try:
        require_promotion_eligible(report)
    except PromotionBlockedError as error:
        assert "automatic promotion blocked" in str(error)
        assert "invalid-baseline" in str(error)
    else:
        raise AssertionError("invalid monitoring evidence must block automatic promotion")
