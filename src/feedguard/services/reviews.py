from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from threading import Lock
from typing import Any
from uuid import UUID

from sqlalchemy import func, select

from feedguard.config import MONITORING_CONFIG, RULESET, V2_POLICY
from feedguard.domain.errors import ConflictError, NotFoundError, PolicyDeniedError
from feedguard.domain.models import (
    DriftStatus,
    FeedbackExport,
    FeedbackQuality,
    ReviewDecision,
    ReviewDecisionRequest,
    ReviewLabel,
    ReviewTask,
    ReviewTaskPage,
    ReviewTaskStatus,
    Role,
)
from feedguard.persistence.database import Database
from feedguard.persistence.models import (
    AuditEventRow,
    FeedbackExportRow,
    ReviewDecisionRow,
    ReviewTaskRow,
)

FEEDBACK_SCHEMA_VERSION = "feedguard-feedback-v2"


def _canonical_json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _task(row: ReviewTaskRow) -> ReviewTask:
    return ReviewTask(
        review_task_id=UUID(row.review_task_id),
        scan_id=UUID(row.scan_id),
        query_offer_id=row.query_offer_id,
        catalog_id=row.catalog_id,
        champion_score=row.champion_score,
        champion_version=row.champion_version,
        challenger_score=row.challenger_score,
        challenger_version=row.challenger_version,
        calibration_profile=row.calibration_profile,
        priority=row.priority,
        priority_reasons=json.loads(row.priority_reasons_json),
        evidence=json.loads(row.evidence_json),
        status=ReviewTaskStatus(row.status),
        created_at=row.created_at,
    )


def _decision(row: ReviewDecisionRow, *, replay: bool = False) -> ReviewDecision:
    return ReviewDecision(
        decision_id=UUID(row.decision_id),
        review_task_id=UUID(row.review_task_id),
        label=ReviewLabel(row.label),
        actor=row.actor,
        reason_code=row.reason_code,
        note=row.note,
        label_source=row.label_source,
        supersedes_decision_id=(
            UUID(row.supersedes_decision_id) if row.supersedes_decision_id else None
        ),
        idempotent_replay=replay,
        created_at=row.created_at,
    )


def _export(row: FeedbackExportRow, *, replay: bool = False) -> FeedbackExport:
    return FeedbackExport(
        export_id=UUID(row.export_id),
        schema_version=row.schema_version,
        decision_count=len(json.loads(row.decision_ids_json)),
        file_name=row.file_name,
        checksum=row.checksum,
        idempotent_replay=replay,
        created_at=row.created_at,
    )


def _require_review_role(role: Role) -> None:
    if role not in {Role.REVIEWER, Role.OPERATOR, Role.ADMIN}:
        raise PolicyDeniedError("reviewer, operator, or admin role is required")


def _bounded_idempotency_key(value: str) -> str:
    if not value or len(value) > 256:
        raise PolicyDeniedError("a bounded Idempotency-Key is required")
    return value


class ReviewService:
    def __init__(self, database: Database, export_root: Path) -> None:
        self.database = database
        self.export_root = export_root
        self._decision_lock = Lock()
        self._export_lock = Lock()

    def count_tasks_for_scan(self, scan_id: UUID) -> int:
        with self.database.session() as session:
            return int(
                session.scalar(
                    select(func.count())
                    .select_from(ReviewTaskRow)
                    .where(ReviewTaskRow.scan_id == str(scan_id))
                )
                or 0
            )

    def list_tasks(
        self,
        *,
        role: Role,
        status: ReviewTaskStatus | None,
        limit: int,
        offset: int,
        label: ReviewLabel | None = None,
    ) -> ReviewTaskPage:
        _require_review_role(role)
        max_limit = int(V2_POLICY["review_page_limit"])
        if limit not in {10, 20}:
            raise PolicyDeniedError("review queue budget must be 10 or 20", limit=limit)
        limit = min(limit, max_limit)
        with self.database.session() as session:
            filters = []
            if status is not None:
                filters.append(ReviewTaskRow.status == status.value)
            count_query = select(func.count()).select_from(ReviewTaskRow)
            task_query = select(ReviewTaskRow)
            if label is not None:
                count_query = count_query.join(
                    ReviewDecisionRow,
                    ReviewTaskRow.latest_decision_id == ReviewDecisionRow.decision_id,
                )
                task_query = task_query.join(
                    ReviewDecisionRow,
                    ReviewTaskRow.latest_decision_id == ReviewDecisionRow.decision_id,
                )
                filters.append(ReviewDecisionRow.label == label.value)
            total = session.scalar(count_query.where(*filters))
            rows = session.scalars(
                task_query.where(*filters)
                .order_by(ReviewTaskRow.priority.desc(), ReviewTaskRow.created_at.asc())
                .limit(limit)
                .offset(offset)
            ).all()
            return ReviewTaskPage(
                items=[_task(row) for row in rows],
                total=int(total or 0),
                limit=limit,
                offset=offset,
            )

    def get_task(self, task_id: UUID, *, role: Role) -> ReviewTask:
        _require_review_role(role)
        with self.database.session() as session:
            row = session.get(ReviewTaskRow, str(task_id))
            if row is None:
                raise NotFoundError("review_task", str(task_id))
            return _task(row)

    def list_decisions(self, task_id: UUID, *, role: Role) -> list[ReviewDecision]:
        _require_review_role(role)
        with self.database.session() as session:
            if session.get(ReviewTaskRow, str(task_id)) is None:
                raise NotFoundError("review_task", str(task_id))
            rows = session.scalars(
                select(ReviewDecisionRow)
                .where(ReviewDecisionRow.review_task_id == str(task_id))
                .order_by(ReviewDecisionRow.created_at.asc())
            ).all()
            return [_decision(row) for row in rows]

    def decide(
        self,
        task_id: UUID,
        payload: ReviewDecisionRequest,
        *,
        actor: str,
        role: Role,
        idempotency_key: str,
    ) -> ReviewDecision:
        _require_review_role(role)
        key = _bounded_idempotency_key(idempotency_key)
        allowed_reasons = set(V2_POLICY["review_reason_codes"])
        if payload.reason_code not in allowed_reasons:
            raise PolicyDeniedError(
                "review reason code is not allowed",
                reason_code=payload.reason_code,
            )
        with self._decision_lock:
            return self._decide_serialized(
                task_id,
                payload,
                actor=actor,
                idempotency_key=key,
            )

    def _decide_serialized(
        self,
        task_id: UUID,
        payload: ReviewDecisionRequest,
        *,
        actor: str,
        idempotency_key: str,
    ) -> ReviewDecision:
        with self.database.session() as session:
            replay = session.scalar(
                select(ReviewDecisionRow).where(
                    ReviewDecisionRow.idempotency_key == idempotency_key
                )
            )
            if replay is not None:
                if replay.review_task_id != str(task_id):
                    raise ConflictError(
                        "idempotency_scope_conflict",
                        "Idempotency-Key was already used for a different review task",
                    )
                return _decision(replay, replay=True)

            task = session.get(ReviewTaskRow, str(task_id))
            if task is None:
                raise NotFoundError("review_task", str(task_id))
            decision = ReviewDecisionRow(
                review_task_id=task.review_task_id,
                label=payload.label.value,
                actor=actor,
                reason_code=payload.reason_code,
                note=payload.note,
                label_source="HUMAN_REVIEW",
                supersedes_decision_id=task.latest_decision_id,
                idempotency_key=idempotency_key,
            )
            session.add(decision)
            session.flush()
            before = {
                "status": task.status,
                "latest_decision_id": task.latest_decision_id,
            }
            task.status = ReviewTaskStatus.DECIDED.value
            task.latest_decision_id = decision.decision_id
            session.add(
                AuditEventRow(
                    event_type="review_decided",
                    actor=actor,
                    entity_type="review_task",
                    entity_id=task.review_task_id,
                    before_json=_canonical_json(before),
                    after_json=_canonical_json(
                        {
                            "status": task.status,
                            "latest_decision_id": decision.decision_id,
                            "label": decision.label,
                        }
                    ),
                    evidence_json=task.evidence_json,
                    matcher_version=task.champion_version,
                    ruleset_version=str(RULESET["version"]),
                    data_version="HUMAN_REVIEW",
                )
            )
            session.commit()
            return _decision(decision)

    def feedback_quality(self, *, role: Role) -> FeedbackQuality:
        _require_review_role(role)
        with self.database.session() as session:
            rows = session.execute(
                select(ReviewDecisionRow, ReviewTaskRow).join(
                    ReviewTaskRow,
                    ReviewTaskRow.latest_decision_id == ReviewDecisionRow.decision_id,
                )
            ).all()
            total_tasks = int(session.scalar(select(func.count()).select_from(ReviewTaskRow)) or 0)
        duplicate_count = sum(
            decision.label == ReviewLabel.DUPLICATE.value for decision, _task in rows
        )
        not_duplicate_count = sum(
            decision.label == ReviewLabel.NOT_DUPLICATE.value for decision, _task in rows
        )
        unsure_count = sum(decision.label == ReviewLabel.UNSURE.value for decision, _task in rows)
        binary_count = duplicate_count + not_duplicate_count
        minimum = int(MONITORING_CONFIG["minimum_feedback_labels"])
        rate = duplicate_count / binary_count if binary_count >= minimum else None
        confusion = {"tp": 0, "fp": 0, "tn": 0, "fn": 0}
        for decision, task in rows:
            if decision.label == ReviewLabel.UNSURE.value:
                continue
            evidence = json.loads(task.evidence_json)
            predicted_duplicate = (
                evidence.get("match_snapshot", {}).get("decision") == "review_candidate"
            )
            actual_duplicate = decision.label == ReviewLabel.DUPLICATE.value
            if predicted_duplicate and actual_duplicate:
                confusion["tp"] += 1
            elif predicted_duplicate:
                confusion["fp"] += 1
            elif actual_duplicate:
                confusion["fn"] += 1
            else:
                confusion["tn"] += 1
        stable = binary_count >= minimum
        predicted_positive = confusion["tp"] + confusion["fp"]
        precision = confusion["tp"] / predicted_positive if stable and predicted_positive else None
        coverage = binary_count / total_tasks if stable and total_tasks else None
        return FeedbackQuality(
            status=DriftStatus.OK if rate is not None else DriftStatus.INSUFFICIENT_DATA,
            total_task_count=total_tasks,
            reviewed_task_count=len(rows),
            binary_label_count=binary_count,
            unsure_count=unsure_count,
            duplicate_count=duplicate_count,
            not_duplicate_count=not_duplicate_count,
            minimum_required=minimum,
            observed_review_duplicate_rate=rate,
            queue_precision=precision,
            coverage=coverage,
            confusion_matrix=confusion if stable else None,
        )

    def export_feedback(
        self,
        *,
        actor: str,
        role: Role,
        idempotency_key: str,
    ) -> FeedbackExport:
        if role != Role.ADMIN:
            raise PolicyDeniedError("admin role is required for feedback export")
        key = _bounded_idempotency_key(idempotency_key)
        with self._export_lock:
            return self._export_feedback_serialized(actor=actor, idempotency_key=key)

    def _export_feedback_serialized(
        self,
        *,
        actor: str,
        idempotency_key: str,
    ) -> FeedbackExport:
        key = idempotency_key
        with self.database.session() as session:
            replay = session.scalar(
                select(FeedbackExportRow).where(FeedbackExportRow.idempotency_key == key)
            )
            if replay is not None:
                return _export(replay, replay=True)

            limit = int(V2_POLICY["feedback_export_limit"])
            decisions = session.scalars(
                select(ReviewDecisionRow)
                .join(
                    ReviewTaskRow,
                    ReviewTaskRow.latest_decision_id == ReviewDecisionRow.decision_id,
                )
                .order_by(ReviewDecisionRow.created_at.asc())
                .limit(limit)
            ).all()
            records: list[dict[str, Any]] = []
            decision_ids: list[str] = []
            source_versions: dict[str, set[str]] = {
                "bundle_releases": set(),
                "data_manifest_sha256": set(),
                "catalog_versions": set(),
                "catalog_checksums": set(),
                "champion_versions": set(),
                "challenger_versions": set(),
            }
            for decision in decisions:
                task = session.get(ReviewTaskRow, decision.review_task_id)
                if task is None:
                    continue
                task_payload = _task(task)
                evidence = task_payload.evidence
                for version_group, evidence_key in (
                    ("bundle_releases", "source_bundle_release"),
                    ("data_manifest_sha256", "data_manifest_sha256"),
                    ("catalog_versions", "catalog_version"),
                    ("catalog_checksums", "catalog_checksum"),
                ):
                    value = evidence.get(evidence_key)
                    if value:
                        source_versions[version_group].add(str(value))
                source_versions["champion_versions"].add(task.champion_version)
                if task.challenger_version:
                    source_versions["challenger_versions"].add(task.challenger_version)
                decision_ids.append(decision.decision_id)
                records.append(
                    {
                        "decision": _decision(decision).model_dump(mode="json"),
                        "review_task": task_payload.model_dump(mode="json"),
                    }
                )
            lineage = {
                "label_source": "HUMAN_REVIEW",
                "source_separation": {
                    "human_review": True,
                    "wdc_ground_truth": False,
                    "synthetic_fixture": False,
                },
                "ruleset_version": str(RULESET["version"]),
                "source_versions": {key: sorted(values) for key, values in source_versions.items()},
                "decision_ids": decision_ids,
                "record_count": len(records),
            }
            body = {
                "schema_version": FEEDBACK_SCHEMA_VERSION,
                "lineage": lineage,
                "records": records,
            }
            checksum = hashlib.sha256(_canonical_json(body).encode("utf-8")).hexdigest()
            row = FeedbackExportRow(
                schema_version=FEEDBACK_SCHEMA_VERSION,
                decision_ids_json=_canonical_json(decision_ids),
                lineage_json=_canonical_json(lineage),
                file_name="pending",
                checksum=checksum,
                idempotency_key=key,
            )
            session.add(row)
            session.flush()
            row.file_name = f"feedback-{row.export_id}.json"
            artifact = {
                **body,
                "export_id": row.export_id,
                "checksum": checksum,
                "created_at": row.created_at.isoformat(),
            }
            self.export_root.mkdir(parents=True, exist_ok=True)
            target = self.export_root / row.file_name
            temporary = target.with_suffix(".tmp")
            temporary.write_text(
                json.dumps(artifact, ensure_ascii=False, sort_keys=True, indent=2),
                encoding="utf-8",
            )
            os.replace(temporary, target)
            session.add(
                AuditEventRow(
                    event_type="feedback_exported",
                    actor=actor,
                    entity_type="feedback_export",
                    entity_id=row.export_id,
                    before_json=None,
                    after_json=_canonical_json(
                        {
                            "schema_version": row.schema_version,
                            "decision_count": len(decision_ids),
                            "file_name": row.file_name,
                            "checksum": checksum,
                        }
                    ),
                    evidence_json=_canonical_json(lineage),
                    ruleset_version=str(RULESET["version"]),
                    data_version=FEEDBACK_SCHEMA_VERSION,
                )
            )
            session.commit()
            return _export(row)

    def get_export(self, export_id: UUID, *, role: Role) -> FeedbackExport:
        if role != Role.ADMIN:
            raise PolicyDeniedError("admin role is required for feedback export metadata")
        with self.database.session() as session:
            row = session.get(FeedbackExportRow, str(export_id))
            if row is None:
                raise NotFoundError("feedback_export", str(export_id))
            return _export(row)
