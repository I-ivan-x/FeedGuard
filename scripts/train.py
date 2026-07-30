from __future__ import annotations

import argparse
import hashlib
import json
import platform
import time
from pathlib import Path
from typing import Any

import joblib
import mlflow
import numpy as np
import pandas as pd
import torch
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score

from feedguard.matching.bundle import MatcherBundle
from feedguard.matching.calibration import PlattCalibrator, select_review_threshold
from feedguard.matching.evaluation import (
    bootstrap_ci,
    challenge_metrics,
    classification_metrics,
    paired_bootstrap_difference,
    queue_metrics,
    review_budget_metrics,
)
from feedguard.matching.features import (
    BASE_FEATURE_NAMES,
    PairFeatureExtractor,
    e0_scores,
    encode_pair_cosines,
)

SEED = 20260731
PROFILES = {
    "match_prevalence_1pct_v1": 0.01,
    "match_prevalence_5pct_v1": 0.05,
    "match_prevalence_10pct_v1": 0.10,
}
EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _labels(frame: pd.DataFrame) -> np.ndarray:
    return frame["label"].to_numpy(dtype=int)


def _groups(frame: pd.DataFrame) -> np.ndarray:
    if "cluster_id_left" in frame:
        return frame["cluster_id_left"].astype(str).to_numpy()
    return frame["query_id"].astype(str).to_numpy()


def _fit_lr(features: np.ndarray, labels: np.ndarray) -> LogisticRegression:
    model = LogisticRegression(
        C=1.0,
        class_weight="balanced",
        max_iter=2000,
        random_state=SEED,
        solver="liblinear",
    )
    model.fit(features, labels)
    return model


def _evaluate_split(
    frame: pd.DataFrame,
    raw_scores: np.ndarray,
    calibrator: PlattCalibrator,
    threshold: float,
) -> dict[str, Any]:
    labels = _labels(frame)
    scores = calibrator.predict(raw_scores, 0.10)
    metrics: dict[str, Any] = classification_metrics(labels, scores, threshold)
    metrics.update(
        challenge_metrics(
            labels,
            scores,
            frame.get("is_hard_negative", pd.Series(False, index=frame.index)).to_numpy(dtype=bool),
            threshold,
        )
    )
    metrics["pr_auc_ci"] = bootstrap_ci(labels, scores, _groups(frame), average_precision_score)
    return metrics


def _flatten(prefix: str, payload: dict[str, Any]) -> dict[str, float]:
    output: dict[str, float] = {}
    for key, value in payload.items():
        if isinstance(value, (int, float)) and np.isfinite(value):
            output[f"{prefix}.{key}"] = float(value)
    return output


def run(output: Path, *, with_e2: bool) -> dict[str, Any]:
    np.random.seed(SEED)
    torch.manual_seed(SEED)
    processed = Path("data/processed")
    train = pd.read_parquet(processed / "pair_train.parquet")
    validation = pd.read_parquet(processed / "pair_validation.parquet")
    test_seen = pd.read_parquet(processed / "pair_test_seen_leakage_safe.parquet")
    test_unseen = pd.read_parquet(processed / "pair_test_unseen.parquet")
    candidates = pd.read_parquet(processed / "blocking_candidates.parquet")

    extractor = PairFeatureExtractor().fit(train)
    frames = {
        "train": train,
        "validation": validation,
        "test_seen": test_seen,
        "test_unseen": test_unseen,
        "candidates": candidates,
    }
    base_features = {name: extractor.transform(frame) for name, frame in frames.items()}

    models: dict[str, dict[str, Any]] = {}
    models["e0-rules-v1"] = {
        "raw": {name: e0_scores(frame, base_features[name]) for name, frame in frames.items()},
        "classifier": None,
        "embedding_model": None,
    }
    e1 = _fit_lr(base_features["train"], _labels(train))
    models["e1-tfidf-lr-v1"] = {
        "raw": {name: e1.predict_proba(features)[:, 1] for name, features in base_features.items()},
        "classifier": e1,
        "embedding_model": None,
    }

    if with_e2:
        embedding_cosines: dict[str, np.ndarray] = {}
        for name, frame in frames.items():
            started = time.perf_counter()
            embedding_cosines[name] = encode_pair_cosines(frame, EMBEDDING_MODEL)
            print(f"E2 embeddings {name}: {time.perf_counter() - started:.1f}s")
        e2_features = {
            name: np.column_stack([base_features[name], embedding_cosines[name]]) for name in frames
        }
        e2 = _fit_lr(e2_features["train"], _labels(train))
        models["e2-minilm-lr-v1"] = {
            "raw": {
                name: e2.predict_proba(features)[:, 1] for name, features in e2_features.items()
            },
            "classifier": e2,
            "embedding_model": EMBEDDING_MODEL,
        }

    calibration_mask = candidates["evaluation_slice"].eq("calibration").to_numpy()
    threshold_mask = candidates["evaluation_slice"].eq("threshold").to_numpy()
    candidate_labels = _labels(candidates)
    results: dict[str, Any] = {
        "seed": SEED,
        "environment": {
            "python": platform.python_version(),
            "torch": torch.__version__,
            "cuda_available": torch.cuda.is_available(),
            "gpu": torch.cuda.get_device_name(0) if torch.cuda.is_available() else None,
        },
        "data_hashes": {
            path.name: _sha256(path)
            for path in sorted(processed.glob("*.parquet"))
            if path.name
            in {
                "pair_train.parquet",
                "pair_validation.parquet",
                "pair_test_seen_leakage_safe.parquet",
                "pair_test_unseen.parquet",
                "blocking_candidates.parquet",
            }
        },
        "experiments": {},
    }
    output.mkdir(parents=True, exist_ok=True)
    mlflow.set_tracking_uri(f"sqlite:///{Path('mlflow.db').resolve().as_posix()}")
    mlflow.set_experiment("feedguard-v1")

    for version, model_info in models.items():
        started = time.perf_counter()
        raw = model_info["raw"]
        calibrator = PlattCalibrator.fit(
            raw["candidates"][calibration_mask], candidate_labels[calibration_mask]
        )
        profile_results: dict[str, Any] = {}
        thresholds: dict[str, float] = {}
        for profile, prevalence in PROFILES.items():
            scores = calibrator.predict(raw["candidates"][threshold_mask], prevalence)
            labels = candidate_labels[threshold_mask]
            threshold, selection = select_review_threshold(scores, labels)
            thresholds[profile] = threshold
            query_count = candidates.loc[threshold_mask, "query_id"].nunique()
            metrics = classification_metrics(labels, scores, threshold)
            metrics.update(queue_metrics(labels, scores, threshold, query_count))
            metrics.update(review_budget_metrics(labels, scores))
            metrics["selection_gate"] = selection
            metrics["pr_auc_ci"] = bootstrap_ci(
                labels,
                scores,
                candidates.loc[threshold_mask, "query_id"].astype(str).to_numpy(),
                average_precision_score,
            )
            profile_results[profile] = metrics

        default_threshold = thresholds["match_prevalence_10pct_v1"]
        split_results = {
            display_name: _evaluate_split(frame, raw[raw_name], calibrator, default_threshold)
            for display_name, raw_name, frame in (
                ("validation", "validation", validation),
                ("test_seen_diagnostic", "test_seen", test_seen),
                ("test_unseen_primary", "test_unseen", test_unseen),
            )
        }
        experiment = {
            "version": version,
            "feature_names": list(BASE_FEATURE_NAMES)
            + (["minilm_cosine"] if model_info["embedding_model"] else []),
            "embedding_model": model_info["embedding_model"],
            "thresholds": thresholds,
            "profiles": profile_results,
            "splits": split_results,
            "elapsed_seconds": time.perf_counter() - started,
        }
        results["experiments"][version] = experiment

        artifact_dir = output / version
        artifact_dir.mkdir(parents=True, exist_ok=True)
        if model_info["classifier"] is not None:
            bundle = MatcherBundle(
                version=version,
                feature_extractor=extractor,
                classifier=model_info["classifier"],
                calibrator=calibrator,
                thresholds=thresholds,
                target_prevalences=PROFILES,
                embedding_model=model_info["embedding_model"],
            )
            bundle_path = artifact_dir / "matcher.joblib"
            bundle.save(bundle_path)
            experiment["artifact_sha256"] = _sha256(bundle_path)
        joblib.dump(calibrator, artifact_dir / "calibrator.joblib")
        (artifact_dir / "metrics.json").write_text(
            json.dumps(experiment, indent=2, default=float), encoding="utf-8"
        )

        with mlflow.start_run(run_name=version):
            mlflow.log_params(
                {
                    "seed": SEED,
                    "model_version": version,
                    "blocking_version": "b0-tfidf-char3-5-v1",
                    "embedding_model": model_info["embedding_model"] or "none",
                    "train_rows": len(train),
                    "calibration_rows": int(calibration_mask.sum()),
                    "threshold_rows": int(threshold_mask.sum()),
                }
            )
            flat = _flatten("unseen", split_results["test_unseen_primary"])
            flat.update(_flatten("profile10", profile_results["match_prevalence_10pct_v1"]))
            mlflow.log_metrics(flat)
            mlflow.log_artifact(str(artifact_dir / "metrics.json"), artifact_path="evaluation")
            if (artifact_dir / "matcher.joblib").exists():
                mlflow.log_artifact(str(artifact_dir / "matcher.joblib"), artifact_path="model")

    if "e1-tfidf-lr-v1" in models and "e2-minilm-lr-v1" in models:
        labels = _labels(test_unseen)
        e1_cal = PlattCalibrator.fit(
            models["e1-tfidf-lr-v1"]["raw"]["candidates"][calibration_mask],
            candidate_labels[calibration_mask],
        )
        e2_cal = PlattCalibrator.fit(
            models["e2-minilm-lr-v1"]["raw"]["candidates"][calibration_mask],
            candidate_labels[calibration_mask],
        )
        e1_scores = e1_cal.predict(models["e1-tfidf-lr-v1"]["raw"]["test_unseen"], 0.10)
        e2_scores = e2_cal.predict(models["e2-minilm-lr-v1"]["raw"]["test_unseen"], 0.10)
        results["paired_bootstrap_e1_vs_e2_unseen_pr_auc"] = paired_bootstrap_difference(
            labels, e1_scores, e2_scores, _groups(test_unseen)
        )

    results_path = output / "experiment_results.json"
    results_path.write_text(json.dumps(results, indent=2, default=float), encoding="utf-8")
    print(json.dumps(results["experiments"], indent=2, default=float))
    return results


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path("data/artifacts/experiments"))
    parser.add_argument(
        "--models",
        default="e0,e1,e2",
        help="Comma-separated models. Omitting e2 avoids transformer download/encoding.",
    )
    args = parser.parse_args()
    requested = {item.strip() for item in args.models.split(",")}
    run(args.output, with_e2="e2" in requested)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
