from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import matplotlib
import numpy as np
import pandas as pd
from sklearn.calibration import calibration_curve
from sklearn.metrics import average_precision_score

from feedguard.matching.bundle import MatcherBundle

matplotlib.use("Agg")
from matplotlib import pyplot as plt

PROFILE = "match_prevalence_10pct_v1"


def _error_rows(
    frame: pd.DataFrame,
    labels: np.ndarray,
    scores: np.ndarray,
    threshold: float,
) -> dict[str, list[dict[str, Any]]]:
    annotated = frame.copy()
    annotated["score"] = scores
    annotated["prediction"] = scores >= threshold
    false_positives = annotated[(labels == 0) & annotated["prediction"]].nlargest(10, "score")
    false_negatives = annotated[(labels == 1) & ~annotated["prediction"]].nlargest(10, "score")
    columns = [
        item
        for item in (
            "offer_id_left",
            "offer_id_right",
            "cluster_id_left",
            "is_hard_negative",
            "unseen",
            "score",
        )
        if item in annotated.columns
    ]
    return {
        "false_positives": false_positives[columns].to_dict(orient="records"),
        "highest_scoring_false_negatives": false_negatives[columns].to_dict(orient="records"),
    }


def evaluate(bundle_path: Path, data_dir: Path, output_dir: Path) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    bundle = MatcherBundle.load(bundle_path)
    unseen = pd.read_parquet(data_dir / "pair_test_unseen.parquet")
    candidates = pd.read_parquet(data_dir / "blocking_candidates.parquet")
    threshold_slice = candidates[candidates["evaluation_slice"].eq("threshold")].reset_index(
        drop=True
    )

    unseen_labels = unseen["label"].to_numpy(dtype=int)
    unseen_scores = bundle.calibrated_scores(unseen, PROFILE)
    candidate_labels = threshold_slice["label"].to_numpy(dtype=int)
    candidate_scores = bundle.calibrated_scores(threshold_slice, PROFILE)
    threshold = bundle.thresholds[PROFILE]

    observed, predicted = calibration_curve(
        unseen_labels,
        unseen_scores,
        n_bins=10,
        strategy="quantile",
    )
    fig, axis = plt.subplots(figsize=(6.4, 4.8))
    axis.plot([0, 1], [0, 1], linestyle="--", color="#64748b", label="perfect calibration")
    axis.plot(predicted, observed, marker="o", color="#2563eb", label="E1 unseen")
    axis.set(xlabel="Mean predicted probability", ylabel="Observed positive rate")
    axis.set_title("E1 reliability — 100% unseen split")
    axis.grid(alpha=0.25)
    axis.legend()
    fig.tight_layout()
    fig.savefig(output_dir / "reliability-e1.png", dpi=160)
    plt.close(fig)

    order = np.argsort(candidate_scores)[::-1]
    ranked_labels = candidate_labels[order]
    ranks = np.arange(1, len(order) + 1)
    cumulative_matches = np.cumsum(ranked_labels)
    precision = cumulative_matches / ranks
    recall = cumulative_matches / max(int(ranked_labels.sum()), 1)
    coverage = ranks / len(order)
    fig, axis = plt.subplots(figsize=(6.4, 4.8))
    axis.plot(coverage, precision, color="#16a34a", label="queue precision")
    axis.plot(coverage, recall, color="#ea580c", label="matched-pair recall")
    selected = int(np.sum(candidate_scores >= threshold))
    axis.axvline(selected / len(order), color="#7c3aed", linestyle="--", label="review threshold")
    axis.set(xlabel="Candidate-pair coverage", ylabel="Metric value", ylim=(0, 1.02))
    axis.set_title("E1 review queue trade-off — threshold slice")
    axis.grid(alpha=0.25)
    axis.legend()
    fig.tight_layout()
    fig.savefig(output_dir / "precision-coverage-e1.png", dpi=160)
    plt.close(fig)

    errors = {
        "profile": PROFILE,
        "threshold": threshold,
        "unseen": _error_rows(unseen, unseen_labels, unseen_scores, threshold),
        "candidate_threshold_slice": _error_rows(
            threshold_slice,
            candidate_labels,
            candidate_scores,
            threshold,
        ),
    }
    (output_dir / "e1-error-analysis.json").write_text(
        json.dumps(errors, indent=2, default=str),
        encoding="utf-8",
    )

    summary = {
        "matcher_version": bundle.version,
        "profile": PROFILE,
        "threshold": threshold,
        "unseen_rows": len(unseen),
        "unseen_pr_auc": average_precision_score(unseen_labels, unseen_scores),
        "threshold_candidate_rows": len(threshold_slice),
        "threshold_selected_pairs": selected,
        "charts": ["reliability-e1.png", "precision-coverage-e1.png"],
        "error_analysis": "e1-error-analysis.json",
    }
    (output_dir / "evaluation-summary.json").write_text(
        json.dumps(summary, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(summary, indent=2))
    return summary


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--bundle",
        type=Path,
        default=Path("artifacts/production/matcher/matcher.joblib"),
    )
    parser.add_argument("--data-dir", type=Path, default=Path("data/processed"))
    parser.add_argument("--output-dir", type=Path, default=Path("reports"))
    args = parser.parse_args()
    evaluate(args.bundle, args.data_dir, args.output_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
