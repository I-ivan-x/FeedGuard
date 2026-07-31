from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import time
from pathlib import Path
from typing import Any

import numpy as np
import onnx
import onnxruntime as ort
import pandas as pd
import torch
from onnxruntime.quantization import QuantType, quantize_dynamic
from transformers import AutoModelForSequenceClassification, AutoTokenizer

from feedguard.matching.features import PAIR_FIELDS, serialize_product


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _texts(frame: pd.DataFrame) -> tuple[list[str], list[str]]:
    left: list[str] = []
    right: list[str] = []
    for row in frame.fillna("").to_dict(orient="records"):
        left.append(serialize_product({field: row.get(f"{field}_left") for field in PAIR_FIELDS}))
        right.append(serialize_product({field: row.get(f"{field}_right") for field in PAIR_FIELDS}))
    return left, right


class SigmoidSequenceClassifier(torch.nn.Module):
    def __init__(self, model: torch.nn.Module) -> None:
        super().__init__()
        self.model = model

    def forward(
        self,
        input_ids: torch.Tensor,
        attention_mask: torch.Tensor,
        token_type_ids: torch.Tensor,
    ) -> torch.Tensor:
        logits = self.model(
            input_ids=input_ids,
            attention_mask=attention_mask,
            token_type_ids=token_type_ids,
        ).logits
        return torch.sigmoid(logits)


def _ort_predict(path: Path, encoded: dict[str, torch.Tensor]) -> tuple[np.ndarray, float]:
    session = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
    inputs = {
        name: encoded[name].detach().cpu().numpy().astype(np.int64)
        for name in ("input_ids", "attention_mask", "token_type_ids")
    }
    started = time.perf_counter()
    output = np.asarray(session.run(["score"], inputs)[0], dtype=float).reshape(-1)
    elapsed = time.perf_counter() - started
    return output, elapsed


def export(model_dir: Path, output: Path, *, sample_rows: int = 64) -> dict[str, Any]:
    torch.manual_seed(20260731)
    output.mkdir(parents=True, exist_ok=True)
    tokenizer_dir = output / "tokenizer"
    tokenizer_dir.mkdir(parents=True, exist_ok=True)
    fp32_path = output / "model.fp32.onnx"
    int8_path = output / "model.int8.onnx"

    tokenizer = AutoTokenizer.from_pretrained(model_dir, local_files_only=True)
    reference_model = AutoModelForSequenceClassification.from_pretrained(
        model_dir,
        local_files_only=True,
    ).eval()
    wrapper = SigmoidSequenceClassifier(reference_model).eval()

    candidates = pd.read_parquet("data/processed/blocking_candidates.parquet")
    sample = candidates.sample(
        n=min(sample_rows, len(candidates)),
        random_state=20260731,
    ).reset_index(drop=True)
    left, right = _texts(sample)
    encoded = tokenizer(
        left,
        right,
        padding=True,
        truncation=True,
        max_length=256,
        return_tensors="pt",
    )
    model_inputs = (
        encoded["input_ids"],
        encoded["attention_mask"],
        encoded["token_type_ids"],
    )
    with torch.inference_mode():
        reference = wrapper(*model_inputs).detach().cpu().numpy().reshape(-1)

    torch.onnx.export(
        wrapper,
        model_inputs,
        fp32_path,
        input_names=["input_ids", "attention_mask", "token_type_ids"],
        output_names=["score"],
        dynamic_axes={
            "input_ids": {0: "batch", 1: "sequence"},
            "attention_mask": {0: "batch", 1: "sequence"},
            "token_type_ids": {0: "batch", 1: "sequence"},
            "score": {0: "batch"},
        },
        opset_version=17,
        do_constant_folding=True,
        dynamo=False,
    )
    onnx.checker.check_model(onnx.load(fp32_path))
    quantize_dynamic(
        model_input=str(fp32_path),
        model_output=str(int8_path),
        weight_type=QuantType.QInt8,
    )
    onnx.checker.check_model(onnx.load(int8_path))

    fp32_scores, fp32_elapsed = _ort_predict(fp32_path, encoded)
    int8_scores, int8_elapsed = _ort_predict(int8_path, encoded)
    fp32_error = np.abs(reference - fp32_scores)
    int8_error = np.abs(reference - int8_scores)
    reference_order = np.argsort(reference)[::-1]
    int8_order = np.argsort(int8_scores)[::-1]
    top_count = min(20, len(reference_order))
    rank_agreement = len(
        set(reference_order[:top_count].tolist()) & set(int8_order[:top_count].tolist())
    ) / max(top_count, 1)

    for name in (
        "tokenizer.json",
        "tokenizer_config.json",
        "special_tokens_map.json",
        "vocab.txt",
    ):
        source = model_dir / name
        if source.exists():
            shutil.copy2(source, tokenizer_dir / name)

    metrics: dict[str, Any] = {
        "version": "e3-cross-encoder-onnx-v2",
        "source_model": str(model_dir.as_posix()),
        "source_model_config_sha256": _sha256(model_dir / "config.json"),
        "tokenizer_sha256": _sha256(model_dir / "tokenizer.json"),
        "sample_rows": len(sample),
        "max_length": 256,
        "opset": 17,
        "fp32": {
            "path": fp32_path.name,
            "sha256": _sha256(fp32_path),
            "size_bytes": fp32_path.stat().st_size,
            "max_absolute_error": float(fp32_error.max()),
            "mean_absolute_error": float(fp32_error.mean()),
            "sample_latency_seconds": fp32_elapsed,
        },
        "int8": {
            "path": int8_path.name,
            "sha256": _sha256(int8_path),
            "size_bytes": int8_path.stat().st_size,
            "max_absolute_error": float(int8_error.max()),
            "mean_absolute_error": float(int8_error.mean()),
            "top20_set_agreement": rank_agreement,
            "sample_latency_seconds": int8_elapsed,
        },
        "reference_score_checksum": hashlib.sha256(reference.tobytes()).hexdigest(),
        "environment": {
            "torch": torch.__version__,
            "onnx": onnx.__version__,
            "onnxruntime": ort.__version__,
            "providers": ort.get_available_providers(),
        },
    }
    metrics["fp32_parity_passed"] = (
        metrics["fp32"]["max_absolute_error"] <= 0.0001
        and metrics["fp32"]["mean_absolute_error"] <= 0.00001
    )
    metrics["int8_rank_gate_passed"] = rank_agreement >= 0.98
    metrics_path = output / "export_metrics.json"
    metrics_path.write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    print(json.dumps(metrics, indent=2))
    return metrics


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--model-dir",
        type=Path,
        default=Path("data/artifacts/experiments/e3-cross-encoder-v1/model"),
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data/artifacts/v2/challenger"),
    )
    parser.add_argument("--sample-rows", type=int, default=64)
    args = parser.parse_args()
    export(args.model_dir, args.output, sample_rows=args.sample_rows)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
