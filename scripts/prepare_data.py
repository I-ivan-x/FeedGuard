from __future__ import annotations

import argparse
import json
import zipfile
from pathlib import Path
from typing import Any

import pandas as pd

from feedguard.data.wdc import (
    assert_offer_disjoint,
    make_catalog_and_queries,
    offer_ids,
    profile_manifest,
    read_multiclass,
    read_pairwise,
    remove_pairs_with_offer_overlap,
    sha256_file,
    write_manifest,
)
from feedguard.matching.blocking import B0Blocker

PAIR_FILES = {
    "train": "wdcproducts80cc20rnd000un_train_medium.json.gz",
    "validation": "wdcproducts80cc20rnd000un_valid_medium.json.gz",
    "test_seen": "wdcproducts80cc20rnd000un_gs.json.gz",
    "test_unseen": "wdcproducts80cc20rnd100un_gs.json.gz",
}
MULTI_FILES = {
    "train": "wdcproductsmulti80cc20rnd000un_train_medium.json.gz",
    "validation": "wdcproductsmulti80cc20rnd000un_valid_medium.json.gz",
    "test_seen": "wdcproductsmulti80cc20rnd000un_gs.json.gz",
    "test_unseen": "wdcproductsmulti80cc20rnd100un_gs.json.gz",
}
ADDITIONAL_MULTI = "wdcproductsmulti80cc20rnd100un_valid_medium.json.gz"


def extract_required(raw: Path) -> None:
    targets = {
        "80pair.zip": raw / "80pair",
        "80multi.zip": raw / "80multi",
        "val_pair.zip": raw / "val_pair",
        "val_multi.zip": raw / "val_multi",
    }
    for archive_name, destination in targets.items():
        destination.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(raw / archive_name) as archive:
            archive.extractall(destination)
    nested = raw / "val_multi" / "80multi_addvalid.zip"
    nested_target = raw / "val_multi" / "80multi_addvalid"
    nested_target.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(nested) as archive:
        archive.extractall(nested_target)


def prepare(raw: Path, processed: Path, artifacts: Path, manifest_path: Path) -> None:
    extract_required(raw)
    processed.mkdir(parents=True, exist_ok=True)

    pair_frames = {
        split: read_pairwise(raw / "80pair" / filename) for split, filename in PAIR_FILES.items()
    }
    # Alternative seen/unseen test variants are not treated as simultaneous splits.
    # The primary unseen setup is strictly disjoint across train/validation/test.
    assert_offer_disjoint(
        {
            "train": pair_frames["train"],
            "validation": pair_frames["validation"],
            "test_unseen": pair_frames["test_unseen"],
        }
    )
    seen_clean, seen_overlap = remove_pairs_with_offer_overlap(
        [pair_frames["train"], pair_frames["validation"]], pair_frames["test_seen"]
    )
    multi_frames = {
        split: read_multiclass(raw / "80multi" / filename)
        for split, filename in MULTI_FILES.items()
    }
    additional = read_multiclass(raw / "val_multi" / "80multi_addvalid" / ADDITIONAL_MULTI)

    output_files: dict[str, dict[str, Any]] = {}
    for family, frames in (("pair", pair_frames), ("multi", multi_frames)):
        for split, frame in frames.items():
            output = processed / f"{family}_{split}.parquet"
            frame.to_parquet(output, index=False)
            output_files[output.name] = {
                "rows": len(frame),
                "sha256": sha256_file(output),
                "source_split": split,
            }

    seen_clean_output = processed / "pair_test_seen_leakage_safe.parquet"
    seen_clean.to_parquet(seen_clean_output, index=False)
    output_files[seen_clean_output.name] = {
        "rows": len(seen_clean),
        "sha256": sha256_file(seen_clean_output),
        "source_split": "test_seen_with_overlapping_offers_removed",
    }

    additional_output = processed / "multi_additional_validation.parquet"
    additional.to_parquet(additional_output, index=False)
    output_files[additional_output.name] = {
        "rows": len(additional),
        "sha256": sha256_file(additional_output),
        "source_split": "additional_validation_100un_medium",
    }

    catalog, queries = make_catalog_and_queries(multi_frames["train"], additional)
    catalog_output = processed / "catalog.parquet"
    query_output = processed / "blocking_queries.parquet"
    catalog.to_parquet(catalog_output, index=False)
    queries.to_parquet(query_output, index=False)
    output_files[catalog_output.name] = {
        "rows": len(catalog),
        "sha256": sha256_file(catalog_output),
        "source_split": "train_anchor_per_cluster",
    }
    output_files[query_output.name] = {
        "rows": len(queries),
        "sha256": sha256_file(query_output),
        "source_split": "additional_validation_reference_10pct",
    }

    blocker = B0Blocker().fit(catalog)
    catalog_by_id = {
        str(record["id"]): record for record in catalog.fillna("").to_dict(orient="records")
    }
    candidate_rows: list[dict[str, Any]] = []
    for query in queries.fillna("").to_dict(orient="records"):
        for rank, candidate in enumerate(blocker.retrieve(query, top_k=20), start=1):
            catalog_record = catalog_by_id[candidate["catalog_id"]]
            row: dict[str, Any] = {
                "pair_id": f"{query['id']}#{candidate['catalog_id']}",
                "query_id": str(query["id"]),
                "catalog_id": str(candidate["catalog_id"]),
                "rank": rank,
                "blocking_score": candidate["score"],
                "label": int(str(query["cluster_id"]) == str(catalog_record["cluster_id"])),
                "evaluation_slice": query["evaluation_slice"],
                "query_has_catalog_match": bool(query["has_catalog_match"]),
            }
            for field in ("title", "description", "brand", "price", "priceCurrency", "cluster_id"):
                row[f"{field}_left"] = query.get(field, "")
                row[f"{field}_right"] = catalog_record.get(field, "")
            candidate_rows.append(row)
    candidates = pd.DataFrame(candidate_rows)
    candidate_output = processed / "blocking_candidates.parquet"
    candidates.to_parquet(candidate_output, index=False)
    output_files[candidate_output.name] = {
        "rows": len(candidates),
        "sha256": sha256_file(candidate_output),
        "source_split": "frozen_b0_top20_candidates",
    }
    blocking_checksums = blocker.save(artifacts / "blocking")
    metrics = {
        "recall_at_5": blocker.recall_at(queries, 5),
        "recall_at_20": blocker.recall_at(queries, 20),
        "eligible_queries": int(queries["has_catalog_match"].sum()),
        "all_queries": len(queries),
    }
    source_hashes = {path.name: sha256_file(path) for path in sorted(raw.glob("*.zip"))}
    manifest = {
        "schema_version": 1,
        "dataset": "WDC Products 80% corner-cases / medium development",
        "seed": 20260731,
        "official_splits_preserved": True,
        "split_audit": {
            "train_validation_offer_overlap": len(
                offer_ids(pair_frames["train"]) & offer_ids(pair_frames["validation"])
            ),
            "train_unseen_test_offer_overlap": len(
                offer_ids(pair_frames["train"]) & offer_ids(pair_frames["test_unseen"])
            ),
            "validation_unseen_test_offer_overlap": len(
                offer_ids(pair_frames["validation"]) & offer_ids(pair_frames["test_unseen"])
            ),
            "seen_test_overlap_offer_ids": sorted(seen_overlap),
            "seen_test_policy": "raw retained; leakage-safe diagnostic drops affected pairs",
        },
        "source_hashes": source_hashes,
        "outputs": output_files,
        "blocking": {
            "version": blocker.config.version,
            "checksums": blocking_checksums,
            "metrics": metrics,
        },
        "calibration_profiles": profile_manifest(),
    }
    write_manifest(manifest_path, manifest)
    print(json.dumps(manifest["blocking"], indent=2))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--raw", type=Path, default=Path("data/raw"))
    parser.add_argument("--processed", type=Path, default=Path("data/processed"))
    parser.add_argument("--artifacts", type=Path, default=Path("data/artifacts"))
    parser.add_argument("--manifest", type=Path, default=Path("data/manifest.json"))
    args = parser.parse_args()
    prepare(args.raw, args.processed, args.artifacts, args.manifest)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
