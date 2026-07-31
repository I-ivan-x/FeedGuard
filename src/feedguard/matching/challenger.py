from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import onnxruntime as ort
import pandas as pd
from numpy.typing import NDArray
from tokenizers import Tokenizer

from feedguard.matching.calibration import PlattCalibrator
from feedguard.matching.features import PAIR_FIELDS, serialize_product

Array = NDArray[Any]


def decision_disagreement(
    champion_score: float,
    champion_threshold: float,
    challenger_score: float | None,
    challenger_threshold: float | None,
) -> bool:
    if challenger_score is None or challenger_threshold is None:
        return False
    return (champion_score >= champion_threshold) != (challenger_score >= challenger_threshold)


def _side_record(row: dict[str, Any], side: str) -> dict[str, Any]:
    return {field: row.get(f"{field}_{side}") for field in PAIR_FIELDS}


@dataclass
class OnnxChallenger:
    version: str
    model_path: Path
    tokenizer_path: Path
    max_length: int = 256

    def __post_init__(self) -> None:
        self._tokenizer = Tokenizer.from_file(str(self.tokenizer_path / "tokenizer.json"))
        self._tokenizer.enable_truncation(max_length=self.max_length)
        self._tokenizer.enable_padding()
        self._session = ort.InferenceSession(
            str(self.model_path),
            providers=["CPUExecutionProvider"],
        )

    def predict(self, frame: pd.DataFrame, *, batch_size: int = 256) -> Array:
        pairs: list[tuple[str, str]] = []
        for row in frame.fillna("").to_dict(orient="records"):
            pairs.append(
                (
                    serialize_product(_side_record(row, "left")),
                    serialize_product(_side_record(row, "right")),
                )
            )
        outputs: list[Array] = []
        for start in range(0, len(pairs), batch_size):
            encoded = self._tokenizer.encode_batch(pairs[start : start + batch_size])
            inputs = {
                "input_ids": np.asarray([item.ids for item in encoded], dtype=np.int64),
                "attention_mask": np.asarray(
                    [item.attention_mask for item in encoded],
                    dtype=np.int64,
                ),
                "token_type_ids": np.asarray(
                    [item.type_ids for item in encoded],
                    dtype=np.int64,
                ),
            }
            outputs.append(
                np.asarray(self._session.run(["score"], inputs)[0], dtype=float).reshape(-1)
            )
        return np.concatenate(outputs) if outputs else np.asarray([], dtype=float)

    def checksum(self) -> str:
        digest = hashlib.sha256()
        with self.model_path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()


@dataclass
class CascadeBundle:
    version: str
    champion_version: str
    challenger_version: str
    blend_champion_weight: float
    calibrator: PlattCalibrator
    thresholds: dict[str, float]
    target_prevalences: dict[str, float]
    mode: str = "shadow"

    def raw_scores(self, champion_scores: Array, challenger_scores: Array) -> Array:
        if champion_scores.shape != challenger_scores.shape:
            raise ValueError("champion and challenger score shapes differ")
        weight = self.blend_champion_weight
        return np.asarray(
            weight * champion_scores + (1.0 - weight) * challenger_scores,
            dtype=float,
        )

    def calibrated_scores(
        self,
        champion_scores: Array,
        challenger_scores: Array,
        profile: str,
    ) -> Array:
        if profile not in self.target_prevalences:
            raise ValueError(f"unsupported cascade calibration profile: {profile}")
        raw = self.raw_scores(champion_scores, challenger_scores)
        return self.calibrator.predict(raw, self.target_prevalences[profile])
