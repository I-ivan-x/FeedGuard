from __future__ import annotations

import argparse
import json
import platform
import time
from pathlib import Path
from typing import Any

import joblib
import mlflow
import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score

from feedguard.matching.artifact import ProductionBundle
from feedguard.matching.calibration import PlattCalibrator, select_review_threshold
from feedguard.matching.challenger import CascadeBundle, OnnxChallenger
from feedguard.matching.evaluation import (
    bootstrap_ci,
    challenge_metrics,
    classification_metrics,
    paired_bootstrap_difference,
    queue_metrics,
    review_budget_metrics,
)

SEED = 20260731
PROFILE = "match_prevalence_10pct_v1"
PROFILES = {
    "match_prevalence_1pct_v1": 0.01,
    "match_prevalence_5pct_v1": 0.05,
    "match_prevalence_10pct_v1": 0.10,
}


def _groups(frame: pd.DataFrame) -> np.ndarray:
    if "cluster_id_left" in frame:
        return frame["cluster_id_left"].astype(str).to_numpy()
    return frame["query_id"].astype(str).to_numpy()


def _split_metrics(
    frame: pd.DataFrame,
    scores: np.ndarray,
    threshold: float,
) -> dict[str, Any]:
    labels = frame["label"].to_numpy(dtype=int)
    output: dict[str, Any] = classification_metrics(labels, scores, threshold)
    output.update(
        challenge_metrics(
            labels,
            scores,
            frame.get("is_hard_negative", pd.Series(False, index=frame.index)).to_numpy(dtype=bool),
            threshold,
        )
    )
    output["pr_auc_ci"] = bootstrap_ci(
        labels,
        scores,
        _groups(frame),
        average_precision_score,
    )
    return output


def _fit_cascade(
    frame: pd.DataFrame,
    champion_scores: np.ndarray,
    challenger_scores: np.ndarray,
    *,
    version: str,
    challenger_version: str,
) -> tuple[CascadeBundle, dict[str, Any]]:
    calibration_mask = frame["evaluation_slice"].eq("calibration").to_numpy()
    threshold_mask = frame["evaluation_slice"].eq("threshold").to_numpy()
    labels = frame["label"].to_numpy(dtype=int)
    blend = 0.5 * champion_scores + 0.5 * challenger_scores
    calibrator = PlattCalibrator.fit(blend[calibration_mask], labels[calibration_mask])
    thresholds: dict[str, float] = {}
    profiles: dict[str, Any] = {}
    for profile, prevalence in PROFILES.items():
        scores = calibrator.predict(blend[threshold_mask], prevalence)
        threshold, gate = select_review_threshold(scores, labels[threshold_mask])
        thresholds[profile] = threshold
        metrics = classification_metrics(labels[threshold_mask], scores, threshold)
        metrics.update(
            queue_metrics(
                labels[threshold_mask],
                scores,
                threshold,
                frame.loc[threshold_mask, "query_id"].nunique(),
            )
        )
        metrics.update(review_budget_metrics(labels[threshold_mask], scores))
        metrics["selection_gate"] = gate
        metrics["pr_auc_ci"] = bootstrap_ci(
            labels[threshold_mask],
            scores,
            frame.loc[threshold_mask, "query_id"].astype(str).to_numpy(),
            average_precision_score,
        )
        profiles[profile] = metrics
    bundle = CascadeBundle(
        version=version,
        champion_version="e1-tfidf-lr-v1",
        challenger_version=challenger_version,
        blend_champion_weight=0.5,
        calibrator=calibrator,
        thresholds=thresholds,
        target_prevalences=PROFILES,
    )
    return bundle, profiles


def _mlflow_run(name: str, payload: dict[str, Any], metrics_path: Path) -> str:
    with mlflow.start_run(run_name=name) as run:
        mlflow.log_params(
            {
                "version": name,
                "seed": SEED,
                "blocking_version": "b0-tfidf-char3-5-v1",
                "champion_version": "e1-tfidf-lr-v1",
                "candidate_top_k": 2,
                "blend_champion_weight": 0.5,
            }
        )
        numeric: dict[str, float] = {}
        for key in (
            "candidate_pr_auc",
            "unseen_pr_auc",
            "profile10_queue_precision",
            "profile10_matched_query_recall",
            "challenger_seconds",
            "model_size_mb",
            "quant_rank_agreement",
        ):
            value = payload.get(key)
            if isinstance(value, (int, float)) and np.isfinite(value):
                numeric[key] = float(value)
        mlflow.log_metrics(numeric)
        mlflow.log_artifact(str(metrics_path), artifact_path="evaluation")
        return run.info.run_id


def run(
    challenger_dir: Path,
    output: Path,
    *,
    full_splits: bool = False,
) -> dict[str, Any]:
    np.random.seed(SEED)
    output.mkdir(parents=True, exist_ok=True)
    production = ProductionBundle.load(Path("artifacts/production"))
    candidates = pd.read_parquet("data/processed/blocking_candidates.parquet")
    champion_candidate_scores = production.matcher.calibrated_scores(candidates, PROFILE)
    ranked = candidates.assign(champion_score=champion_candidate_scores).sort_values(
        ["query_id", "champion_score"],
        ascending=[True, False],
    )
    top2 = ranked.groupby("query_id", sort=False).head(2).reset_index(drop=True)
    top2_champion = top2["champion_score"].to_numpy(dtype=float)

    fp32 = OnnxChallenger(
        version="e3-cross-encoder-onnx-fp32-v2",
        model_path=challenger_dir / "model.fp32.onnx",
        tokenizer_path=challenger_dir / "tokenizer",
    )
    int8 = OnnxChallenger(
        version="e3-cross-encoder-onnx-int8-v2",
        model_path=challenger_dir / "model.int8.onnx",
        tokenizer_path=challenger_dir / "tokenizer",
    )
    fp32_cache = output / "top2_fp32_scores.npy"
    int8_cache = output / "top2_int8_scores.npy"
    if fp32_cache.exists():
        top2_fp32 = np.load(fp32_cache)
        fp32_candidate_seconds = float("nan")
    else:
        started = time.perf_counter()
        top2_fp32 = fp32.predict(top2)
        fp32_candidate_seconds = time.perf_counter() - started
        np.save(fp32_cache, top2_fp32)
    if int8_cache.exists():
        top2_int8 = np.load(int8_cache)
        int8_candidate_seconds = float("nan")
    else:
        started = time.perf_counter()
        top2_int8 = int8.predict(top2)
        int8_candidate_seconds = time.perf_counter() - started
        np.save(int8_cache, top2_int8)

    fp32_bundle, fp32_profiles = _fit_cascade(
        top2,
        top2_champion,
        top2_fp32,
        version="e1-fp32-onnx-cascade-v2",
        challenger_version=fp32.version,
    )
    int8_bundle, int8_profiles = _fit_cascade(
        top2,
        top2_champion,
        top2_int8,
        version="e1-int8-onnx-cascade-v2",
        challenger_version=int8.version,
    )
    joblib.dump(fp32_bundle, output / "cascade_fp32.joblib")
    joblib.dump(int8_bundle, output / "cascade_int8.joblib")

    component_metrics = json.loads(
        Path("data/artifacts/experiments/e3-cross-encoder-v1/metrics.json").read_text(
            encoding="utf-8"
        )
    )
    split_results: dict[str, Any] = {}
    total_split_seconds = 0.0
    paired: dict[str, Any] = {
        "status": "not_executed",
        "reason": "online latency stop triggered before full cascade split scoring",
    }
    if full_splits:
        frames = {
            "validation": pd.read_parquet("data/processed/pair_validation.parquet"),
            "test_seen_diagnostic": pd.read_parquet(
                "data/processed/pair_test_seen_leakage_safe.parquet"
            ),
            "test_unseen_primary": pd.read_parquet("data/processed/pair_test_unseen.parquet"),
        }
        champion_unseen: np.ndarray | None = None
        cascade_unseen: np.ndarray | None = None
        for name, frame in frames.items():
            champion = production.matcher.calibrated_scores(frame, PROFILE)
            started = time.perf_counter()
            challenger = fp32.predict(frame)
            elapsed = time.perf_counter() - started
            total_split_seconds += elapsed
            cascade_scores = fp32_bundle.calibrated_scores(champion, challenger, PROFILE)
            split_results[name] = {
                **_split_metrics(
                    frame,
                    cascade_scores,
                    fp32_bundle.thresholds[PROFILE],
                ),
                "rows": len(frame),
                "challenger_seconds": elapsed,
            }
            if name == "test_unseen_primary":
                champion_unseen = champion
                cascade_unseen = cascade_scores
        assert champion_unseen is not None and cascade_unseen is not None
        paired = paired_bootstrap_difference(
            frames["test_unseen_primary"]["label"].to_numpy(dtype=int),
            champion_unseen,
            cascade_unseen,
            _groups(frames["test_unseen_primary"]),
        )
    else:
        split_results = {
            "status": "component_evidence_only_after_latency_stop",
            "source": "e3-cross-encoder-v1/metrics.json",
            "splits": component_metrics["splits"],
        }
    export_metrics = json.loads(
        (challenger_dir / "export_metrics.json").read_text(encoding="utf-8")
    )
    fp32_profile = fp32_profiles[PROFILE]
    int8_profile = int8_profiles[PROFILE]
    estimated_batch100_seconds = (
        fp32_candidate_seconds / max(top2["query_id"].nunique(), 1) * 100
        if np.isfinite(fp32_candidate_seconds)
        else None
    )
    fp32_gate = {
        "fp32_parity": export_metrics["fp32_parity_passed"],
        "queue_precision": fp32_profile["queue_precision"] >= 0.90,
        "matched_query_recall": fp32_profile["recall"] >= 0.15384615384615385,
        "challenger_component_unseen_pr_auc": (
            component_metrics["splits"]["test_unseen_primary"]["pr_auc"] >= 0.370168575401812 - 0.01
        ),
        "latency": (estimated_batch100_seconds is not None and estimated_batch100_seconds <= 5.0),
    }
    fp32_gate["quality_passed"] = all(fp32_gate.values())
    int8_gate = {
        "rank_agreement": export_metrics["int8_rank_gate_passed"],
        "queue_precision": int8_profile["queue_precision"] >= 0.90,
        "matched_query_recall": int8_profile["recall"] >= 0.15384615384615385,
    }
    int8_gate["quality_passed"] = all(int8_gate.values())

    result: dict[str, Any] = {
        "version": "feedguard-cascade-evaluation-v2",
        "seed": SEED,
        "candidate_policy": {
            "source_pairs": len(candidates),
            "queries": int(candidates["query_id"].nunique()),
            "top_k_per_query": 2,
            "reranked_pairs": len(top2),
        },
        "fp32": {
            "bundle_version": fp32_bundle.version,
            "model_checksum": fp32.checksum(),
            "model_size_bytes": fp32.model_path.stat().st_size,
            "candidate_challenger_seconds": fp32_candidate_seconds,
            "all_split_challenger_seconds": total_split_seconds,
            "estimated_batch100_challenger_seconds": estimated_batch100_seconds,
            "profiles": fp32_profiles,
            "split_evidence": split_results,
            "paired_unseen_pr_auc_vs_champion": paired,
            "gates": fp32_gate,
        },
        "int8": {
            "bundle_version": int8_bundle.version,
            "model_checksum": int8.checksum(),
            "model_size_bytes": int8.model_path.stat().st_size,
            "candidate_challenger_seconds": int8_candidate_seconds,
            "profiles": int8_profiles,
            "rank_agreement": export_metrics["int8"]["top20_set_agreement"],
            "gates": int8_gate,
        },
        "decision": (
            "cascade_fp32_candidate"
            if fp32_gate["quality_passed"]
            else "champion_e1_with_shadow_fp32_challenger"
        ),
        "int8_decision": "rejected" if not int8_gate["quality_passed"] else "candidate",
        "environment": {
            "python": platform.python_version(),
            "onnxruntime": export_metrics["environment"]["onnxruntime"],
            "providers": export_metrics["environment"]["providers"],
        },
    }
    result_path = output / "cascade_evaluation.json"
    result_path.write_text(json.dumps(result, indent=2, default=float), encoding="utf-8")

    mlflow.set_tracking_uri(f"sqlite:///{Path('mlflow.db').resolve().as_posix()}")
    mlflow.set_experiment("feedguard-v2")
    runs: dict[str, str] = {}
    baseline_path = Path("reports/v1-regression-baseline.json")
    runs["V2-E0-v1-champion-replay"] = _mlflow_run(
        "V2-E0-v1-champion-replay",
        {
            "unseen_pr_auc": 0.370168575401812,
            "profile10_queue_precision": 1.0,
            "profile10_matched_query_recall": 0.15384615384615385,
        },
        baseline_path,
    )
    runs["V2-E1-fp32-cascade"] = _mlflow_run(
        "V2-E1-fp32-cascade",
        {
            "candidate_pr_auc": fp32_profile["pr_auc"],
            "unseen_pr_auc": component_metrics["splits"]["test_unseen_primary"]["pr_auc"],
            "profile10_queue_precision": fp32_profile["queue_precision"],
            "profile10_matched_query_recall": fp32_profile["recall"],
            "challenger_seconds": fp32_candidate_seconds + total_split_seconds,
            "model_size_mb": fp32.model_path.stat().st_size / 1024 / 1024,
        },
        result_path,
    )
    runs["V2-E2-int8-cascade"] = _mlflow_run(
        "V2-E2-int8-cascade",
        {
            "candidate_pr_auc": int8_profile["pr_auc"],
            "profile10_queue_precision": int8_profile["queue_precision"],
            "profile10_matched_query_recall": int8_profile["recall"],
            "challenger_seconds": int8_candidate_seconds,
            "model_size_mb": int8.model_path.stat().st_size / 1024 / 1024,
            "quant_rank_agreement": export_metrics["int8"]["top20_set_agreement"],
        },
        result_path,
    )
    runs["V2-A1-no-challenger"] = _mlflow_run(
        "V2-A1-no-challenger",
        {
            "candidate_pr_auc": 0.4238454929335222,
            "unseen_pr_auc": 0.370168575401812,
            "profile10_queue_precision": 1.0,
            "profile10_matched_query_recall": 0.15384615384615385,
        },
        baseline_path,
    )
    result["mlflow_runs"] = runs
    result_path.write_text(json.dumps(result, indent=2, default=float), encoding="utf-8")
    print(json.dumps(result, indent=2, default=float))
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--challenger-dir",
        type=Path,
        default=Path("data/artifacts/v2/challenger"),
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data/artifacts/v2"),
    )
    parser.add_argument(
        "--full-splits",
        action="store_true",
        help="Run expensive full cascade split scoring even if the online latency stop applies.",
    )
    args = parser.parse_args()
    run(args.challenger_dir, args.output, full_splits=args.full_splits)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
