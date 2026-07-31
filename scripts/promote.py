from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import shutil
from pathlib import Path
from typing import Any

import pandas as pd
from mlflow.models import infer_signature

from feedguard.matching.artifact import manifest_checksum, sha256_file
from feedguard.matching.blocking import B0Blocker
from feedguard.matching.bundle import MatcherBundle
from feedguard.monitoring.promotion import build_baseline_artifact
from feedguard.security.signing import (
    SIGNATURE_FILE,
    load_private_key,
    public_key_id,
    write_manifest_signature,
)


def _code_tree_sha256() -> str:
    digest = hashlib.sha256()
    paths = [
        *Path("src").rglob("*.py"),
        *Path("configs").glob("*.yaml"),
        *Path("scripts").glob("*.py"),
        Path("pyproject.toml"),
    ]
    for path in sorted(paths, key=lambda item: item.as_posix()):
        digest.update(path.as_posix().encode())
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def promote(output: Path, *, signing_key: Path | None = None) -> dict[str, Any]:
    output.mkdir(parents=True, exist_ok=True)
    blocking_dir = output / "blocking"
    matcher_dir = output / "matcher"
    blocking_dir.mkdir(parents=True, exist_ok=True)
    matcher_dir.mkdir(parents=True, exist_ok=True)

    catalog_payload = json.loads(Path("data/fixtures/catalog.json").read_text(encoding="utf-8"))
    catalog = pd.DataFrame(catalog_payload)
    blocker = B0Blocker().fit(catalog)
    blocker.save(blocking_dir)
    catalog_path = output / "catalog.json"
    catalog_path.write_text(json.dumps(catalog_payload, indent=2), encoding="utf-8")

    source_matcher = Path("data/artifacts/experiments/e1-tfidf-lr-v1/matcher.joblib")
    matcher_path = matcher_dir / "matcher.joblib"
    shutil.copy2(source_matcher, matcher_path)
    matcher = MatcherBundle.load(matcher_path)

    feature_schema = {
        "version": "pair-features-v1",
        "columns": [
            "title_char_cosine",
            "description_char_cosine",
            "title_token_jaccard",
            "title_fuzzy_ratio",
            "brand_exact",
            "brand_unknown",
            "brand_conflict",
            "model_token_jaccard",
            "price_relative_difference",
            "currency_exact",
            "missing_fraction",
        ],
        "dtype": "float32",
    }
    input_example = pd.DataFrame(
        [
            {
                "title_left": "Sony WH1000XM5 wireless headphones",
                "description_left": "Bluetooth over-ear noise cancelling headphones",
                "brand_left": "Sony",
                "price_left": 349.99,
                "priceCurrency_left": "USD",
                "title_right": "Sony WH-1000XM5 Noise Cancelling Headphones",
                "description_right": "Wireless Bluetooth over-ear headphones",
                "brand_right": "Sony",
                "price_right": 349.99,
                "priceCurrency_right": "USD",
            }
        ]
    )
    mlflow_signature = infer_signature(
        input_example,
        pd.DataFrame({"calibrated_match_score": [0.91]}),
    )
    signature = {
        "mlflow_signature": mlflow_signature.to_dict(),
        "input_example": input_example.iloc[0].to_dict(),
        "score_semantics": {
            "name": "calibrated_match_score",
            "range": [0.0, 1.0],
            "calibration_profiles": matcher.target_prevalences,
        },
    }
    (output / "feature_schema.json").write_text(
        json.dumps(feature_schema, indent=2), encoding="utf-8"
    )
    (output / "model_signature.json").write_text(json.dumps(signature, indent=2), encoding="utf-8")

    release_evidence_path: Path | None = None
    signing_key_id: str | None = None
    if signing_key is not None:
        signing_key_id = public_key_id(load_private_key(signing_key).public_key())
        release_evidence_path = output / "release_evidence.json"
        release_evidence_path.write_text(
            json.dumps(
                {
                    "schema_version": "feedguard-release-evidence-v2",
                    "release": "feedguard-v2.0.0",
                    "source_tree_sha256": _code_tree_sha256(),
                    "database_schema_revision": "0003_audit",
                    "runtime_profile": "cpu-only-single-instance",
                    "artifact_signature": {
                        "algorithm": "Ed25519",
                        "key_id": signing_key_id,
                    },
                    "model_governance": {
                        "champion": "e1-tfidf-lr-v1",
                        "candidate": "e3-cross-encoder-onnx-fp32-v2",
                        "candidate_deployment": "offline_shadow",
                        "int8": "rejected",
                    },
                    "monitoring_baseline": "generated_during_promotion",
                    "rollback_contract": {
                        "v2_image_requires_schema": "0003_audit",
                        "v1_image_requires_v1_snapshot": True,
                    },
                },
                indent=2,
                sort_keys=True,
            ),
            encoding="utf-8",
        )

    files = {
        path.relative_to(output).as_posix(): sha256_file(path)
        for path in sorted(item for item in output.rglob("*") if item.is_file())
        if path.name not in {"manifest.json", SIGNATURE_FILE}
    }
    experiment_metrics = json.loads(
        Path("data/artifacts/experiments/e1-tfidf-lr-v1/metrics.json").read_text(encoding="utf-8")
    )
    manifest: dict[str, Any] = {
        "bundle_schema_version": 1,
        "release": "feedguard-v1.0.0",
        "code_version": {
            "scheme": "sha256-source-tree-v1",
            "sha256": _code_tree_sha256(),
        },
        "status": "approved_for_review_candidates",
        "matcher": {
            "version": matcher.version,
            "path": "matcher/matcher.joblib",
            "experiment": "e1-tfidf-lr-v1",
            "reason": "Only learned matcher satisfying independent review queue gate",
        },
        "blocking": {
            "version": blocker.config.version,
            "path": "blocking",
            "catalog_version": "demo-electronics-catalog-v1",
            "catalog_size": len(catalog),
            "catalog_checksum": sha256_file(catalog_path),
        },
        "calibration_profiles": matcher.target_prevalences,
        "thresholds": matcher.thresholds,
        "threshold_version": "review-threshold-v1",
        "ruleset_version": "ruleset-v1",
        "feature_schema": "feature_schema.json",
        "preprocessor": {
            "version": "pair-feature-extractor-v1",
            "included_in": "matcher/matcher.joblib",
        },
        "calibrator": {
            "version": "platt-prior-adjustment-v1",
            "included_in": "matcher/matcher.joblib",
        },
        "runtime_input_schema": "feedguard.domain.models.ProductInput:v1",
        "model_signature": "model_signature.json",
        "runtime_dependencies": {
            package: importlib.metadata.version(package)
            for package in ("numpy", "scikit-learn", "joblib")
        },
        "evaluation": {
            "blocking_recall_at_20": 1.0,
            "profile10_queue_precision": experiment_metrics["profiles"][
                "match_prevalence_10pct_v1"
            ]["queue_precision"],
            "profile10_queue_recall": experiment_metrics["profiles"]["match_prevalence_10pct_v1"][
                "recall"
            ],
            "unseen_pr_auc": experiment_metrics["splits"]["test_unseen_primary"]["pr_auc"],
        },
        "data_manifest_sha256": sha256_file(Path("data/manifest.json")),
        "files": files,
    }
    if release_evidence_path is not None:
        manifest["release_evidence"] = release_evidence_path.name
    manifest["manifest_checksum"] = manifest_checksum(manifest)
    (output / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8"
    )
    monitoring_path = output / "monitoring_baseline.json"
    monitoring = build_baseline_artifact(
        bundle_root=output,
        source_path=Path("data/processed/blocking_queries.parquet"),
        output_path=monitoring_path,
        baseline_version="monitoring-baseline-wdc-blocking-queries-v2",
    )
    manifest["files"]["monitoring_baseline.json"] = sha256_file(monitoring_path)
    manifest["monitoring_baseline"] = {
        "path": "monitoring_baseline.json",
        "version": monitoring["baseline_version"],
        "checksum": monitoring["checksum"],
        "sample_count": monitoring["sample_count"],
    }
    if signing_key is not None:
        manifest["bundle_schema_version"] = 2
        manifest["release"] = "feedguard-v2.0.0"
        manifest["signature"] = {
            "algorithm": "Ed25519",
            "path": SIGNATURE_FILE,
            "key_id": signing_key_id,
        }
    manifest["manifest_checksum"] = manifest_checksum(manifest)
    (output / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8"
    )
    if signing_key is not None:
        write_manifest_signature(output / "manifest.json", signing_key)
    print(json.dumps(manifest, indent=2))
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path("artifacts/production"))
    parser.add_argument("--signing-key", type=Path)
    args = parser.parse_args()
    promote(args.output, signing_key=args.signing_key)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
