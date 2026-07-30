from __future__ import annotations

import hashlib
import json
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

PAIR_REQUIRED = {
    "id_left",
    "id_right",
    "title_left",
    "title_right",
    "cluster_id_left",
    "cluster_id_right",
    "pair_id",
    "label",
    "is_hard_negative",
}
MULTI_REQUIRED = {
    "id",
    "title",
    "cluster_id",
    "label",
    "unseen",
}


@dataclass(frozen=True)
class PreparedPaths:
    pair_train: Path
    pair_validation: Path
    pair_test_seen: Path
    pair_test_unseen: Path
    multi_train: Path
    multi_validation: Path
    multi_test_seen: Path
    multi_test_unseen: Path
    additional_validation: Path


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_pairwise(path: Path) -> pd.DataFrame:
    frame = pd.read_json(path, compression="gzip", lines=True)
    missing = PAIR_REQUIRED - set(frame.columns)
    if missing:
        raise ValueError(f"{path} missing pair-wise fields: {sorted(missing)}")
    frame["pair_id"] = frame["pair_id"].astype(str)
    frame["label"] = frame["label"].astype("int8")
    frame["is_hard_negative"] = frame["is_hard_negative"].astype(bool)
    return frame


def read_multiclass(path: Path) -> pd.DataFrame:
    frame = pd.read_json(path, compression="gzip", lines=True)
    missing = MULTI_REQUIRED - set(frame.columns)
    if missing:
        raise ValueError(f"{path} missing multi-class fields: {sorted(missing)}")
    frame["id"] = frame["id"].astype(str)
    frame["cluster_id"] = frame["cluster_id"].astype(str)
    frame["unseen"] = frame["unseen"].astype(bool)
    return frame


def assert_offer_disjoint(pair_frames: dict[str, pd.DataFrame]) -> None:
    seen: dict[str, str] = {}
    for split, frame in pair_frames.items():
        offer_ids = set(frame["id_left"].astype(str)) | set(frame["id_right"].astype(str))
        for offer_id in offer_ids:
            previous = seen.get(offer_id)
            if previous is not None and previous != split:
                raise ValueError(f"offer {offer_id} occurs in both {previous} and {split}")
            seen[offer_id] = split


def offer_ids(frame: pd.DataFrame) -> set[str]:
    return set(frame["id_left"].astype(str)) | set(frame["id_right"].astype(str))


def remove_pairs_with_offer_overlap(
    reference_frames: list[pd.DataFrame], target: pd.DataFrame
) -> tuple[pd.DataFrame, set[str]]:
    reference_ids: set[str] = set()
    for frame in reference_frames:
        reference_ids.update(offer_ids(frame))
    overlap = offer_ids(target) & reference_ids
    clean = target[
        ~target["id_left"].astype(str).isin(overlap) & ~target["id_right"].astype(str).isin(overlap)
    ].copy()
    return clean.reset_index(drop=True), overlap


def make_catalog_and_queries(
    train: pd.DataFrame,
    additional_validation: pd.DataFrame,
    *,
    seed: int = 20260731,
    reference_match_prevalence: float = 0.10,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Build a frozen catalog and a 10/90 reference query stream.

    One deterministic anchor per training cluster is used as the catalog. Additional
    validation records with a catalog cluster are positive queries; all other clusters
    are negative queries. Exact self matches are excluded.
    """

    rng = random.Random(seed)
    catalog = (
        train.sort_values(["cluster_id", "id"])
        .drop_duplicates("cluster_id", keep="first")
        .copy()
        .reset_index(drop=True)
    )
    catalog_ids = set(catalog["id"].astype(str))
    catalog_clusters = set(catalog["cluster_id"].astype(str))
    queries = additional_validation[
        ~additional_validation["id"].astype(str).isin(catalog_ids)
    ].copy()
    queries["has_catalog_match"] = queries["cluster_id"].astype(str).isin(catalog_clusters)

    positives = list(queries.index[queries["has_catalog_match"]])
    negatives = list(queries.index[~queries["has_catalog_match"]])
    rng.shuffle(positives)
    rng.shuffle(negatives)
    if not positives or not negatives:
        raise ValueError("custom blocking split requires positive and negative queries")

    positive_count = min(
        len(positives),
        max(
            1, round(len(negatives) * reference_match_prevalence / (1 - reference_match_prevalence))
        ),
    )
    selected = positives[:positive_count] + negatives
    rng.shuffle(selected)
    queries = queries.loc[selected].reset_index(drop=True)

    clusters = sorted(queries["cluster_id"].astype(str).unique())
    rng.shuffle(clusters)
    calibration_clusters = set(clusters[: len(clusters) // 2])
    queries["evaluation_slice"] = (
        queries["cluster_id"]
        .astype(str)
        .map(lambda value: "calibration" if value in calibration_clusters else "threshold")
    )
    return catalog.reset_index(drop=True), queries


def profile_manifest() -> dict[str, dict[str, Any]]:
    return {
        "match_prevalence_1pct_v1": {
            "target_prevalence": 0.01,
            "method": "prior_probability_reweighting",
        },
        "match_prevalence_5pct_v1": {
            "target_prevalence": 0.05,
            "method": "prior_probability_reweighting",
        },
        "match_prevalence_10pct_v1": {
            "target_prevalence": 0.10,
            "method": "reference_sampling",
        },
    }


def write_manifest(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
