from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from feedguard.api.app import create_app
from feedguard.domain.models import DriftStatus, Role
from feedguard.monitoring.profile import MISSING
from feedguard.monitoring.schema import MonitoringObservation
from feedguard.monitoring.service import MonitoringService
from feedguard.persistence.database import Database
from feedguard.persistence.models import (
    DriftWindowRow,
    ProductRow,
    ReviewDecisionRow,
    ReviewTaskRow,
    ScanRow,
)
from feedguard.services.reviews import ReviewService


@pytest.mark.integration
def test_feedback_quality_gate_reports_stable_matrix_at_fifty_labels(
    tmp_path: Path,
) -> None:
    database = Database(f"sqlite:///{(tmp_path / 'feedback-quality.db').as_posix()}")
    database.initialize()
    with database.session() as session:
        for index in range(50):
            offer_id = f"quality-offer-{index}"
            scan_id = str(uuid4())
            task_id = str(uuid4())
            decision_id = str(uuid4())
            predicted_positive = index < 30
            actual_positive = index < 20 or 30 <= index < 35
            session.add(
                ProductRow(
                    offer_id=offer_id,
                    source_product_id=f"quality-source-{index}",
                    payload_json=json.dumps(
                        {
                            "offer_id": offer_id,
                            "source_product_id": f"quality-source-{index}",
                            "title": "Quality fixture",
                            "revision": 1,
                        }
                    ),
                )
            )
            session.add(
                ScanRow(
                    scan_id=scan_id,
                    request_json='{"products":[]}',
                    result_json="{}",
                )
            )
            session.flush()
            task = ReviewTaskRow(
                review_task_id=task_id,
                scan_id=scan_id,
                query_offer_id=offer_id,
                catalog_id=f"quality-catalog-{index}",
                champion_score=0.9 if predicted_positive else 0.8,
                champion_version="quality-champion-v1",
                calibration_profile="quality-profile-v1",
                priority=1.0,
                priority_reasons_json='["quality_fixture"]',
                evidence_json=json.dumps(
                    {
                        "match_snapshot": {
                            "decision": (
                                "review_candidate"
                                if predicted_positive
                                else "insufficient_duplicate_evidence"
                            )
                        }
                    }
                ),
                status="DECIDED",
                latest_decision_id=decision_id,
            )
            session.add(task)
            session.flush()
            session.add(
                ReviewDecisionRow(
                    decision_id=decision_id,
                    review_task_id=task_id,
                    label="DUPLICATE" if actual_positive else "NOT_DUPLICATE",
                    actor="quality-reviewer",
                    reason_code="exact_model_match",
                    idempotency_key=f"quality-{index}",
                )
            )
        session.commit()

    quality = ReviewService(database, tmp_path / "exports").feedback_quality(role=Role.REVIEWER)
    assert quality.status == DriftStatus.OK
    assert quality.binary_label_count == 50
    assert quality.queue_precision == pytest.approx(2 / 3)
    assert quality.coverage == 1.0
    assert quality.confusion_matrix == {"tp": 20, "fp": 10, "tn": 15, "fn": 5}
    database.close()


@pytest.mark.integration
def test_persisted_drift_window_has_version_and_checksum(tmp_path: Path) -> None:
    database = Database(f"sqlite:///{(tmp_path / 'drift-window.db').as_posix()}")
    database.initialize()
    service = MonitoringService(
        database,
        Path("artifacts/monitoring/monitoring_baseline.json"),
    )
    observations = [
        MonitoringObservation(
            title_length=float(30 + index % 4),
            description_length=50.0,
            candidate_count=8.0,
            blocking_top_score=0.8,
            champion_score=0.7,
            challenger_score=None,
            brand_known="known",
            currency="USD",
            availability=MISSING,
            match_decision="insufficient_duplicate_evidence",
            challenger_status="offline_shadow",
        )
        for index in range(100)
    ]
    report = service.evaluate(
        observations,
        window_version="persisted-window-v2",
        persist=True,
    )
    with database.session() as session:
        row = session.scalar(
            select(DriftWindowRow).where(DriftWindowRow.window_version == "persisted-window-v2")
        )
        assert row is not None
        assert row.baseline_version == report.baseline_version
        assert row.sample_count == 100
        assert len(row.report_checksum) == 64
    database.close()


@pytest.mark.integration
def test_drift_api_small_window_and_prometheus_metrics(tmp_path: Path) -> None:
    database = Database(f"sqlite:///{(tmp_path / 'monitoring-api.db').as_posix()}")
    app = create_app(
        database=database,
        bundle_root=Path("artifacts/production"),
        monitoring_baseline_path=Path("artifacts/monitoring/monitoring_baseline.json"),
        ui_session_secret="monitoring-test-session-secret-32-bytes",
    )
    with TestClient(app) as client:
        scan = client.post(
            "/v1/scans",
            json={
                "products": [
                    {
                        "offer_id": "monitoring-api-offer",
                        "source_product_id": "monitoring-api-source",
                        "title": "Sony WH-1000XM5",
                        "brand": "Sony",
                    }
                ]
            },
            headers={"X-API-Key": "dev-operator-key"},
        )
        assert scan.status_code == 200
        response = client.get(
            "/v2/monitoring/drift",
            headers={"X-API-Key": "dev-reviewer-key"},
        )
        assert response.status_code == 200
        report = response.json()
        assert report["status"] == "INSUFFICIENT_DATA"
        assert report["sample_count"] == 1
        assert report["promotion_blocked"] is True
        assert len(report["window_checksum"]) == 64
        metrics = client.get("/metrics").text
        assert 'feedguard_drift_status{status="INSUFFICIENT_DATA"} 1.0' in metrics
        assert "feedguard_drift_window_size 1.0" in metrics
        assert "feedguard_review_tasks_total" in metrics
    database.close()
