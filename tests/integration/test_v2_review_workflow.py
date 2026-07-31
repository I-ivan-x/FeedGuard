from __future__ import annotations

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.exc import DatabaseError

from feedguard.api.app import create_app
from feedguard.domain.models import (
    DriftStatus,
    MatchDecision,
    MatchResult,
    ProductInput,
    ReviewDecisionRequest,
    ReviewLabel,
    Role,
    ScanRequest,
)
from feedguard.matching.artifact import ProductionBundle
from feedguard.persistence.database import Database
from feedguard.persistence.models import (
    AuditEventRow,
    FeedbackExportRow,
    PatchRow,
    ReviewDecisionRow,
    ReviewTaskRow,
)
from feedguard.services.scan import ScanService


def _canonical(payload: object) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


@pytest.fixture
def review_system(tmp_path: Path):
    database = Database(f"sqlite:///{(tmp_path / 'reviews.db').as_posix()}")
    app = create_app(
        database=database,
        bundle_root=Path("artifacts/production"),
        feedback_export_root=tmp_path / "exports",
    )
    with TestClient(app) as client:
        yield database, app.state.review_service, client, tmp_path / "exports"
    database.close()


def _create_review_queue(client: TestClient) -> list[dict[str, object]]:
    response = client.post(
        "/v1/scans",
        json={
            "products": [
                {
                    "offer_id": "review-offer",
                    "source_product_id": "review-source",
                    "title": "Sony WH-1000XM5 Wireless Noise Cancelling Headphones Black",
                    "description": "Bluetooth over-ear headphones",
                    "brand": "Sony",
                    "price": {"value": "399.99", "currency": "USD"},
                }
            ]
        },
        headers={"X-API-Key": "dev-reviewer-key"},
    )
    assert response.status_code == 200
    queue = client.get(
        "/v2/reviews?status=OPEN&limit=10",
        headers={"X-API-Key": "dev-reviewer-key"},
    )
    assert queue.status_code == 200
    return queue.json()["items"]


@pytest.mark.integration
def test_review_decisions_are_append_only_idempotent_and_safe(review_system) -> None:
    database, _reviews, client, _export_root = review_system
    items = _create_review_queue(client)
    assert items
    task = items[0]
    assert task["priority_reasons"]
    assert task["evidence"]["query_snapshot"]["offer_id"] == "review-offer"
    assert task["evidence"]["catalog_snapshot"]["id"]
    task_id = task["review_task_id"]

    duplicate = client.post(
        f"/v2/reviews/{task_id}/decisions",
        json={"label": "DUPLICATE", "reason_code": "exact_model_match"},
        headers={
            "X-API-Key": "dev-reviewer-key",
            "Idempotency-Key": "review-duplicate-1",
        },
    )
    assert duplicate.status_code == 200
    replay = client.post(
        f"/v2/reviews/{task_id}/decisions",
        json={"label": "DUPLICATE", "reason_code": "exact_model_match"},
        headers={
            "X-API-Key": "dev-reviewer-key",
            "Idempotency-Key": "review-duplicate-1",
        },
    )
    assert replay.json()["decision_id"] == duplicate.json()["decision_id"]
    assert replay.json()["idempotent_replay"] is True

    corrected = client.post(
        f"/v2/reviews/{task_id}/decisions",
        json={
            "label": "NOT_DUPLICATE",
            "reason_code": "different_capacity_or_size",
            "note": "Manual correction retains the original decision.",
        },
        headers={
            "X-API-Key": "dev-reviewer-key",
            "Idempotency-Key": "review-correction-1",
        },
    )
    assert corrected.status_code == 200
    assert corrected.json()["supersedes_decision_id"] == duplicate.json()["decision_id"]
    history = client.get(
        f"/v2/reviews/{task_id}/decisions",
        headers={"X-API-Key": "dev-reviewer-key"},
    ).json()
    assert [item["label"] for item in history] == ["DUPLICATE", "NOT_DUPLICATE"]

    quality = client.get(
        "/v2/feedback/quality",
        headers={"X-API-Key": "dev-reviewer-key"},
    ).json()
    assert quality["status"] == "INSUFFICIENT_DATA"
    assert quality["binary_label_count"] == 1
    assert quality["reviewed_task_count"] == 1
    assert quality["unsure_count"] == 0
    assert quality["duplicate_count"] == 0
    assert quality["not_duplicate_count"] == 1
    assert quality["minimum_required"] == 50
    assert quality["observed_review_duplicate_rate"] is None
    assert quality["queue_precision"] is None
    assert quality["coverage"] is None
    assert quality["confusion_matrix"] is None
    with database.session() as session:
        assert session.scalar(select(func.count()).select_from(ReviewDecisionRow)) == 2
        forbidden = session.scalars(
            select(PatchRow).where(PatchRow.field_name.in_(["merge", "delete"]))
        ).all()
        assert forbidden == []
        review_audits = session.scalars(
            select(AuditEventRow).where(AuditEventRow.event_type == "review_decided")
        ).all()
        assert len(review_audits) == 2
    with (
        pytest.raises(DatabaseError, match="append-only"),
        database.engine.begin() as connection,
    ):
        connection.execute(
            text("UPDATE review_decisions SET label = 'UNSURE' WHERE decision_id = :decision_id"),
            {"decision_id": duplicate.json()["decision_id"]},
        )
    with (
        pytest.raises(DatabaseError, match="immutable"),
        database.engine.begin() as connection,
    ):
        connection.execute(
            text("UPDATE review_tasks SET evidence_json = '{}' WHERE review_task_id = :task_id"),
            {"task_id": task_id},
        )


@pytest.mark.integration
def test_unsure_excluded_export_lineage_and_role_boundaries(review_system) -> None:
    _database, _reviews, client, export_root = review_system
    items = _create_review_queue(client)
    task_id = items[0]["review_task_id"]
    unsure = client.post(
        f"/v2/reviews/{task_id}/decisions",
        json={"label": "UNSURE", "reason_code": "insufficient_evidence"},
        headers={
            "X-API-Key": "dev-reviewer-key",
            "Idempotency-Key": "review-unsure-1",
        },
    )
    assert unsure.status_code == 200
    quality = client.get(
        "/v2/feedback/quality",
        headers={"X-API-Key": "dev-reviewer-key"},
    ).json()
    assert quality["binary_label_count"] == 0
    assert quality["unsure_count"] == 1
    assert quality["status"] == DriftStatus.INSUFFICIENT_DATA.value

    denied = client.post(
        "/v2/feedback/exports",
        headers={
            "X-API-Key": "dev-reviewer-key",
            "Idempotency-Key": "feedback-export-denied",
        },
    )
    assert denied.status_code == 403
    exported = client.post(
        "/v2/feedback/exports",
        headers={
            "X-API-Key": "dev-admin-key",
            "Idempotency-Key": "feedback-export-1",
        },
    )
    assert exported.status_code == 200
    metadata = exported.json()
    assert set(metadata) == {
        "export_id",
        "schema_version",
        "decision_count",
        "file_name",
        "checksum",
        "idempotent_replay",
        "created_at",
    }
    artifact = json.loads((export_root / metadata["file_name"]).read_text("utf-8"))
    body = {
        "schema_version": artifact["schema_version"],
        "lineage": artifact["lineage"],
        "records": artifact["records"],
    }
    assert hashlib.sha256(_canonical(body).encode()).hexdigest() == metadata["checksum"]
    assert artifact["lineage"]["source_separation"] == {
        "human_review": True,
        "synthetic_fixture": False,
        "wdc_ground_truth": False,
    }
    assert artifact["records"][0]["review_task"]["evidence"]["catalog_snapshot"]["id"]
    assert artifact["lineage"]["source_versions"]["bundle_releases"] == ["feedguard-v2.0.0"]
    assert artifact["lineage"]["source_versions"]["catalog_versions"] == [
        "demo-electronics-catalog-v1"
    ]
    replay = client.post(
        "/v2/feedback/exports",
        headers={
            "X-API-Key": "dev-admin-key",
            "Idempotency-Key": "feedback-export-1",
        },
    )
    assert replay.json()["export_id"] == metadata["export_id"]
    assert replay.json()["idempotent_replay"] is True
    with _database.session() as session:
        export_row = session.get(FeedbackExportRow, metadata["export_id"])
        assert export_row is not None
        assert export_row.idempotency_key == "feedback-export-1"


@pytest.mark.integration
def test_concurrent_same_key_produces_one_decision(review_system) -> None:
    database, reviews, client, _export_root = review_system
    task_id = _create_review_queue(client)[0]["review_task_id"]
    payload = ReviewDecisionRequest(
        label=ReviewLabel.DUPLICATE,
        reason_code="exact_model_match",
    )

    def submit() -> str:
        return str(
            reviews.decide(
                task_id,
                payload,
                actor="concurrent-reviewer",
                role=Role.REVIEWER,
                idempotency_key="same-concurrent-key",
            ).decision_id
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        decision_ids = list(executor.map(lambda _index: submit(), range(2)))
    assert decision_ids[0] == decision_ids[1]
    with database.session() as session:
        count = session.scalar(select(func.count()).select_from(ReviewDecisionRow))
        assert count == 1


@pytest.mark.integration
def test_disagreement_is_highest_priority_reason(tmp_path: Path) -> None:
    database = Database(f"sqlite:///{(tmp_path / 'priority.db').as_posix()}")
    database.initialize()
    bundle = ProductionBundle.load(Path("artifacts/production"))
    scans = ScanService(database, bundle)
    match = MatchResult(
        catalog_id="cat-sony-wh1000xm5",
        score=0.2,
        calibration_profile="match_prevalence_10pct_v1",
        blocking_version=bundle.blocker.config.version,
        matcher_version=bundle.matcher.version,
        threshold_version=str(bundle.manifest["threshold_version"]),
        decision=MatchDecision.INSUFFICIENT_EVIDENCE,
        challenger_score=0.95,
        challenger_version="offline-test",
        challenger_status="offline_shadow",
        model_disagreement=True,
        evidence={
            "blocking_score": 0.9,
            "catalog_record": {"id": "cat-sony-wh1000xm5"},
        },
    )
    scans._match = lambda _product, _result: [match]  # type: ignore[method-assign]
    scans.scan(
        ScanRequest(
            products=[
                ProductInput(
                    offer_id="disagreement-offer",
                    source_product_id="disagreement-source",
                    title="Ambiguous headphones",
                )
            ]
        )
    )
    with database.session() as session:
        row = session.scalar(select(ReviewTaskRow))
        assert row is not None
        reasons = json.loads(row.priority_reasons_json)
        assert reasons[0] == "champion_challenger_disagreement"
        assert row.challenger_version == "offline-test"
    database.close()


@pytest.mark.integration
def test_review_queue_budget_is_fixed(review_system) -> None:
    _database, _reviews, client, _export_root = review_system
    response = client.get(
        "/v2/reviews?limit=15",
        headers={"X-API-Key": "dev-reviewer-key"},
    )
    assert response.status_code == 403


@pytest.mark.integration
def test_openapi_separates_v2_review_contract(review_system) -> None:
    _database, _reviews, client, _export_root = review_system
    document = client.get("/openapi.json").json()
    assert {
        "/v2/reviews",
        "/v2/reviews/{review_task_id}",
        "/v2/reviews/{review_task_id}/decisions",
        "/v2/feedback/quality",
        "/v2/feedback/exports",
        "/v2/feedback/exports/{export_id}",
        "/v2/monitoring/drift",
    } <= set(document["paths"])
    assert document["paths"]["/v1/scans"]["post"]["tags"] == ["v1 compatibility"]
    assert document["paths"]["/v2/reviews"]["get"]["tags"] == ["v2 additions"]
