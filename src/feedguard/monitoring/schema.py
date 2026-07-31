from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import Field

from feedguard.domain.models import StrictModel, utc_now


class MonitoringObservation(StrictModel):
    title_length: float
    description_length: float | None = None
    candidate_count: float
    blocking_top_score: float | None = None
    champion_score: float | None = None
    challenger_score: float | None = None
    brand_known: str
    currency: str
    availability: str
    match_decision: str
    challenger_status: str
    disagreement: bool = False
    fallback: bool = False


class NumericReference(StrictModel):
    bin_edges: list[float]
    probabilities: list[float]
    missing_rate: float = Field(ge=0.0, le=1.0)
    enabled: bool


class CategoricalReference(StrictModel):
    probabilities: dict[str, float]
    missing_rate: float = Field(ge=0.0, le=1.0)
    enabled: bool


class MonitoringBaseline(StrictModel):
    schema_version: str = "feedguard-monitoring-baseline-v2"
    baseline_version: str
    source_version: str
    sample_count: int = Field(ge=1)
    numeric: dict[str, NumericReference]
    categorical: dict[str, CategoricalReference]
    behavior_rates: dict[str, float]
    lineage: dict[str, Any]
    checksum: str
    created_at: datetime = Field(default_factory=utc_now)
