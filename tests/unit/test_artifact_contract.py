from __future__ import annotations

import json
from pathlib import Path

import pytest

from feedguard.matching.artifact import (
    ArtifactIncompatible,
    ProductionBundle,
    manifest_checksum,
)


def test_manifest_checksum_ignores_its_own_value() -> None:
    payload = {"bundle_schema_version": 1, "files": {"x": "y"}}
    checksum = manifest_checksum(payload)
    payload["manifest_checksum"] = checksum
    assert manifest_checksum(payload) == checksum


def test_missing_manifest_fails_closed(tmp_path: Path) -> None:
    with pytest.raises(ArtifactIncompatible, match="manifest_missing"):
        ProductionBundle.load(tmp_path)


def test_bad_manifest_checksum_fails_closed(tmp_path: Path) -> None:
    (tmp_path / "manifest.json").write_text(
        json.dumps(
            {
                "bundle_schema_version": 1,
                "files": {},
                "manifest_checksum": "wrong",
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ArtifactIncompatible, match="manifest_checksum_mismatch"):
        ProductionBundle.load(tmp_path)
