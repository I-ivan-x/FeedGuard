from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pandas as pd

from feedguard.matching.artifact import ProductionBundle, sha256_file
from feedguard.monitoring.profile import build_baseline, observations_from_records


def build_baseline_artifact(
    *,
    bundle_root: Path,
    source_path: Path,
    output_path: Path,
    baseline_version: str,
) -> dict[str, Any]:
    bundle = ProductionBundle.load(bundle_root)
    frame = pd.read_parquet(source_path)
    frame = frame.where(pd.notna(frame), None)
    records = frame.to_dict(orient="records")
    observations = observations_from_records(records, bundle)
    baseline = build_baseline(
        observations,
        baseline_version=baseline_version,
        source_version="wdc-blocking-queries-v1",
        lineage={
            "source_type": "REAL_WDC_QUERY_SPLIT",
            "synthetic": False,
            "source_file": source_path.name,
            "source_file_sha256": sha256_file(source_path),
            "bundle_release": bundle.manifest["release"],
            "matcher_version": bundle.manifest["matcher"]["version"],
            "blocking_version": bundle.manifest["blocking"]["version"],
            "catalog_version": bundle.manifest["blocking"]["catalog_version"],
            "catalog_checksum": bundle.manifest["blocking"]["catalog_checksum"],
            "data_manifest_sha256": bundle.manifest["data_manifest_sha256"],
            "monitoring_policy_version": "monitoring-policy-v2",
        },
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = output_path.with_suffix(".tmp")
    temporary.write_text(
        json.dumps(baseline.model_dump(mode="json"), indent=2, sort_keys=True),
        encoding="utf-8",
    )
    os.replace(temporary, output_path)
    return baseline.model_dump(mode="json")
