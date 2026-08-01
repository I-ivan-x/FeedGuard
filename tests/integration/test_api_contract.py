from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from feedguard.api.app import create_app
from feedguard.persistence.database import Database


@pytest.fixture
def client(tmp_path: Path):
    database = Database(f"sqlite:///{(tmp_path / 'api.db').as_posix()}")
    app = create_app(database=database, bundle_root=tmp_path / "missing-bundle")
    with TestClient(app) as test_client:
        yield test_client
    database.close()


@pytest.mark.integration
def test_health_and_rules_only_readiness(client: TestClient) -> None:
    assert client.get("/health/live").json() == {"status": "live"}
    ready = client.get("/health/ready")
    assert ready.status_code == 200
    assert ready.json()["mode"] == "DEGRADED_RULES_ONLY"
    assert ready.json()["artifact_incompatible"] is True


@pytest.mark.integration
def test_auth_and_unknown_top_level_field_are_fail_closed(
    client: TestClient,
) -> None:
    payload = {
        "products": [
            {
                "offer_id": "o1",
                "source_product_id": "s1",
                "title": "Example",
                "unexpected": "rejected",
            }
        ]
    }
    unauthenticated = client.post("/v1/scans", json=payload)
    assert unauthenticated.status_code == 401
    assert "dev-operator-key" not in unauthenticated.text
    assert "dev-admin-key" not in unauthenticated.text

    invalid = client.post(
        "/v1/scans",
        json=payload,
        headers={"X-API-Key": "dev-operator-key"},
    )
    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "validation_error"


@pytest.mark.integration
def test_api_brand_patch_end_to_end_and_metrics(client: TestClient) -> None:
    scan = client.post(
        "/v1/scans",
        json={
            "products": [
                {
                    "offer_id": "api-brand-fix",
                    "source_product_id": "src-missing-brand-sony",
                    "title": "Sony WH-1000XM5",
                }
            ]
        },
        headers={"X-API-Key": "dev-operator-key"},
    )
    assert scan.status_code == 200
    patch_id = scan.json()["patches"][0]["patch_id"]
    approve = client.post(
        f"/v1/patches/{patch_id}/approve",
        json={"reason": "Exact master evidence checked"},
        headers={"X-API-Key": "dev-operator-key"},
    )
    assert approve.status_code == 200
    apply = client.post(
        f"/v1/patches/{patch_id}/apply",
        headers={
            "X-API-Key": "dev-operator-key",
            "Idempotency-Key": "api-apply-1",
        },
    )
    assert apply.status_code == 200
    assert apply.json()["status"] == "VERIFIED"
    replay = client.post(
        f"/v1/patches/{patch_id}/apply",
        headers={
            "X-API-Key": "dev-operator-key",
            "Idempotency-Key": "api-apply-1",
        },
    )
    assert replay.json()["idempotent_replay"] is True
    metrics = client.get("/metrics").text
    assert "feedguard_scan_requests_total" in metrics
    assert "feedguard_post_apply_verifications_total" in metrics


@pytest.mark.integration
def test_openapi_contains_all_v1_endpoints(client: TestClient) -> None:
    paths = set(client.get("/openapi.json").json()["paths"])
    assert {
        "/v1/scans",
        "/v1/scans/{scan_id}",
        "/v1/patches/{patch_id}/approve",
        "/v1/patches/{patch_id}/apply",
        "/v1/patches/{patch_id}/rollback",
        "/v1/model",
        "/health/live",
        "/health/ready",
        "/metrics",
    } <= paths


@pytest.mark.integration
def test_signed_v2_release_evidence_is_queryable(tmp_path: Path) -> None:
    database = Database(f"sqlite:///{(tmp_path / 'release.db').as_posix()}")
    app = create_app(database=database, bundle_root=Path("artifacts/production"))
    with TestClient(app) as full_client:
        response = full_client.get(
            "/v2/releases/current",
            headers={"X-API-Key": "dev-reviewer-key"},
        )
        assert response.status_code == 200
        release = response.json()
        assert release["available"] is True
        assert release["release"] == "feedguard-v2.0.0"
        assert release["bundle_schema_version"] == 2
        assert release["signature"]["algorithm"] == "Ed25519"
        assert release["release_evidence"]["database_schema_revision"] == "0003_audit"
        assert release["database_schema_revision"] == "0003_audit"
    database.close()


@pytest.mark.integration
def test_monitoring_uses_baseline_from_verified_bundle_by_default(tmp_path: Path) -> None:
    database = Database(f"sqlite:///{(tmp_path / 'bundle-baseline.db').as_posix()}")
    app = create_app(database=database, bundle_root=Path("artifacts/production"))
    with TestClient(app) as full_client:
        response = full_client.get(
            "/v2/monitoring/drift",
            headers={"X-API-Key": "dev-reviewer-key"},
        )
        assert response.status_code == 200
        report = response.json()
        assert report["baseline_version"] == "monitoring-baseline-wdc-blocking-queries-v2"
        assert report["baseline_checksum"] is not None
    database.close()
