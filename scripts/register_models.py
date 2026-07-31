from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import mlflow
from mlflow import MlflowClient
from mlflow.exceptions import MlflowException

MODEL_NAME = "FeedGuardEntityMatcher"


def _latest_run_id(run_name: str) -> str:
    runs = mlflow.search_runs(
        search_all_experiments=True,
        filter_string=f"tags.mlflow.runName = '{run_name}'",
        order_by=["start_time DESC"],
        max_results=1,
    )
    if runs.empty:
        raise RuntimeError(f"mlflow_run_missing:{run_name}")
    return str(runs.iloc[0]["run_id"])


def _ensure_registered_model(client: MlflowClient) -> None:
    try:
        client.get_registered_model(MODEL_NAME)
    except MlflowException as exc:
        if exc.error_code != "RESOURCE_DOES_NOT_EXIST" and "not found" not in str(exc).lower():
            raise
        client.create_registered_model(
            MODEL_NAME,
            description=(
                "FeedGuard entity-matching model governance record. "
                "Aliases are offline release decisions, not dynamic serving pointers."
            ),
        )


def _ensure_version(
    client: MlflowClient,
    *,
    role_id: str,
    source: Path,
    run_id: str,
    tags: dict[str, str],
) -> str:
    for version in client.search_model_versions(f"name = '{MODEL_NAME}'"):
        if version.tags.get("feedguard.role_id") == role_id:
            return str(version.version)
    created = client.create_model_version(
        name=MODEL_NAME,
        source=source.resolve().as_uri(),
        run_id=run_id,
        description=tags["feedguard.decision"],
        tags={"feedguard.role_id": role_id, **tags},
    )
    return str(created.version)


def register(tracking_uri: str, output: Path) -> dict[str, Any]:
    mlflow.set_tracking_uri(tracking_uri)
    client = MlflowClient()
    _ensure_registered_model(client)
    champion = _ensure_version(
        client,
        role_id="champion-e1-v1",
        source=Path("data/artifacts/experiments/e1-tfidf-lr-v1"),
        run_id=_latest_run_id("V2-E0-v1-champion-replay"),
        tags={
            "feedguard.decision": "Frozen v1 champion retained by v2 quality and latency gates.",
            "feedguard.deployment": "online_cpu",
            "feedguard.model_version": "e1-tfidf-lr-v1",
        },
    )
    candidate = _ensure_version(
        client,
        role_id="candidate-e3-fp32-v2",
        source=Path("data/artifacts/v2/challenger/model.fp32.onnx"),
        run_id=_latest_run_id("V2-E1-fp32-cascade"),
        tags={
            "feedguard.decision": (
                "FP32 challenger passed export parity but failed frozen online promotion gates."
            ),
            "feedguard.deployment": "offline_shadow",
            "feedguard.model_version": "e3-cross-encoder-onnx-fp32-v2",
        },
    )
    client.set_registered_model_alias(MODEL_NAME, "champion", champion)
    client.set_registered_model_alias(MODEL_NAME, "candidate", candidate)
    aliases = {
        alias: {
            "version": str(client.get_model_version_by_alias(MODEL_NAME, alias).version),
            "deployment": client.get_model_version_by_alias(MODEL_NAME, alias).tags.get(
                "feedguard.deployment"
            ),
            "model_version": client.get_model_version_by_alias(MODEL_NAME, alias).tags.get(
                "feedguard.model_version"
            ),
        }
        for alias in ("champion", "candidate")
    }
    report: dict[str, Any] = {
        "tracking_uri": tracking_uri,
        "registered_model": MODEL_NAME,
        "aliases": aliases,
        "dynamic_serving_from_registry": False,
        "int8_registered": False,
        "decision": "champion retained; FP32 candidate remains offline shadow; INT8 rejected",
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tracking-uri", default="sqlite:///mlflow.db")
    parser.add_argument("--output", type=Path, default=Path("reports/v2-mlflow-registry.json"))
    args = parser.parse_args()
    print(json.dumps(register(args.tracking_uri, args.output), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
