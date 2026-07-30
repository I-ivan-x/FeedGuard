from __future__ import annotations

import json
from pathlib import Path

import mlflow
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression

from feedguard.matching.bundle import MatcherBundle
from feedguard.matching.calibration import PlattCalibrator, select_review_threshold
from feedguard.matching.evaluation import classification_metrics, queue_metrics
from feedguard.matching.features import BASE_FEATURE_NAMES

SEED = 20260731
VERSION = "e4-e1-without-brand-v1"
BRAND_FEATURES = {"brand_exact", "brand_unknown", "brand_conflict"}


def main() -> int:
    processed = Path("data/processed")
    output = Path("data/artifacts/experiments") / VERSION
    output.mkdir(parents=True, exist_ok=True)
    base_bundle = MatcherBundle.load(
        Path("data/artifacts/experiments/e1-tfidf-lr-v1/matcher.joblib")
    )
    keep = [index for index, name in enumerate(BASE_FEATURE_NAMES) if name not in BRAND_FEATURES]
    frames = {
        "train": pd.read_parquet(processed / "pair_train.parquet"),
        "candidates": pd.read_parquet(processed / "blocking_candidates.parquet"),
        "test_unseen": pd.read_parquet(processed / "pair_test_unseen.parquet"),
    }
    features = {
        name: base_bundle.feature_extractor.transform(frame)[:, keep]
        for name, frame in frames.items()
    }
    model = LogisticRegression(
        C=1.0,
        class_weight="balanced",
        max_iter=2000,
        random_state=SEED,
        solver="liblinear",
    ).fit(features["train"], frames["train"]["label"].to_numpy(dtype=int))
    raw = {
        name: np.asarray(model.predict_proba(matrix)[:, 1], dtype=float)
        for name, matrix in features.items()
    }
    candidates = frames["candidates"]
    calibration_mask = candidates["evaluation_slice"].eq("calibration").to_numpy()
    threshold_mask = candidates["evaluation_slice"].eq("threshold").to_numpy()
    labels = candidates["label"].to_numpy(dtype=int)
    calibrator = PlattCalibrator.fit(raw["candidates"][calibration_mask], labels[calibration_mask])
    candidate_scores = calibrator.predict(raw["candidates"][threshold_mask], 0.10)
    threshold, gate = select_review_threshold(candidate_scores, labels[threshold_mask])
    candidate_metrics = classification_metrics(labels[threshold_mask], candidate_scores, threshold)
    candidate_metrics.update(
        queue_metrics(
            labels[threshold_mask],
            candidate_scores,
            threshold,
            candidates.loc[threshold_mask, "query_id"].nunique(),
        )
    )
    unseen_labels = frames["test_unseen"]["label"].to_numpy(dtype=int)
    unseen_scores = calibrator.predict(raw["test_unseen"], 0.10)
    result = {
        "version": VERSION,
        "base_model": "e1-tfidf-lr-v1",
        "removed_features": sorted(BRAND_FEATURES),
        "kept_features": [BASE_FEATURE_NAMES[index] for index in keep],
        "threshold": threshold,
        "selection_gate": gate,
        "candidate_metrics": candidate_metrics,
        "unseen_metrics": classification_metrics(unseen_labels, unseen_scores, threshold),
    }
    metrics_path = output / "metrics.json"
    metrics_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    mlflow.set_tracking_uri(f"sqlite:///{Path('mlflow.db').resolve().as_posix()}")
    mlflow.set_experiment("feedguard-v1")
    with mlflow.start_run(run_name=VERSION):
        mlflow.log_params(
            {
                "base_model": "e1-tfidf-lr-v1",
                "removed_features": ",".join(sorted(BRAND_FEATURES)),
                "seed": SEED,
            }
        )
        mlflow.log_metrics(
            {
                "candidate_pr_auc": candidate_metrics["pr_auc"],
                "candidate_queue_precision": candidate_metrics["queue_precision"],
                "unseen_pr_auc": result["unseen_metrics"]["pr_auc"],
            }
        )
        mlflow.log_artifact(str(metrics_path), artifact_path="evaluation")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
