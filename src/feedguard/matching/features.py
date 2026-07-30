from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
from numpy.typing import NDArray
from rapidfuzz.fuzz import ratio
from scipy import sparse
from sklearn.feature_extraction.text import TfidfVectorizer

from feedguard.matching.normalization import model_tokens, normalize_text

PAIR_FIELDS = ("title", "description", "brand", "price", "priceCurrency")
BASE_FEATURE_NAMES = (
    "title_char_cosine",
    "description_char_cosine",
    "title_token_jaccard",
    "title_fuzzy_ratio",
    "brand_exact",
    "brand_unknown",
    "brand_conflict",
    "model_token_jaccard",
    "price_relative_difference",
    "currency_exact",
    "missing_fraction",
)
Array = NDArray[Any]


def _side_record(row: Mapping[str, Any], side: str) -> dict[str, Any]:
    return {field: row.get(f"{field}_{side}") for field in PAIR_FIELDS}


def serialize_product(record: Mapping[str, Any]) -> str:
    parts: list[str] = []
    for field in PAIR_FIELDS:
        value = normalize_text(record.get(field))
        if value:
            parts.append(f"[COL] {field} [VAL] {value}")
    return " ".join(parts)


def _jaccard(left: Iterable[str], right: Iterable[str]) -> float:
    left_set, right_set = set(left), set(right)
    if not left_set and not right_set:
        return 0.0
    return len(left_set & right_set) / len(left_set | right_set)


def _safe_price(value: Any) -> float | None:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) and parsed >= 0 else None


@dataclass
class PairFeatureExtractor:
    title_vectorizer: TfidfVectorizer | None = None
    description_vectorizer: TfidfVectorizer | None = None

    def fit(self, frame: pd.DataFrame) -> PairFeatureExtractor:
        title_corpus = self._corpus(frame, "title")
        description_corpus = self._corpus(frame, "description")
        self.title_vectorizer = TfidfVectorizer(
            analyzer="char", ngram_range=(3, 5), min_df=2, norm="l2", dtype=np.float32
        ).fit(title_corpus)
        self.description_vectorizer = TfidfVectorizer(
            analyzer="word", ngram_range=(1, 2), min_df=2, norm="l2", dtype=np.float32
        ).fit(description_corpus or ["missing description", "no description"])
        return self

    @staticmethod
    def _corpus(frame: pd.DataFrame, field: str) -> list[str]:
        values = pd.concat(
            [
                frame[f"{field}_left"].fillna("").astype(str),
                frame[f"{field}_right"].fillna("").astype(str),
            ],
            ignore_index=True,
        )
        normalized = [normalize_text(value) for value in values]
        return [value for value in normalized if value]

    def transform(self, frame: pd.DataFrame) -> Array:
        if self.title_vectorizer is None or self.description_vectorizer is None:
            raise RuntimeError("feature extractor is not fitted")
        title_cosine = self._paired_cosine(frame, "title", self.title_vectorizer)
        description_cosine = self._paired_cosine(frame, "description", self.description_vectorizer)
        rows: list[list[float]] = []
        for position, row in enumerate(frame.fillna("").to_dict(orient="records")):
            left, right = _side_record(row, "left"), _side_record(row, "right")
            left_title = normalize_text(left["title"])
            right_title = normalize_text(right["title"])
            left_brand = normalize_text(left["brand"])
            right_brand = normalize_text(right["brand"])
            left_price, right_price = _safe_price(left["price"]), _safe_price(right["price"])
            if left_price is None or right_price is None:
                price_difference = 1.0
            else:
                price_difference = abs(left_price - right_price) / max(left_price, right_price, 1.0)
                price_difference = min(price_difference, 1.0)
            present = [
                bool(normalize_text(left.get(field))) and bool(normalize_text(right.get(field)))
                for field in PAIR_FIELDS
            ]
            rows.append(
                [
                    title_cosine[position],
                    description_cosine[position],
                    _jaccard(left_title.split(), right_title.split()),
                    ratio(left_title, right_title) / 100.0,
                    float(bool(left_brand) and left_brand == right_brand),
                    float(not left_brand or not right_brand),
                    float(bool(left_brand and right_brand) and left_brand != right_brand),
                    _jaccard(model_tokens(left_title), model_tokens(right_title)),
                    price_difference,
                    float(
                        bool(normalize_text(left["priceCurrency"]))
                        and normalize_text(left["priceCurrency"])
                        == normalize_text(right["priceCurrency"])
                    ),
                    1.0 - sum(present) / len(present),
                ]
            )
        return np.asarray(rows, dtype=np.float32)

    def _paired_cosine(
        self, frame: pd.DataFrame, field: str, vectorizer: TfidfVectorizer
    ) -> list[float]:
        left = vectorizer.transform(
            frame[f"{field}_left"].fillna("").astype(str).map(normalize_text)
        )
        right = vectorizer.transform(
            frame[f"{field}_right"].fillna("").astype(str).map(normalize_text)
        )
        products = sparse.csr_matrix(left.multiply(right))
        values = np.asarray(products.sum(axis=1)).ravel().astype(float)
        return [float(value) for value in values]


def e0_scores(frame: pd.DataFrame, features: Array) -> Array:
    title_cosine = features[:, 0]
    token_jaccard = features[:, 2]
    fuzzy = features[:, 3]
    brand_exact = features[:, 4]
    brand_conflict = features[:, 6]
    model_overlap = features[:, 7]
    scores = (
        0.32 * title_cosine
        + 0.20 * token_jaccard
        + 0.18 * fuzzy
        + 0.12 * brand_exact
        + 0.18 * model_overlap
        - 0.20 * brand_conflict
    )
    return np.asarray(np.clip(scores, 0.0, 1.0), dtype=float)


def encode_pair_cosines(frame: pd.DataFrame, model_name: str, *, batch_size: int = 64) -> Array:
    from sentence_transformers import SentenceTransformer

    model = SentenceTransformer(model_name)
    pair_texts: list[tuple[str, str]] = []
    for row in frame.fillna("").to_dict(orient="records"):
        left = _side_record(row, "left")
        right = _side_record(row, "right")
        pair_texts.append((serialize_product(left), serialize_product(right)))
    texts = list(dict.fromkeys(text for pair in pair_texts for text in pair))
    embeddings = model.encode(
        texts,
        batch_size=batch_size,
        normalize_embeddings=True,
        show_progress_bar=True,
        convert_to_numpy=True,
    )
    by_text = dict(zip(texts, embeddings, strict=True))
    return np.asarray(
        [float(np.dot(by_text[left], by_text[right])) for left, right in pair_texts],
        dtype=np.float32,
    ).reshape(-1, 1)
