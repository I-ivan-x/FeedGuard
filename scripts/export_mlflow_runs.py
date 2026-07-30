from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import mlflow
import pandas as pd


def _clean(value: Any) -> Any:
    if pd.isna(value):
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if hasattr(value, "item"):
        return value.item()
    return value


def export(tracking_db: Path, output: Path) -> dict[str, Any]:
    mlflow.set_tracking_uri(f"sqlite:///{tracking_db.resolve().as_posix()}")
    experiment = mlflow.get_experiment_by_name("feedguard-v1")
    if experiment is None:
        raise RuntimeError("MLflow experiment 'feedguard-v1' does not exist")

    frame = mlflow.search_runs(
        [experiment.experiment_id],
        order_by=["start_time DESC"],
    )
    runs: list[dict[str, Any]] = []
    for _, row in frame.iterrows():
        runs.append(
            {
                "run_id": row["run_id"],
                "run_name": row.get("tags.mlflow.runName"),
                "status": row["status"],
                "start_time": _clean(row["start_time"]),
                "end_time": _clean(row["end_time"]),
                "params": {
                    key.removeprefix("params."): _clean(value)
                    for key, value in row.items()
                    if key.startswith("params.") and not pd.isna(value)
                },
                "metrics": {
                    key.removeprefix("metrics."): _clean(value)
                    for key, value in row.items()
                    if key.startswith("metrics.") and not pd.isna(value)
                },
            }
        )

    required = {
        "e0-rules-v1",
        "e1-tfidf-lr-v1",
        "e2-minilm-lr-v1",
        "e3-cross-encoder-v1",
        "e4-e1-without-brand-v1",
    }
    finished_names = {str(run["run_name"]) for run in runs if run["status"] == "FINISHED"}
    payload = {
        "tracking_backend": "sqlite",
        "experiment_id": experiment.experiment_id,
        "experiment_name": experiment.name,
        "run_count": len(runs),
        "required_finished_runs": sorted(required),
        "missing_required_finished_runs": sorted(required - finished_names),
        "all_required_finished": required <= finished_names,
        "runs": runs,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    print(json.dumps({key: value for key, value in payload.items() if key != "runs"}, indent=2))
    return payload


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tracking-db", type=Path, default=Path("mlflow.db"))
    parser.add_argument("--output", type=Path, default=Path("reports/mlflow-runs.json"))
    args = parser.parse_args()
    export(args.tracking_db, args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
