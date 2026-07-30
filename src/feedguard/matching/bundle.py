from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
from numpy.typing import NDArray
from sklearn.linear_model import LogisticRegression

from feedguard.matching.calibration import PlattCalibrator
from feedguard.matching.features import PairFeatureExtractor, encode_pair_cosines

Array = NDArray[Any]


@dataclass
class MatcherBundle:
    version: str
    feature_extractor: PairFeatureExtractor
    classifier: LogisticRegression
    calibrator: PlattCalibrator
    thresholds: dict[str, float]
    target_prevalences: dict[str, float]
    embedding_model: str | None = None

    def raw_scores(self, frame: pd.DataFrame) -> Array:
        features = self.feature_extractor.transform(frame)
        if self.embedding_model:
            cosine = encode_pair_cosines(frame, self.embedding_model)
            features = np.column_stack([features, cosine])
        return np.asarray(self.classifier.predict_proba(features)[:, 1], dtype=float)

    def calibrated_scores(self, frame: pd.DataFrame, profile: str) -> Array:
        if profile not in self.target_prevalences:
            raise ValueError(f"unsupported calibration profile: {profile}")
        return self.calibrator.predict(self.raw_scores(frame), self.target_prevalences[profile])

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        joblib.dump(self, path)

    @classmethod
    def load(cls, path: Path) -> MatcherBundle:
        value: Any = joblib.load(path)
        if not isinstance(value, cls):
            raise TypeError(f"{path} does not contain MatcherBundle")
        return value
