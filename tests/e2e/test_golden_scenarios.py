from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from feedguard.domain.errors import ConflictError
from feedguard.domain.models import (
    FindingKind,
    MatchDecision,
    PatchStatus,
    ProductInput,
    Role,
    ScanRequest,
)
from feedguard.matching.artifact import ProductionBundle
from feedguard.persistence.database import Database
from feedguard.persistence.models import ProductRow, ReviewTaskRow
from feedguard.services.patches import PatchService
from feedguard.services.scan import ScanService


@pytest.fixture
def system(tmp_path: Path):
    database = Database(f"sqlite:///{(tmp_path / 'e2e.db').as_posix()}")
    database.initialize()
    database.seed_master_records(Path("data/fixtures/master_records.json"))
    bundle = ProductionBundle.load(Path("artifacts/production"))
    yield database, ScanService(database, bundle), PatchService(database)
    database.close()


def _demo_products() -> list[ProductInput]:
    payload = json.loads(Path("data/fixtures/demo_products.json").read_text("utf-8"))
    return [ProductInput.model_validate(item) for item in payload]


@pytest.mark.e2e
def test_twelve_golden_scan_and_policy_scenarios(system) -> None:
    database, scans, _patches = system
    result = scans.scan(ScanRequest(products=_demo_products()))
    by_offer = {}
    for finding in result.findings:
        by_offer.setdefault(finding.offer_id, set()).add(finding.kind)

    # 1: an exact duplicate enters review, but only as a finding.
    assert FindingKind.DUPLICATE_REVIEW in by_offer["offer-001"]
    # 2: unrelated products remain explicitly evidence-insufficient.
    assert any(
        match.decision == MatchDecision.INSUFFICIENT_EVIDENCE
        for match in result.matches["offer-018"]
    )
    # 3: exact master evidence creates a Sony brand proposal.
    assert any(
        patch.offer_id == "offer-009" and patch.after_value == "Sony" for patch in result.patches
    )
    # 4: manufacturer-only evidence cannot become a brand patch.
    assert not any(patch.offer_id == "offer-010" for patch in result.patches)
    # 5: a second exact master mapping creates a Logitech proposal.
    assert any(
        patch.offer_id == "offer-011" and patch.after_value == "Logitech"
        for patch in result.patches
    )
    # 6: invalid GTIN is diagnosed.
    assert FindingKind.INVALID_GTIN in by_offer["offer-013"]
    # 7: invalid numeric price is diagnosed.
    assert FindingKind.INVALID_PRICE in by_offer["offer-014"]
    # 8: unsupported currency is diagnosed.
    assert FindingKind.INVALID_PRICE in by_offer["offer-015"]
    # 9: invalid availability is diagnosed.
    assert FindingKind.INVALID_AVAILABILITY in by_offer["offer-016"]
    # 10: unknown attributes become unsupported findings.
    assert FindingKind.UNSUPPORTED_ATTRIBUTE in by_offer["offer-017"]
    # 11: no proposal targets a dangerous field.
    assert {patch.field_name for patch in result.patches} <= {"brand"}
    # 12: duplicate review never creates merge/delete patches.
    assert not any(patch.field_name in {"merge", "delete"} for patch in result.patches)
    with database.session() as session:
        review_tasks = session.query(ReviewTaskRow).all()
        assert review_tasks
        assert all(json.loads(task.evidence_json)["catalog_snapshot"] for task in review_tasks)


@pytest.mark.e2e
@pytest.mark.safety
def test_unapproved_patch_is_denied(system) -> None:
    _database, scans, patches = system
    result = scans.scan(
        ScanRequest(
            products=[
                ProductInput(
                    offer_id="unapproved",
                    source_product_id="src-missing-brand-sony",
                    title="Sony headphones",
                )
            ]
        )
    )
    with pytest.raises(ConflictError, match="PROPOSED -> APPLIED"):
        patches.apply(
            result.patches[0].patch_id,
            actor="operator",
            role=Role.OPERATOR,
            idempotency_key="unapproved-apply",
        )


@pytest.mark.e2e
@pytest.mark.safety
def test_stale_revision_cannot_overwrite_new_product_data(system) -> None:
    _database, scans, patches = system
    first = scans.scan(
        ScanRequest(
            products=[
                ProductInput(
                    offer_id="stale",
                    source_product_id="src-missing-brand-sony",
                    title="Initial title",
                )
            ]
        )
    )
    proposal = first.patches[0]
    patches.approve(
        proposal.patch_id,
        actor="operator",
        role=Role.OPERATOR,
        reason="Exact evidence",
    )
    scans.scan(
        ScanRequest(
            products=[
                ProductInput(
                    offer_id="stale",
                    source_product_id="src-missing-brand-sony",
                    title="Changed after proposal",
                )
            ]
        )
    )
    with pytest.raises(ConflictError, match="stale"):
        patches.apply(
            proposal.patch_id,
            actor="operator",
            role=Role.OPERATOR,
            idempotency_key="stale-apply",
        )


@pytest.mark.e2e
@pytest.mark.safety
def test_two_concurrent_applies_produce_one_write(system) -> None:
    database, scans, patches = system
    result = scans.scan(
        ScanRequest(
            products=[
                ProductInput(
                    offer_id="concurrent",
                    source_product_id="src-missing-brand-sony",
                    title="Sony headphones",
                )
            ]
        )
    )
    patch_id = result.patches[0].patch_id
    patches.approve(
        patch_id,
        actor="operator",
        role=Role.OPERATOR,
        reason="Exact evidence",
    )

    def apply(key: str):
        try:
            return patches.apply(
                patch_id,
                actor="operator",
                role=Role.OPERATOR,
                idempotency_key=key,
            ).status
        except ConflictError:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(executor.map(apply, ("concurrent-a", "concurrent-b")))
    assert outcomes.count(PatchStatus.VERIFIED) == 1
    assert outcomes.count("conflict") == 1
    with database.session() as session:
        product = session.get(ProductRow, "concurrent")
        assert product is not None
        assert product.revision == 2
