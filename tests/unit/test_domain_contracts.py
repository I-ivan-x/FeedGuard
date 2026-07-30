from __future__ import annotations

import pytest
from pydantic import ValidationError

from feedguard.domain.models import PatchStatus, ProductInput, ScanRequest
from feedguard.domain.state import InvalidTransition, ensure_transition


def test_product_rejects_unknown_top_level_field() -> None:
    with pytest.raises(ValidationError):
        ProductInput(
            offer_id="offer-1",
            source_product_id="source-1",
            title="Example",
            invented_field="forbidden",
        )


def test_scan_batch_is_bounded() -> None:
    products = [
        ProductInput(offer_id=f"o-{index}", source_product_id=f"s-{index}", title="x")
        for index in range(101)
    ]
    with pytest.raises(ValidationError):
        ScanRequest(products=products)


def test_patch_state_machine_allows_only_declared_edges() -> None:
    ensure_transition(PatchStatus.PROPOSED, PatchStatus.APPROVED)
    ensure_transition(PatchStatus.APPROVED, PatchStatus.APPLIED)
    ensure_transition(PatchStatus.APPLIED, PatchStatus.VERIFIED)
    ensure_transition(PatchStatus.APPLIED, PatchStatus.VERIFICATION_FAILED)
    ensure_transition(PatchStatus.VERIFICATION_FAILED, PatchStatus.ROLLED_BACK)

    with pytest.raises(InvalidTransition):
        ensure_transition(PatchStatus.PROPOSED, PatchStatus.APPLIED)
    with pytest.raises(InvalidTransition):
        ensure_transition(PatchStatus.VERIFIED, PatchStatus.ROLLED_BACK)
