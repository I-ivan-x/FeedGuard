from __future__ import annotations

from decimal import Decimal

from feedguard.domain.models import MasterRecord, Price, ProductInput
from feedguard.validators.product import brand_verification, validate_product


def test_exact_master_record_is_required_for_brand_proposal() -> None:
    product = ProductInput(offer_id="o1", source_product_id="s1", title="Sony headphones")
    manufacturer_only = MasterRecord(source_product_id="s1", manufacturer="Sony Corporation")
    issues = validate_product(product, manufacturer_only)
    assert issues[0].proposed_value is None

    canonical = MasterRecord(source_product_id="s1", canonical_brand="Sony")
    issues = validate_product(product, canonical)
    assert issues[0].proposed_field == "brand"
    assert issues[0].proposed_value == "Sony"


def test_dangerous_field_issues_never_propose_writes() -> None:
    product = ProductInput(
        offer_id="o1",
        source_product_id="s1",
        title="Example",
        brand="Brand",
        gtin="12345",
        price=Price(value=Decimal("-1"), currency="ZZZ"),
        availability="available",
    )
    issues = validate_product(product, None)
    assert {issue.kind for issue in issues}
    assert all(issue.proposed_field is None for issue in issues)


def test_brand_verification_is_exact() -> None:
    product = ProductInput(offer_id="o1", source_product_id="s1", title="x", brand="Sony")
    assert brand_verification(product, "Sony")["passed"] is True
    assert brand_verification(product, "SONY")["passed"] is False
