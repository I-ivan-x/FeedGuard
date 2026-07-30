from __future__ import annotations

from feedguard.config import POLICY
from feedguard.domain.models import MatchDecision


def test_no_destructive_operation_is_allowed() -> None:
    denied = set(POLICY["write_policy"]["permanently_denied_operations"])
    assert {"merge", "delete", "catalog_update"} <= denied
    assert POLICY["write_policy"]["allowed_fields"] == ["brand"]


def test_low_score_wording_does_not_claim_non_duplicate() -> None:
    decision = MatchDecision.INSUFFICIENT_EVIDENCE.value
    assert decision == "insufficient_duplicate_evidence"
    assert "not_duplicate" not in decision
    assert "non_duplicate" not in decision
