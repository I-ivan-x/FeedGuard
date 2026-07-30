from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from feedguard.api.app import create_app
from feedguard.domain.models import ProductInput, ScanRequest
from feedguard.matching.artifact import ProductionBundle, manifest_checksum
from feedguard.persistence.database import Database
from feedguard.services.scan import ScanService


@pytest.mark.safety
def test_corrupt_artifact_forces_observable_rules_only_mode(tmp_path: Path) -> None:
    bundle_copy = tmp_path / "bundle"
    shutil.copytree("artifacts/production", bundle_copy)
    matcher = bundle_copy / "matcher" / "matcher.joblib"
    matcher.write_bytes(matcher.read_bytes() + b"tamper")
    database = Database(f"sqlite:///{(tmp_path / 'artifact.db').as_posix()}")
    app = create_app(database=database, bundle_root=bundle_copy)
    with TestClient(app) as client:
        ready = client.get("/health/ready").json()
        assert ready["mode"] == "DEGRADED_RULES_ONLY"
        assert ready["artifact_incompatible"] is True
        assert "file_checksum_mismatch" in ready["reason"]
        metrics = client.get("/metrics").text
        assert "feedguard_artifact_incompatible 1.0" in metrics
    database.close()


@pytest.mark.safety
@pytest.mark.parametrize(
    "incompatibility",
    [
        "dependency_version",
        "threshold_profile",
        "matcher_path",
        "blocking_version",
        "path_traversal",
    ],
)
def test_component_incompatibilities_fail_to_observable_rules_only(
    tmp_path: Path,
    incompatibility: str,
) -> None:
    bundle_copy = tmp_path / incompatibility
    shutil.copytree("artifacts/production", bundle_copy)
    manifest_path = bundle_copy / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if incompatibility == "dependency_version":
        manifest["runtime_dependencies"]["numpy"] = "0.0.0-incompatible"
    elif incompatibility == "threshold_profile":
        manifest["calibration_profiles"].pop("match_prevalence_10pct_v1")
    elif incompatibility == "matcher_path":
        manifest["matcher"]["path"] = "matcher/missing.joblib"
    elif incompatibility == "blocking_version":
        manifest["blocking"]["version"] = "incompatible-blocker"
    else:
        manifest["matcher"]["path"] = "../outside.joblib"
    manifest["manifest_checksum"] = manifest_checksum(manifest)
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    database = Database(f"sqlite:///{(tmp_path / f'{incompatibility}.db').as_posix()}")
    app = create_app(database=database, bundle_root=bundle_copy)
    with TestClient(app) as client:
        ready = client.get("/health/ready").json()
        assert ready["mode"] == "DEGRADED_RULES_ONLY"
        assert ready["model_available"] is False
        assert ready["artifact_incompatible"] is True
        assert ready["reason"]
    database.close()


@pytest.mark.safety
def test_runtime_matcher_timeout_keeps_rules_and_drops_model_findings(
    tmp_path: Path,
) -> None:
    database = Database(f"sqlite:///{(tmp_path / 'timeout.db').as_posix()}")
    database.initialize()
    database.seed_master_records(Path("data/fixtures/master_records.json"))
    bundle = ProductionBundle.load(Path("artifacts/production"))

    def timeout(*_args, **_kwargs):
        raise TimeoutError("injected matcher timeout")

    bundle.matcher.calibrated_scores = timeout  # type: ignore[method-assign]
    result = ScanService(database, bundle).scan(
        ScanRequest(
            products=[
                ProductInput(
                    offer_id="timeout",
                    source_product_id="src-missing-brand-sony",
                    title="Sony headphones",
                )
            ]
        )
    )
    assert result.model_available is False
    assert result.model_status_reason == "runtime_matcher_failure"
    assert result.matches["timeout"] == []
    assert result.patches[0].field_name == "brand"
    database.close()
