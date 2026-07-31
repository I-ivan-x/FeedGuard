from __future__ import annotations

import argparse
import json
import os
import statistics
import time
from pathlib import Path

import pandas as pd
import psutil

from feedguard.matching.challenger import OnnxChallenger


def _benchmark(model_path: Path, tokenizer_path: Path, frame: pd.DataFrame) -> dict[str, object]:
    process = psutil.Process(os.getpid())
    before_rss = process.memory_info().rss
    started = time.perf_counter()
    challenger = OnnxChallenger(
        version=model_path.stem,
        model_path=model_path,
        tokenizer_path=tokenizer_path,
    )
    cold_start = time.perf_counter() - started
    loaded_rss = process.memory_info().rss
    measurements: list[float] = []
    for _ in range(3):
        started = time.perf_counter()
        challenger.predict(frame, batch_size=256)
        measurements.append(time.perf_counter() - started)
    return {
        "model": model_path.name,
        "model_size_bytes": model_path.stat().st_size,
        "cold_start_seconds": cold_start,
        "rss_before_bytes": before_rss,
        "rss_loaded_bytes": loaded_rss,
        "rss_increment_bytes": loaded_rss - before_rss,
        "batch_pairs": len(frame),
        "runs": measurements,
        "p50_seconds": statistics.median(measurements),
        "p95_seconds": sorted(measurements)[-1],
    }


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
        default=Path("reports/v2-challenger-performance.json"),
    )
    args = parser.parse_args()
    frame = pd.read_parquet("data/processed/blocking_candidates.parquet").head(200)
    payload = {
        "policy": "top-2 for a 100-query scan",
        "target_p95_seconds": 5.0,
        "fp32": _benchmark(
            args.challenger_dir / "model.fp32.onnx",
            args.challenger_dir / "tokenizer",
            frame,
        ),
        "int8": _benchmark(
            args.challenger_dir / "model.int8.onnx",
            args.challenger_dir / "tokenizer",
            frame,
        ),
    }
    payload["fp32"]["latency_gate_passed"] = (
        payload["fp32"]["p95_seconds"] <= payload["target_p95_seconds"]
    )
    payload["int8"]["latency_gate_passed"] = (
        payload["int8"]["p95_seconds"] <= payload["target_p95_seconds"]
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
