from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
from scipy import sparse
from sklearn.feature_extraction.text import TfidfVectorizer

from feedguard.matching.normalization import blocking_text


@dataclass(frozen=True)
class BlockingConfig:
    version: str = "b0-tfidf-char3-5-v1"
    analyzer: str = "char"
    ngram_min: int = 3
    ngram_max: int = 5
    top_k: int = 20


class B0Blocker:
    def __init__(self, config: BlockingConfig | None = None) -> None:
        self.config = config or BlockingConfig()
        self.vectorizer = TfidfVectorizer(
            analyzer=self.config.analyzer,
            ngram_range=(self.config.ngram_min, self.config.ngram_max),
            norm="l2",
            lowercase=False,
            dtype=np.float32,
        )
        self.catalog_ids: list[str] = []
        self.catalog_clusters: list[str | None] = []
        self.catalog_records: list[dict[str, Any]] = []
        self.catalog_matrix: sparse.csr_matrix | None = None

    def fit(self, catalog: pd.DataFrame) -> B0Blocker:
        required = {"id", "title"}
        if missing := required - set(catalog.columns):
            raise ValueError(f"catalog missing fields: {sorted(missing)}")
        if len(catalog) > 5000:
            raise ValueError("v1 catalog is limited to 5,000 records")
        records = catalog.fillna("").to_dict(orient="records")
        texts = [blocking_text(record) for record in records]
        self.catalog_matrix = self.vectorizer.fit_transform(texts).tocsr()
        self.catalog_ids = [str(record["id"]) for record in records]
        self.catalog_clusters = [
            str(record["cluster_id"]) if record.get("cluster_id") not in (None, "") else None
            for record in records
        ]
        self.catalog_records = records
        return self

    def retrieve(self, query: dict[str, Any], top_k: int | None = None) -> list[dict[str, Any]]:
        if self.catalog_matrix is None:
            raise RuntimeError("blocker is not fitted")
        limit = min(top_k or self.config.top_k, len(self.catalog_ids))
        query_matrix = self.vectorizer.transform([blocking_text(query)])
        similarities = (query_matrix @ self.catalog_matrix.T).toarray()[0]
        order = np.argsort(-similarities, kind="stable")
        query_id = str(query.get("id") or query.get("offer_id") or "")
        results: list[dict[str, Any]] = []
        for index in order:
            if self.catalog_ids[index] == query_id:
                continue
            results.append(
                {
                    "catalog_id": self.catalog_ids[index],
                    "cluster_id": self.catalog_clusters[index],
                    "score": float(similarities[index]),
                    "record": self.catalog_records[index],
                }
            )
            if len(results) == limit:
                break
        return results

    def recall_at(self, queries: pd.DataFrame, k: int) -> float:
        eligible = queries[queries["has_catalog_match"]]
        if eligible.empty:
            return 0.0
        hits = 0
        for record in eligible.fillna("").to_dict(orient="records"):
            expected = str(record["cluster_id"])
            if any(item["cluster_id"] == expected for item in self.retrieve(record, top_k=k)):
                hits += 1
        return hits / len(eligible)

    def save(self, directory: Path) -> dict[str, str]:
        if self.catalog_matrix is None:
            raise RuntimeError("blocker is not fitted")
        directory.mkdir(parents=True, exist_ok=True)
        files = {
            "vectorizer.joblib": self.vectorizer,
            "catalog_matrix.joblib": self.catalog_matrix,
            "catalog_records.json": self.catalog_records,
            "blocking_config.json": asdict(self.config),
        }
        for name, value in files.items():
            path = directory / name
            if name.endswith(".joblib"):
                joblib.dump(value, path)
            else:
                path.write_text(json.dumps(value, indent=2, default=str), encoding="utf-8")
        manifest = {name: _sha256(directory / name) for name in files}
        (directory / "blocking_checksums.json").write_text(
            json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8"
        )
        return manifest

    @classmethod
    def load(cls, directory: Path) -> B0Blocker:
        config_payload = json.loads((directory / "blocking_config.json").read_text("utf-8"))
        checksums = json.loads((directory / "blocking_checksums.json").read_text("utf-8"))
        for name, expected in checksums.items():
            if _sha256(directory / name) != expected:
                raise ValueError(f"blocking artifact checksum mismatch: {name}")
        instance = cls(BlockingConfig(**config_payload))
        instance.vectorizer = joblib.load(directory / "vectorizer.joblib")
        instance.catalog_matrix = joblib.load(directory / "catalog_matrix.joblib")
        instance.catalog_records = json.loads(
            (directory / "catalog_records.json").read_text("utf-8")
        )
        instance.catalog_ids = [str(record["id"]) for record in instance.catalog_records]
        instance.catalog_clusters = [
            str(record["cluster_id"]) if record.get("cluster_id") not in (None, "") else None
            for record in instance.catalog_records
        ]
        return instance


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
