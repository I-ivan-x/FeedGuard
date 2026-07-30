from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from sqlalchemy import select

from feedguard.config import POLICY, RULESET
from feedguard.domain.errors import ConflictError, NotFoundError, PolicyDeniedError
from feedguard.domain.models import (
    PatchResponse,
    PatchStatus,
    ProductInput,
    Role,
    utc_now,
)
from feedguard.domain.state import InvalidTransition, ensure_transition
from feedguard.persistence.database import Database
from feedguard.persistence.models import (
    AuditEventRow,
    FindingRow,
    PatchExecutionRow,
    PatchRow,
    ProductRow,
)
from feedguard.validators.product import brand_verification


def _response(row: PatchRow, **kwargs: Any) -> PatchResponse:
    verification = json.loads(row.verification_json) if row.verification_json else {}
    return PatchResponse(
        patch_id=UUID(row.patch_id),
        status=PatchStatus(row.status),
        product_revision=row.applied_revision,
        verification=verification,
        **kwargs,
    )


def _ensure_transition(current: PatchStatus, target: PatchStatus) -> None:
    try:
        ensure_transition(current, target)
    except InvalidTransition as exc:
        raise ConflictError(
            "patch_state_conflict",
            str(exc),
            current=current.value,
            target=target.value,
        ) from exc


class PatchService:
    def __init__(self, database: Database) -> None:
        self.database = database

    def approve(self, patch_id: UUID, *, actor: str, role: Role, reason: str) -> PatchResponse:
        if role not in {Role.OPERATOR, Role.ADMIN}:
            raise PolicyDeniedError("operator or admin role is required")
        with self.database.session() as session:
            patch = session.get(PatchRow, str(patch_id))
            if patch is None:
                raise NotFoundError("patch", str(patch_id))
            _ensure_transition(PatchStatus(patch.status), PatchStatus.APPROVED)
            patch.status = PatchStatus.APPROVED.value
            patch.approved_by = actor
            patch.approval_reason = reason
            patch.approved_at = utc_now()
            session.add(
                AuditEventRow(
                    event_type="patch_approved",
                    actor=actor,
                    entity_type="patch",
                    entity_id=patch.patch_id,
                    before_json=json.dumps({"status": PatchStatus.PROPOSED.value}),
                    after_json=json.dumps({"status": PatchStatus.APPROVED.value}),
                    evidence_json=patch.evidence_json,
                    ruleset_version=str(RULESET["version"]),
                )
            )
            session.commit()
            return _response(patch)

    def apply(
        self,
        patch_id: UUID,
        *,
        actor: str,
        role: Role,
        idempotency_key: str,
        force_verification_failure: bool = False,
    ) -> PatchResponse:
        if role not in {Role.OPERATOR, Role.ADMIN}:
            raise PolicyDeniedError("operator or admin role is required")
        if not idempotency_key or len(idempotency_key) > 256:
            raise PolicyDeniedError("a bounded Idempotency-Key is required")
        with self.database.session() as session:
            replay = session.scalar(
                select(PatchExecutionRow).where(
                    PatchExecutionRow.idempotency_key == idempotency_key
                )
            )
            if replay:
                payload = json.loads(replay.result_json)
                payload["idempotent_replay"] = True
                return PatchResponse.model_validate(payload)
            patch = session.get(PatchRow, str(patch_id))
            if patch is None:
                raise NotFoundError("patch", str(patch_id))
            if patch.field_name not in POLICY["write_policy"]["allowed_fields"]:
                raise PolicyDeniedError("patch field is not writable", field=patch.field_name)
            _ensure_transition(PatchStatus(patch.status), PatchStatus.APPLIED)
            product = session.get(ProductRow, patch.offer_id)
            if product is None:
                raise NotFoundError("product", patch.offer_id)
            if product.revision != patch.expected_revision:
                raise ConflictError(
                    "revision_conflict",
                    "proposal revision is stale",
                    expected=patch.expected_revision,
                    actual=product.revision,
                )
            before = json.loads(product.payload_json)
            after = dict(before)
            after[patch.field_name] = patch.after_value
            after["revision"] = product.revision + 1
            product.payload_json = json.dumps(after)
            product.revision += 1
            patch.before_snapshot_json = json.dumps(before)
            patch.applied_revision = product.revision
            patch.status = PatchStatus.APPLIED.value
            session.add(
                AuditEventRow(
                    event_type="patch_applied",
                    actor=actor,
                    entity_type="product",
                    entity_id=product.offer_id,
                    before_json=json.dumps(before),
                    after_json=json.dumps(after),
                    evidence_json=patch.evidence_json,
                    ruleset_version=str(RULESET["version"]),
                )
            )
            session.flush()
            provisional = _response(patch)
            session.add(
                PatchExecutionRow(
                    patch_id=patch.patch_id,
                    action="apply",
                    idempotency_key=idempotency_key,
                    actor=actor,
                    result_json=provisional.model_dump_json(),
                )
            )
            session.commit()
        response = self._verify_and_compensate(
            patch_id,
            actor=actor,
            force_failure=force_verification_failure,
        )
        with self.database.session() as session:
            execution = session.scalar(
                select(PatchExecutionRow).where(
                    PatchExecutionRow.idempotency_key == idempotency_key
                )
            )
            if execution:
                execution.result_json = response.model_dump_json()
                session.commit()
        return response

    def _verify_and_compensate(
        self, patch_id: UUID, *, actor: str, force_failure: bool
    ) -> PatchResponse:
        with self.database.session() as session:
            patch = session.get(PatchRow, str(patch_id))
            if patch is None:
                raise NotFoundError("patch", str(patch_id))
            product = session.get(ProductRow, patch.offer_id)
            if product is None:
                raise NotFoundError("product", patch.offer_id)
            current = ProductInput.model_validate_json(product.payload_json)
            verification = brand_verification(current, patch.after_value)
            if force_failure:
                verification["passed"] = False
                verification["injected_failure"] = True
            patch.verification_json = json.dumps(verification)
            if verification["passed"]:
                _ensure_transition(PatchStatus(patch.status), PatchStatus.VERIFIED)
                patch.status = PatchStatus.VERIFIED.value
                finding = session.get(FindingRow, patch.finding_id)
                if finding:
                    finding.status = "RESOLVED"
                    finding.resolved_by_patch_id = patch.patch_id
                session.add(
                    AuditEventRow(
                        event_type="patch_verified",
                        actor=actor,
                        entity_type="patch",
                        entity_id=patch.patch_id,
                        before_json=json.dumps({"status": PatchStatus.APPLIED.value}),
                        after_json=json.dumps({"status": PatchStatus.VERIFIED.value}),
                        evidence_json=json.dumps(verification),
                        ruleset_version=str(RULESET["version"]),
                    )
                )
                session.commit()
                return _response(patch)

            _ensure_transition(PatchStatus(patch.status), PatchStatus.VERIFICATION_FAILED)
            patch.status = PatchStatus.VERIFICATION_FAILED.value
            session.flush()
            if product.revision != patch.applied_revision:
                session.commit()
                raise ConflictError(
                    "rollback_revision_conflict",
                    "verification failed but product changed after apply",
                    applied_revision=patch.applied_revision,
                    actual_revision=product.revision,
                )
            before = json.loads(patch.before_snapshot_json or "{}")
            rollback = dict(before)
            rollback["revision"] = product.revision + 1
            applied = json.loads(product.payload_json)
            product.payload_json = json.dumps(rollback)
            product.revision += 1
            _ensure_transition(PatchStatus.VERIFICATION_FAILED, PatchStatus.ROLLED_BACK)
            patch.status = PatchStatus.ROLLED_BACK.value
            patch.applied_revision = product.revision
            session.add(
                AuditEventRow(
                    event_type="verification_compensation_rollback",
                    actor=actor,
                    entity_type="product",
                    entity_id=product.offer_id,
                    before_json=json.dumps(applied),
                    after_json=json.dumps(rollback),
                    evidence_json=json.dumps(verification),
                    ruleset_version=str(RULESET["version"]),
                )
            )
            session.commit()
            return _response(patch)

    def rollback(
        self, patch_id: UUID, *, actor: str, role: Role, idempotency_key: str
    ) -> PatchResponse:
        if role != Role.ADMIN:
            raise PolicyDeniedError("admin role is required for rollback")
        with self.database.session() as session:
            patch = session.get(PatchRow, str(patch_id))
            if patch is None:
                raise NotFoundError("patch", str(patch_id))
            if PatchStatus(patch.status) != PatchStatus.VERIFICATION_FAILED:
                raise ConflictError(
                    "rollback_state_conflict",
                    "manual rollback is allowed only after verification failure",
                    status=patch.status,
                )
        return self._verify_and_compensate(patch_id, actor=actor, force_failure=True)
