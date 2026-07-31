from __future__ import annotations

from uuid import uuid4

import pytest
from pydantic import ValidationError

from feedguard.config import CASCADE_CONFIG, MONITORING_CONFIG, V2_POLICY
from feedguard.domain.models import (
    DriftMetric,
    DriftStatus,
    ReviewDecisionRequest,
    ReviewLabel,
    ReviewTask,
    Role,
)


def test_v2_policy_preserves_single_safe_writable_field() -> None:
    assert V2_POLICY["version"] == "policy-v2"
    assert V2_POLICY["write_policy"]["allowed_fields"] == ["brand"]
    assert {"merge", "delete", "online_train", "automatic_promote"} <= set(
        V2_POLICY["write_policy"]["permanently_denied_operations"]
    )
    assert Role.REVIEWER.value in V2_POLICY["roles"]


def test_cascade_and_monitoring_budgets_are_machine_readable() -> None:
    assert CASCADE_CONFIG["challenger"]["top_k_per_query"] == 2
    assert CASCADE_CONFIG["challenger"]["max_pairs_per_batch"] == 200
    assert CASCADE_CONFIG["release_gates"]["max_scan_p95_seconds"] == 5.0
    assert MONITORING_CONFIG["minimum_window_size"] == 100
    assert MONITORING_CONFIG["minimum_feedback_labels"] == 50


def test_review_contract_is_strict_and_bounded() -> None:
    task = ReviewTask(
        scan_id=uuid4(),
        query_offer_id="query-1",
        catalog_id="catalog-1",
        champion_score=0.8,
        champion_version="e1",
        calibration_profile="profile",
        priority=2.0,
        priority_reasons=["model_disagreement"],
        evidence={"source": "test"},
    )
    assert task.status.value == "OPEN"
    decision = ReviewDecisionRequest(
        label=ReviewLabel.UNSURE,
        reason_code="insufficient_evidence",
    )
    assert decision.label is ReviewLabel.UNSURE
    with pytest.raises(ValidationError):
        ReviewDecisionRequest.model_validate(
            {
                "label": "DUPLICATE",
                "reason_code": "exact_model_match",
                "unknown": "forbidden",
            }
        )


def test_drift_status_can_explicitly_report_insufficient_data() -> None:
    metric = DriftMetric(
        name="champion_score_psi",
        status=DriftStatus.INSUFFICIENT_DATA,
    )
    assert metric.value is None
