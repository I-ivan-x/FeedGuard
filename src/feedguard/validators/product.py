from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from feedguard.config import RULESET
from feedguard.domain.models import (
    Evidence,
    FindingKind,
    MasterRecord,
    ProductInput,
)


@dataclass(frozen=True)
class ValidationIssue:
    kind: FindingKind
    message: str
    evidence: Evidence
    proposed_field: str | None = None
    proposed_value: str | None = None


def _gtin_check_digit_valid(value: str) -> bool:
    if not value.isdigit() or len(value) not in {8, 12, 13, 14}:
        return False
    digits = [int(character) for character in value]
    payload, check = digits[:-1], digits[-1]
    total = sum(
        digit * (3 if (len(payload) - index) % 2 == 1 else 1) for index, digit in enumerate(payload)
    )
    return (10 - total % 10) % 10 == check


def validate_product(product: ProductInput, master: MasterRecord | None) -> list[ValidationIssue]:
    version = str(RULESET["version"])
    issues: list[ValidationIssue] = []
    if not product.brand or not product.brand.strip():
        details: dict[str, Any] = {
            "source_product_id": product.source_product_id,
            "master_lookup": "exact",
        }
        proposed_value: str | None = None
        if master and master.canonical_brand:
            details.update(
                {
                    "master_revision": master.revision,
                    "canonical_brand": master.canonical_brand,
                }
            )
            proposed_value = master.canonical_brand
        elif master and master.manufacturer:
            details["manufacturer_only"] = master.manufacturer
        issues.append(
            ValidationIssue(
                kind=FindingKind.MISSING_BRAND,
                message=(
                    "Brand is missing; exact master record supplies a canonical brand."
                    if proposed_value
                    else "Brand is missing and no unique canonical brand evidence is available."
                ),
                evidence=Evidence(
                    source="exact_master_record" if master else "runtime_input",
                    rule_version=version,
                    details=details,
                ),
                proposed_field="brand" if proposed_value else None,
                proposed_value=proposed_value,
            )
        )
    if product.gtin and not _gtin_check_digit_valid(product.gtin):
        issues.append(
            ValidationIssue(
                kind=FindingKind.INVALID_GTIN,
                message="GTIN fails the supported length/digit/checksum subset.",
                evidence=Evidence(
                    source="deterministic_validator",
                    rule_version=version,
                    details={
                        "supported_lengths": RULESET["gtin"]["supported_lengths"],
                        "write_allowed": False,
                    },
                ),
            )
        )
    if product.price:
        supported = set(RULESET["price"]["supported_currencies"])
        if product.price.value <= Decimal(0) or product.price.currency not in supported:
            issues.append(
                ValidationIssue(
                    kind=FindingKind.INVALID_PRICE,
                    message="Price must be positive and use a supported ISO currency subset.",
                    evidence=Evidence(
                        source="deterministic_validator",
                        rule_version=version,
                        details={"supported_currencies": sorted(supported), "write_allowed": False},
                    ),
                )
            )
    if product.availability:
        supported_availability = set(RULESET["availability"]["supported_values"])
        if product.availability not in supported_availability:
            issues.append(
                ValidationIssue(
                    kind=FindingKind.INVALID_AVAILABILITY,
                    message="Availability is outside the supported Merchant-style subset.",
                    evidence=Evidence(
                        source="deterministic_validator",
                        rule_version=version,
                        details={
                            "supported_values": sorted(supported_availability),
                            "write_allowed": False,
                        },
                    ),
                )
            )
    for attribute in sorted(product.additional_attributes):
        issues.append(
            ValidationIssue(
                kind=FindingKind.UNSUPPORTED_ATTRIBUTE,
                message=f"Attribute '{attribute}' is not supported by v1.",
                evidence=Evidence(
                    source="runtime_input",
                    rule_version=version,
                    details={"attribute": attribute, "behavior": "manual_review"},
                ),
            )
        )
    return issues


def brand_verification(product: ProductInput, expected_brand: str) -> dict[str, Any]:
    actual = (product.brand or "").strip()
    return {
        "validator": "brand-v1",
        "passed": actual == expected_brand and bool(actual),
        "expected": expected_brand,
        "actual": actual,
    }
