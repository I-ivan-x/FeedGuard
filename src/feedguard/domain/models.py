from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator


def utc_now() -> datetime:
    return datetime.now(UTC)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Role(StrEnum):
    OPERATOR = "operator"
    ADMIN = "admin"


class FindingKind(StrEnum):
    DUPLICATE_REVIEW = "duplicate_review"
    MISSING_BRAND = "missing_brand"
    INVALID_GTIN = "invalid_gtin"
    INVALID_PRICE = "invalid_price"
    INVALID_AVAILABILITY = "invalid_availability"
    UNSUPPORTED_ATTRIBUTE = "unsupported_attribute"


class FindingStatus(StrEnum):
    OPEN = "OPEN"
    RESOLVED = "RESOLVED"


class PatchStatus(StrEnum):
    PROPOSED = "PROPOSED"
    APPROVED = "APPROVED"
    APPLIED = "APPLIED"
    VERIFIED = "VERIFIED"
    VERIFICATION_FAILED = "VERIFICATION_FAILED"
    ROLLED_BACK = "ROLLED_BACK"


class MatchDecision(StrEnum):
    REVIEW_CANDIDATE = "review_candidate"
    INSUFFICIENT_EVIDENCE = "insufficient_duplicate_evidence"
    UNAVAILABLE_OR_UNSUPPORTED = "model_unavailable_or_unsupported"


class Price(StrictModel):
    value: Decimal
    currency: str = Field(min_length=3, max_length=3)

    @field_validator("currency")
    @classmethod
    def uppercase_currency(cls, value: str) -> str:
        return value.upper()


class ProductInput(StrictModel):
    offer_id: str = Field(min_length=1, max_length=128)
    source_product_id: str = Field(min_length=1, max_length=128)
    title: str = Field(min_length=1, max_length=1000)
    description: str | None = Field(default=None, max_length=5000)
    brand: str | None = Field(default=None, max_length=256)
    gtin: str | None = Field(default=None, max_length=32)
    price: Price | None = None
    availability: str | None = Field(default=None, max_length=64)
    additional_attributes: dict[str, Any] = Field(default_factory=dict)
    revision: int = Field(default=1, ge=1)


class MasterRecord(StrictModel):
    source_product_id: str
    canonical_brand: str | None = None
    manufacturer: str | None = None
    revision: int = Field(default=1, ge=1)


class Evidence(StrictModel):
    source: str
    rule_version: str
    details: dict[str, Any] = Field(default_factory=dict)


class Finding(StrictModel):
    finding_id: UUID = Field(default_factory=uuid4)
    scan_id: UUID
    offer_id: str
    kind: FindingKind
    status: FindingStatus = FindingStatus.OPEN
    message: str
    evidence: Evidence
    resolved_by_patch_id: UUID | None = None
    created_at: datetime = Field(default_factory=utc_now)


class MatchResult(StrictModel):
    catalog_id: str
    score: float = Field(ge=0.0, le=1.0)
    calibration_profile: str
    blocking_version: str
    matcher_version: str
    threshold_version: str
    decision: MatchDecision
    evidence: dict[str, Any] = Field(default_factory=dict)


class ScanRequest(StrictModel):
    products: list[ProductInput] = Field(min_length=1, max_length=100)
    dry_run: bool = True
    calibration_profile: str = "match_prevalence_10pct_v1"


class ScanResult(StrictModel):
    scan_id: UUID = Field(default_factory=uuid4)
    status: str = "completed"
    model_available: bool
    model_status_reason: str | None = None
    ruleset_version: str
    findings: list[Finding]
    matches: dict[str, list[MatchResult]]
    patches: list[PatchProposal] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)


class PatchProposal(StrictModel):
    patch_id: UUID = Field(default_factory=uuid4)
    finding_id: UUID
    offer_id: str
    field_name: str
    before_value: str | None
    after_value: str
    expected_revision: int = Field(ge=1)
    evidence: Evidence
    status: PatchStatus = PatchStatus.PROPOSED
    created_at: datetime = Field(default_factory=utc_now)


class ApprovalRequest(StrictModel):
    reason: str = Field(min_length=3, max_length=1000)


class PatchResponse(StrictModel):
    patch_id: UUID
    status: PatchStatus
    product_revision: int | None = None
    idempotent_replay: bool = False
    verification: dict[str, Any] = Field(default_factory=dict)


class ErrorBody(StrictModel):
    code: str
    message: str
    request_id: str
    details: dict[str, Any] = Field(default_factory=dict)


class ErrorResponse(StrictModel):
    error: ErrorBody
