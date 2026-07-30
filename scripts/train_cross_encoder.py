from __future__ import annotations

import argparse
import hashlib
import json
import platform
import time
from pathlib import Path
from typing import Any

import mlflow
import numpy as np
import pandas as pd
import torch
from datasets import Dataset
from sentence_transformers.cross_encoder import (
    CrossEncoder,
    CrossEncoderTrainer,
    CrossEncoderTrainingArguments,
)
from sentence_transformers.cross_encoder.evaluation import CEBinaryClassificationEvaluator
from sentence_transformers.cross_encoder.losses import BinaryCrossEntropyLoss
from sklearn.metrics import average_precision_score

from feedguard.matching.calibration import PlattCalibrator, select_review_threshold
from feedguard.matching.evaluation import (
    bootstrap_ci,
    challenge_metrics,
    classification_metrics,
    queue_metrics,
    review_budget_metrics,
)
from feedguard.matching.features import PAIR_FIELDS, serialize_product

MODEL_NAME = "cross-encoder/ms-marco-MiniLM-L6-v2"
MODEL_REVISION = "c5ee24cb16019beea0893ab7796b1df96625c6b8"
VERSION = "e3-cross-encoder-v1"
SEED = 20260731
PROFILES = {
    "match_prevalence_1pct_v1": 0.01,
    "match_prevalence_5pct_v1": 0.05,
    "match_prevalence_10pct_v1": 0.10,
}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _bundle_checksum(directory: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(item for item in directory.rglob("*") if item.is_file()):
        digest.update(path.relative_to(directory).as_posix().encode())
        digest.update(_sha256(path).encode())
    return digest.hexdigest()


def _texts(frame: pd.DataFrame) -> tuple[list[str], list[str]]:
    left: list[str] = []
    right: list[str] = []
    for row in frame.fillna("").to_dict(orient="records"):
        left.append(serialize_product({field: row.get(f"{field}_left") for field in PAIR_FIELDS}))
        right.append(serialize_product({field: row.get(f"{field}_right") for field in PAIR_FIELDS}))
    return left, right


def _dataset(frame: pd.DataFrame) -> Dataset:
    left, right = _texts(frame)
    return Dataset.from_dict(
        {
            "product_left": left,
            "product_right": right,
            "label": frame["label"].astype(float).tolist(),
        }
    )


def _predict(model: CrossEncoder, frame: pd.DataFrame, batch_size: int = 32) -> np.ndarray:
    left, right = _texts(frame)
    pairs = list(zip(left, right, strict=True))
    scores = model.predict(
        pairs,
        batch_size=batch_size,
        show_progress_bar=True,
        activation_fn=torch.nn.Sigmoid(),
    )
    return np.asarray(scores, dtype=float).reshape(-1)


def _evaluate(
    frame: pd.DataFrame,
    raw_scores: np.ndarray,
    calibrator: PlattCalibrator,
    threshold: float,
) -> dict[str, Any]:
    labels = frame["label"].to_numpy(dtype=int)
    scores = calibrator.predict(raw_scores, 0.10)
    output: dict[str, Any] = classification_metrics(labels, scores, threshold)
    output.update(
        challenge_metrics(
            labels,
            scores,
            frame.get("is_hard_negative", pd.Series(False, index=frame.index)).to_numpy(dtype=bool),
            threshold,
        )
    )
    groups = frame["cluster_id_left"].astype(str).to_numpy()
    output["pr_auc_ci"] = bootstrap_ci(labels, scores, groups, average_precision_score)
    return output


def run(
    output_root: Path,
    *,
    epochs: float,
    micro_batch: int,
    gradient_accumulation: int,
) -> dict[str, Any]:
    if not torch.cuda.is_available():
        raise RuntimeError("E3 requires the verified CUDA training environment")
    torch.manual_seed(SEED)
    np.random.seed(SEED)
    torch.cuda.empty_cache()
    torch.cuda.reset_peak_memory_stats()

    processed = Path("data/processed")
    train = pd.read_parquet(processed / "pair_train.parquet").head(20_000)
    validation = pd.read_parquet(processed / "pair_validation.parquet")
    test_seen = pd.read_parquet(processed / "pair_test_seen_leakage_safe.parquet")
    test_unseen = pd.read_parquet(processed / "pair_test_unseen.parquet")
    candidates = pd.read_parquet(processed / "blocking_candidates.parquet")

    run_dir = output_root / VERSION
    checkpoint_dir = run_dir / "checkpoints"
    model_dir = run_dir / "model"
    run_dir.mkdir(parents=True, exist_ok=True)
    positive_count = int(train["label"].sum())
    negative_count = len(train) - positive_count
    hard_negative_count = int((train["label"].eq(0) & train["is_hard_negative"]).sum())
    pos_weight = torch.tensor(negative_count / max(positive_count, 1), device="cuda")

    model = CrossEncoder(
        MODEL_NAME,
        num_labels=1,
        max_length=256,
        revision=MODEL_REVISION,
        device="cuda",
    )
    arguments = CrossEncoderTrainingArguments(
        output_dir=str(checkpoint_dir),
        overwrite_output_dir=True,
        num_train_epochs=epochs,
        per_device_train_batch_size=micro_batch,
        per_device_eval_batch_size=max(8, micro_batch * 4),
        gradient_accumulation_steps=gradient_accumulation,
        learning_rate=2e-5,
        warmup_ratio=0.1,
        fp16=True,
        eval_strategy="epoch",
        save_strategy="epoch",
        save_total_limit=1,
        # This bounded formal run has one epoch. The sole epoch checkpoint is therefore
        # also the best checkpoint; the evaluator records validation Average Precision.
        load_best_model_at_end=False,
        logging_strategy="steps",
        logging_steps=25,
        logging_first_step=True,
        report_to=[],
        seed=SEED,
        data_seed=SEED,
        dataloader_num_workers=0,
    )
    loss = BinaryCrossEntropyLoss(model, pos_weight=pos_weight)
    validation_left, validation_right = _texts(validation)
    evaluator = CEBinaryClassificationEvaluator(
        [list(pair) for pair in zip(validation_left, validation_right, strict=True)],
        validation["label"].astype(int).tolist(),
        name="wdc-validation",
        batch_size=max(8, micro_batch * 4),
        write_csv=True,
    )
    trainer = CrossEncoderTrainer(
        model=model,
        args=arguments,
        train_dataset=_dataset(train),
        eval_dataset=_dataset(validation),
        loss=loss,
        evaluator=evaluator,
    )

    started = time.perf_counter()
    try:
        train_result = trainer.train()
    except torch.cuda.OutOfMemoryError as exc:
        failure = {
            "status": "failed_cuda_oom",
            "version": VERSION,
            "model": MODEL_NAME,
            "revision": MODEL_REVISION,
            "micro_batch": micro_batch,
            "gradient_accumulation": gradient_accumulation,
            "peak_vram_bytes": torch.cuda.max_memory_allocated(),
            "error": str(exc),
        }
        (run_dir / "failure.json").write_text(json.dumps(failure, indent=2), encoding="utf-8")
        raise
    except Exception as exc:
        attempt_number = len(list(run_dir.glob("failure_attempt_*.json"))) + 1
        failure_path = run_dir / f"failure_attempt_{attempt_number}.json"
        failure_path.write_text(
            json.dumps(
                {
                    "status": "failed_trainer_integration",
                    "version": VERSION,
                    "model": MODEL_NAME,
                    "revision": MODEL_REVISION,
                    "micro_batch": micro_batch,
                    "gradient_accumulation": gradient_accumulation,
                    "peak_vram_bytes": torch.cuda.max_memory_allocated(),
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        raise
    elapsed = time.perf_counter() - started
    model.save_pretrained(str(model_dir))

    frames = {
        "validation": validation,
        "test_seen": test_seen,
        "test_unseen": test_unseen,
        "candidates": candidates,
    }
    raw = {name: _predict(model, frame) for name, frame in frames.items()}
    calibration_mask = candidates["evaluation_slice"].eq("calibration").to_numpy()
    threshold_mask = candidates["evaluation_slice"].eq("threshold").to_numpy()
    candidate_labels = candidates["label"].to_numpy(dtype=int)
    calibrator = PlattCalibrator.fit(
        raw["candidates"][calibration_mask], candidate_labels[calibration_mask]
    )

    thresholds: dict[str, float] = {}
    profile_results: dict[str, Any] = {}
    for profile, prevalence in PROFILES.items():
        scores = calibrator.predict(raw["candidates"][threshold_mask], prevalence)
        labels = candidate_labels[threshold_mask]
        threshold, gate = select_review_threshold(scores, labels)
        thresholds[profile] = threshold
        metrics: dict[str, Any] = classification_metrics(labels, scores, threshold)
        metrics.update(
            queue_metrics(
                labels,
                scores,
                threshold,
                candidates.loc[threshold_mask, "query_id"].nunique(),
            )
        )
        metrics.update(review_budget_metrics(labels, scores))
        metrics["selection_gate"] = gate
        metrics["pr_auc_ci"] = bootstrap_ci(
            labels,
            scores,
            candidates.loc[threshold_mask, "query_id"].astype(str).to_numpy(),
            average_precision_score,
        )
        profile_results[profile] = metrics

    default_threshold = thresholds["match_prevalence_10pct_v1"]
    result: dict[str, Any] = {
        "status": "completed",
        "version": VERSION,
        "model": MODEL_NAME,
        "revision": MODEL_REVISION,
        "seed": SEED,
        "epochs": epochs,
        "max_train_pairs": len(train),
        "max_length": 256,
        "micro_batch": micro_batch,
        "gradient_accumulation": gradient_accumulation,
        "effective_batch": micro_batch * gradient_accumulation,
        "fp16": True,
        "positive_pairs": positive_count,
        "negative_pairs": negative_count,
        "hard_negative_pairs": hard_negative_count,
        "hard_negative_fraction_of_negatives": hard_negative_count / max(negative_count, 1),
        "pos_weight": float(pos_weight.item()),
        "elapsed_seconds": elapsed,
        "peak_vram_bytes": torch.cuda.max_memory_allocated(),
        "train_metrics": train_result.metrics,
        "training_curve": trainer.state.log_history,
        "attempt_history": [
            json.loads(path.read_text(encoding="utf-8"))
            for path in sorted(run_dir.glob("failure_attempt_*.json"))
        ],
        "thresholds": thresholds,
        "profiles": profile_results,
        "splits": {
            "validation": _evaluate(validation, raw["validation"], calibrator, default_threshold),
            "test_seen_diagnostic": _evaluate(
                test_seen, raw["test_seen"], calibrator, default_threshold
            ),
            "test_unseen_primary": _evaluate(
                test_unseen, raw["test_unseen"], calibrator, default_threshold
            ),
        },
        "checkpoint_checksum": _bundle_checksum(model_dir),
        "environment": {
            "python": platform.python_version(),
            "torch": torch.__version__,
            "cuda_runtime": torch.version.cuda,
            "gpu": torch.cuda.get_device_name(0),
        },
    }
    metrics_path = run_dir / "metrics.json"
    metrics_path.write_text(json.dumps(result, indent=2, default=float), encoding="utf-8")

    mlflow.set_tracking_uri(f"sqlite:///{Path('mlflow.db').resolve().as_posix()}")
    mlflow.set_experiment("feedguard-v1")
    with mlflow.start_run(run_name=VERSION):
        mlflow.log_params(
            {
                "model": MODEL_NAME,
                "revision": MODEL_REVISION,
                "seed": SEED,
                "epochs": epochs,
                "micro_batch": micro_batch,
                "gradient_accumulation": gradient_accumulation,
                "max_length": 256,
                "train_pairs": len(train),
                "hard_negative_fraction": result["hard_negative_fraction_of_negatives"],
            }
        )
        mlflow.log_metrics(
            {
                "train_runtime_seconds": elapsed,
                "peak_vram_mb": result["peak_vram_bytes"] / 1024 / 1024,
                "unseen_pr_auc": result["splits"]["test_unseen_primary"]["pr_auc"],
                "profile10_pr_auc": profile_results["match_prevalence_10pct_v1"]["pr_auc"],
                "profile10_queue_precision": profile_results["match_prevalence_10pct_v1"][
                    "queue_precision"
                ],
            }
        )
        mlflow.log_artifact(str(metrics_path), artifact_path="evaluation")
        mlflow.log_artifacts(str(model_dir), artifact_path="model")
    print(json.dumps(result, indent=2, default=float))
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path("data/artifacts/experiments"))
    parser.add_argument("--epochs", type=float, default=1.0)
    parser.add_argument("--micro-batch", type=int, default=4, choices=(1, 2, 4))
    parser.add_argument("--gradient-accumulation", type=int, default=8)
    args = parser.parse_args()
    run(
        args.output,
        epochs=min(args.epochs, 2.0),
        micro_batch=args.micro_batch,
        gradient_accumulation=args.gradient_accumulation,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
