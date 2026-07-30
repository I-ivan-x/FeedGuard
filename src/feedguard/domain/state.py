from __future__ import annotations

from feedguard.domain.models import PatchStatus

ALLOWED_TRANSITIONS: dict[PatchStatus, frozenset[PatchStatus]] = {
    PatchStatus.PROPOSED: frozenset({PatchStatus.APPROVED}),
    PatchStatus.APPROVED: frozenset({PatchStatus.APPLIED}),
    PatchStatus.APPLIED: frozenset({PatchStatus.VERIFIED, PatchStatus.VERIFICATION_FAILED}),
    PatchStatus.VERIFICATION_FAILED: frozenset({PatchStatus.ROLLED_BACK}),
    PatchStatus.VERIFIED: frozenset(),
    PatchStatus.ROLLED_BACK: frozenset(),
}


class InvalidTransition(ValueError):
    pass


def ensure_transition(current: PatchStatus, target: PatchStatus) -> None:
    if target not in ALLOWED_TRANSITIONS[current]:
        raise InvalidTransition(f"Patch transition {current} -> {target} is forbidden")
