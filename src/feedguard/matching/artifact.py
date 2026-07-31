from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from feedguard.matching.blocking import B0Blocker
from feedguard.matching.bundle import MatcherBundle
from feedguard.matching.features import BASE_FEATURE_NAMES
from feedguard.security.signing import (
    SIGNATURE_FILE,
    SignatureVerificationError,
    load_trusted_public_keys,
    verify_manifest_signature,
)


class ArtifactIncompatible(RuntimeError):
    pass


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def manifest_checksum(payload: dict[str, Any]) -> str:
    canonical = dict(payload)
    canonical.pop("manifest_checksum", None)
    return hashlib.sha256(
        json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


@dataclass
class ProductionBundle:
    root: Path
    manifest: dict[str, Any]
    blocker: B0Blocker
    matcher: MatcherBundle

    def release_evidence(self) -> dict[str, Any] | None:
        relative = self.manifest.get("release_evidence")
        if not isinstance(relative, str):
            return None
        path = (self.root / relative).resolve()
        if not path.is_relative_to(self.root):
            raise ArtifactIncompatible("release_evidence_path_outside_bundle")
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ArtifactIncompatible("release_evidence_invalid") from exc
        if not isinstance(payload, dict):
            raise ArtifactIncompatible("release_evidence_not_object")
        return payload

    @classmethod
    def load(
        cls,
        root: Path,
        *,
        trusted_public_keys: Path | None = None,
    ) -> ProductionBundle:
        root = root.resolve()
        manifest_path = root / "manifest.json"
        if not manifest_path.exists():
            raise ArtifactIncompatible("manifest_missing")
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ArtifactIncompatible("manifest_invalid") from exc
        if not isinstance(manifest, dict):
            raise ArtifactIncompatible("manifest_not_object")
        schema_version = manifest.get("bundle_schema_version")
        if schema_version not in {1, 2}:
            raise ArtifactIncompatible("bundle_schema_unsupported")
        if manifest.get("manifest_checksum") != manifest_checksum(manifest):
            raise ArtifactIncompatible("manifest_checksum_mismatch")
        if schema_version == 2:
            key_path = trusted_public_keys or Path(
                os.getenv(
                    "FEEDGUARD_TRUSTED_PUBLIC_KEYS",
                    "configs/trusted_public_keys.json",
                )
            )
            try:
                keys = load_trusted_public_keys(key_path)
                verify_manifest_signature(manifest, root / SIGNATURE_FILE, keys)
            except SignatureVerificationError as exc:
                raise ArtifactIncompatible(str(exc)) from exc
        files = manifest.get("files")
        if not isinstance(files, dict):
            raise ArtifactIncompatible("file_checksums_missing")
        for relative, expected in files.items():
            if not isinstance(relative, str) or not isinstance(expected, str):
                raise ArtifactIncompatible("file_checksum_entry_invalid")
            path = (root / relative).resolve()
            if not path.is_relative_to(root):
                raise ArtifactIncompatible(f"file_path_outside_bundle:{relative}")
            if not path.is_file() or sha256_file(path) != expected:
                raise ArtifactIncompatible(f"file_checksum_mismatch:{relative}")
        runtime = manifest.get("runtime_dependencies", {})
        if not isinstance(runtime, dict):
            raise ArtifactIncompatible("runtime_dependencies_invalid")
        for package, expected in runtime.items():
            if not isinstance(package, str) or not isinstance(expected, str):
                raise ArtifactIncompatible("runtime_dependency_entry_invalid")
            try:
                actual = importlib.metadata.version(package)
            except importlib.metadata.PackageNotFoundError as exc:
                raise ArtifactIncompatible(f"dependency_missing:{package}") from exc
            if actual != expected:
                raise ArtifactIncompatible(
                    f"dependency_version_mismatch:{package}:{actual}!={expected}"
                )
        thresholds = manifest.get("thresholds", {})
        profiles = manifest.get("calibration_profiles", {})
        if not isinstance(thresholds, dict) or not isinstance(profiles, dict):
            raise ArtifactIncompatible("threshold_profiles_invalid")
        if set(thresholds) != set(profiles):
            raise ArtifactIncompatible("threshold_profile_mismatch")
        if any(
            not isinstance(value, (int, float)) or not 0.0 <= value <= 1.0
            for value in thresholds.values()
        ):
            raise ArtifactIncompatible("threshold_value_invalid")
        if any(
            not isinstance(value, (int, float)) or not 0.0 < value < 1.0
            for value in profiles.values()
        ):
            raise ArtifactIncompatible("calibration_profile_value_invalid")

        matcher_entry = manifest.get("matcher")
        blocking_entry = manifest.get("blocking")
        if not isinstance(matcher_entry, dict) or not isinstance(blocking_entry, dict):
            raise ArtifactIncompatible("component_manifest_invalid")
        if not all(
            isinstance(entry.get(field), str)
            for entry, fields in (
                (matcher_entry, ("path", "version")),
                (blocking_entry, ("path", "version")),
            )
            for field in fields
        ):
            raise ArtifactIncompatible("component_manifest_field_invalid")
        matcher_path = (root / matcher_entry["path"]).resolve()
        blocking_path = (root / blocking_entry["path"]).resolve()
        if not matcher_path.is_relative_to(root) or not blocking_path.is_relative_to(root):
            raise ArtifactIncompatible("component_path_outside_bundle")
        try:
            matcher = MatcherBundle.load(matcher_path)
        except Exception as exc:
            raise ArtifactIncompatible("matcher_load_failed") from exc
        if matcher.version != matcher_entry["version"]:
            raise ArtifactIncompatible("matcher_version_mismatch")
        if matcher.thresholds != thresholds:
            raise ArtifactIncompatible("matcher_threshold_mismatch")
        if matcher.target_prevalences != profiles:
            raise ArtifactIncompatible("matcher_profile_mismatch")
        try:
            blocker = B0Blocker.load(blocking_path)
        except Exception as exc:
            raise ArtifactIncompatible("blocking_load_failed") from exc
        if blocker.config.version != blocking_entry["version"]:
            raise ArtifactIncompatible("blocking_version_mismatch")
        catalog_path = root / "catalog.json"
        if blocking_entry.get("catalog_checksum") != sha256_file(catalog_path):
            raise ArtifactIncompatible("catalog_checksum_mismatch")

        if manifest.get("runtime_input_schema") != "feedguard.domain.models.ProductInput:v1":
            raise ArtifactIncompatible("runtime_input_schema_mismatch")
        feature_schema_path = manifest.get("feature_schema")
        signature_path = manifest.get("model_signature")
        if not isinstance(feature_schema_path, str) or not isinstance(signature_path, str):
            raise ArtifactIncompatible("schema_manifest_invalid")
        try:
            feature_schema = json.loads((root / feature_schema_path).read_text(encoding="utf-8"))
            signature = json.loads((root / signature_path).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ArtifactIncompatible("schema_document_invalid") from exc
        expected_features = list(BASE_FEATURE_NAMES)
        if matcher.embedding_model:
            expected_features.append("minilm_cosine")
        if (
            not isinstance(feature_schema, dict)
            or feature_schema.get("version") != "pair-features-v1"
            or feature_schema.get("columns") != expected_features
        ):
            raise ArtifactIncompatible("feature_schema_mismatch")
        mlflow_signature = (
            signature.get("mlflow_signature") if isinstance(signature, dict) else None
        )
        if (
            not isinstance(mlflow_signature, dict)
            or not isinstance(mlflow_signature.get("inputs"), str)
            or not isinstance(mlflow_signature.get("outputs"), str)
            or not isinstance(signature.get("input_example"), dict)
        ):
            raise ArtifactIncompatible("mlflow_signature_invalid")
        try:
            json.loads(mlflow_signature["inputs"])
            json.loads(mlflow_signature["outputs"])
        except json.JSONDecodeError as exc:
            raise ArtifactIncompatible("mlflow_signature_invalid") from exc
        return cls(root=root, manifest=manifest, blocker=blocker, matcher=matcher)
