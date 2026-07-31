from __future__ import annotations

import hashlib
import json
from collections import Counter
from typing import Any

import numpy as np
import pandas as pd

from feedguard.config import MONITORING_CONFIG
from feedguard.matching.artifact import ProductionBundle
from feedguard.monitoring.schema import (
    CategoricalReference,
    MonitoringBaseline,
    MonitoringObservation,
    NumericReference,
)

MISSING = "__MISSING__"


def canonical_json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def payload_checksum(payload: Any) -> str:
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def _clean(value: Any) -> str:
    if value is None:
        return ""
    try:
        if bool(pd.isna(value)):
            return ""
    except (TypeError, ValueError):
        pass
    return str(value).strip()


def _pair_frame(query: dict[str, Any], candidates: list[dict[str, Any]]) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    for candidate in candidates:
        right = candidate["record"]
        row: dict[str, Any] = {}
        for field in ("title", "description", "brand", "price", "priceCurrency"):
            row[f"{field}_left"] = _clean(query.get(field))
            row[f"{field}_right"] = _clean(right.get(field))
        rows.append(row)
    return pd.DataFrame(rows)


def observations_from_records(
    records: list[dict[str, Any]],
    bundle: ProductionBundle,
) -> list[MonitoringObservation]:
    profile = "match_prevalence_10pct_v1"
    threshold = float(bundle.matcher.thresholds[profile])
    observations: list[MonitoringObservation] = []
    for record in records:
        title = _clean(record.get("title"))
        description = _clean(record.get("description"))
        brand = _clean(record.get("brand"))
        candidates = bundle.blocker.retrieve(
            {
                "id": _clean(record.get("id") or record.get("offer_id")),
                "title": title,
                "brand": brand,
            },
            top_k=20,
        )
        scores = (
            bundle.matcher.calibrated_scores(_pair_frame(record, candidates), profile)
            if candidates
            else np.asarray([], dtype=float)
        )
        champion_score = float(np.max(scores)) if len(scores) else None
        blocking_score = (
            max(float(candidate["score"]) for candidate in candidates) if candidates else None
        )
        observations.append(
            MonitoringObservation(
                title_length=float(len(title)),
                description_length=float(len(description)) if description else None,
                candidate_count=float(len(candidates)),
                blocking_top_score=blocking_score,
                champion_score=champion_score,
                challenger_score=None,
                brand_known="known" if brand else MISSING,
                currency=_clean(record.get("priceCurrency")) or MISSING,
                availability=_clean(record.get("availability")) or MISSING,
                match_decision=(
                    "review_candidate"
                    if champion_score is not None and champion_score >= threshold
                    else "insufficient_duplicate_evidence"
                ),
                challenger_status="offline_shadow",
                disagreement=False,
                fallback=False,
            )
        )
    return observations


def observations_from_scans(rows: list[tuple[str, str]]) -> list[MonitoringObservation]:
    observations: list[MonitoringObservation] = []
    for request_json, result_json in rows:
        request = json.loads(request_json)
        result = json.loads(result_json)
        by_offer = result.get("matches", {})
        for product in request.get("products", []):
            matches = by_offer.get(product.get("offer_id"), [])
            champion_scores = [
                float(match["score"]) for match in matches if match.get("score") is not None
            ]
            challenger_scores = [
                float(match["challenger_score"])
                for match in matches
                if match.get("challenger_score") is not None
            ]
            observations.append(
                MonitoringObservation(
                    title_length=float(len(_clean(product.get("title")))),
                    description_length=(
                        float(len(_clean(product.get("description"))))
                        if _clean(product.get("description"))
                        else None
                    ),
                    candidate_count=float(len(matches)),
                    blocking_top_score=(
                        max(
                            float(match.get("evidence", {}).get("blocking_score", 0.0))
                            for match in matches
                        )
                        if matches
                        else None
                    ),
                    champion_score=max(champion_scores) if champion_scores else None,
                    challenger_score=max(challenger_scores) if challenger_scores else None,
                    brand_known="known" if _clean(product.get("brand")) else MISSING,
                    currency=(_clean((product.get("price") or {}).get("currency")) or MISSING),
                    availability=_clean(product.get("availability")) or MISSING,
                    match_decision=(
                        "review_candidate"
                        if any(match.get("decision") == "review_candidate" for match in matches)
                        else "insufficient_duplicate_evidence"
                    ),
                    challenger_status=(
                        str(matches[0].get("challenger_status", "not_configured"))
                        if matches
                        else "not_configured"
                    ),
                    disagreement=any(bool(match.get("model_disagreement")) for match in matches),
                    fallback=not bool(result.get("model_available")),
                )
            )
    return observations


def _numeric_reference(
    observations: list[MonitoringObservation],
    name: str,
) -> NumericReference:
    raw = [getattr(observation, name) for observation in observations]
    values = np.asarray([float(value) for value in raw if value is not None], dtype=float)
    missing_rate = 1.0 - (len(values) / len(raw))
    minimum = int(MONITORING_CONFIG["minimum_window_size"])
    enabled = len(values) >= minimum
    if not len(values):
        return NumericReference(
            bin_edges=[],
            probabilities=[],
            missing_rate=missing_rate,
            enabled=False,
        )
    quantiles = np.quantile(values, np.linspace(0.1, 0.9, 9))
    edges = sorted({float(value) for value in quantiles})
    if len(edges) == 1 and np.all(values == edges[0]):
        edges = [edges[0]]
    histogram, _ = np.histogram(values, bins=[-np.inf, *edges, np.inf])
    probabilities = (histogram / histogram.sum()).astype(float).tolist()
    return NumericReference(
        bin_edges=edges,
        probabilities=probabilities,
        missing_rate=missing_rate,
        enabled=enabled,
    )


def _categorical_reference(
    observations: list[MonitoringObservation],
    name: str,
) -> CategoricalReference:
    values = [str(getattr(observation, name) or MISSING) for observation in observations]
    counts = Counter(values)
    missing_rate = counts.get(MISSING, 0) / len(values)
    nonmissing = len(values) - counts.get(MISSING, 0)
    minimum = int(MONITORING_CONFIG["minimum_window_size"])
    return CategoricalReference(
        probabilities={key: count / len(values) for key, count in sorted(counts.items())},
        missing_rate=missing_rate,
        enabled=nonmissing >= minimum,
    )


def build_baseline(
    observations: list[MonitoringObservation],
    *,
    baseline_version: str,
    source_version: str,
    lineage: dict[str, Any],
) -> MonitoringBaseline:
    minimum = int(MONITORING_CONFIG["minimum_window_size"])
    if len(observations) < minimum:
        raise ValueError(f"baseline requires at least {minimum} observations")
    numeric = {
        name: _numeric_reference(observations, name)
        for name in MONITORING_CONFIG["tracked_numeric"]
    }
    categorical = {
        name: _categorical_reference(observations, name)
        for name in MONITORING_CONFIG["tracked_categorical"]
    }
    behavior_rates = {
        "review_candidate_rate": sum(
            item.match_decision == "review_candidate" for item in observations
        )
        / len(observations),
        "disagreement_rate": sum(item.disagreement for item in observations) / len(observations),
        "fallback_rate": sum(item.fallback for item in observations) / len(observations),
    }
    unsigned = {
        "schema_version": "feedguard-monitoring-baseline-v2",
        "baseline_version": baseline_version,
        "source_version": source_version,
        "sample_count": len(observations),
        "numeric": {key: value.model_dump(mode="json") for key, value in numeric.items()},
        "categorical": {key: value.model_dump(mode="json") for key, value in categorical.items()},
        "behavior_rates": behavior_rates,
        "lineage": lineage,
    }
    return MonitoringBaseline(
        **unsigned,
        checksum=payload_checksum(unsigned),
    )


def verify_baseline(baseline: MonitoringBaseline) -> bool:
    payload = baseline.model_dump(mode="json", exclude={"checksum", "created_at"})
    return payload_checksum(payload) == baseline.checksum
