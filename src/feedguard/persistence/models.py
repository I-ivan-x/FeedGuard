from __future__ import annotations

from datetime import datetime
from uuid import uuid4

from sqlalchemy import Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from feedguard.domain.models import utc_now


class Base(DeclarativeBase):
    pass


def new_id() -> str:
    return str(uuid4())


class ProductRow(Base):
    __tablename__ = "products"

    offer_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    source_product_id: Mapped[str] = mapped_column(String(128), index=True)
    payload_json: Mapped[str] = mapped_column(Text)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(default=utc_now, onupdate=utc_now)


class MasterRecordRow(Base):
    __tablename__ = "master_records"

    source_product_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    canonical_brand: Mapped[str | None] = mapped_column(String(256), nullable=True)
    manufacturer: Mapped[str | None] = mapped_column(String(256), nullable=True)
    revision: Mapped[int] = mapped_column(Integer, default=1)


class ScanRow(Base):
    __tablename__ = "scans"

    scan_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    status: Mapped[str] = mapped_column(String(32), default="completed")
    request_json: Mapped[str] = mapped_column(Text)
    result_json: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utc_now)


class FindingRow(Base):
    __tablename__ = "findings"

    finding_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    scan_id: Mapped[str] = mapped_column(String(36), ForeignKey("scans.scan_id"), index=True)
    offer_id: Mapped[str] = mapped_column(String(128), ForeignKey("products.offer_id"), index=True)
    kind: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32), default="OPEN")
    message: Mapped[str] = mapped_column(Text)
    evidence_json: Mapped[str] = mapped_column(Text)
    resolved_by_patch_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=utc_now)


class PatchRow(Base):
    __tablename__ = "patches"

    patch_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    finding_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("findings.finding_id"), unique=True
    )
    offer_id: Mapped[str] = mapped_column(String(128), ForeignKey("products.offer_id"), index=True)
    field_name: Mapped[str] = mapped_column(String(64))
    before_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    after_value: Mapped[str] = mapped_column(Text)
    expected_revision: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(32), default="PROPOSED")
    evidence_json: Mapped[str] = mapped_column(Text)
    approved_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    approval_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(nullable=True)
    applied_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    before_snapshot_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    verification_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(default=utc_now, onupdate=utc_now)


class PatchExecutionRow(Base):
    __tablename__ = "patch_executions"

    execution_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    patch_id: Mapped[str] = mapped_column(String(36), ForeignKey("patches.patch_id"), index=True)
    action: Mapped[str] = mapped_column(String(32))
    idempotency_key: Mapped[str] = mapped_column(String(256), unique=True, index=True)
    actor: Mapped[str] = mapped_column(String(128))
    result_json: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utc_now)


class AuditEventRow(Base):
    __tablename__ = "audit_events"

    event_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    event_type: Mapped[str] = mapped_column(String(64))
    actor: Mapped[str] = mapped_column(String(128))
    entity_type: Mapped[str] = mapped_column(String(64))
    entity_id: Mapped[str] = mapped_column(String(128), index=True)
    before_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    after_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence_json: Mapped[str] = mapped_column(Text)
    matcher_version: Mapped[str | None] = mapped_column(String(128), nullable=True)
    ruleset_version: Mapped[str] = mapped_column(String(128))
    data_version: Mapped[str | None] = mapped_column(String(128), nullable=True)
    chain_seq: Mapped[int] = mapped_column(Integer, unique=True, index=True)
    previous_hash: Mapped[str] = mapped_column(String(64))
    event_hash: Mapped[str] = mapped_column(String(64), unique=True)
    chain_version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(default=utc_now)


class ReviewTaskRow(Base):
    __tablename__ = "review_tasks"

    review_task_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    scan_id: Mapped[str] = mapped_column(String(36), ForeignKey("scans.scan_id"), index=True)
    query_offer_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("products.offer_id"), index=True
    )
    catalog_id: Mapped[str] = mapped_column(String(128), index=True)
    champion_score: Mapped[float] = mapped_column(Float)
    champion_version: Mapped[str] = mapped_column(String(128))
    challenger_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    challenger_version: Mapped[str | None] = mapped_column(String(128), nullable=True)
    calibration_profile: Mapped[str] = mapped_column(String(128))
    priority: Mapped[float] = mapped_column(Float, index=True)
    priority_reasons_json: Mapped[str] = mapped_column(Text)
    evidence_json: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), default="OPEN", index=True)
    latest_decision_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=utc_now)


class ReviewDecisionRow(Base):
    __tablename__ = "review_decisions"

    decision_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    review_task_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("review_tasks.review_task_id"), index=True
    )
    label: Mapped[str] = mapped_column(String(32))
    actor: Mapped[str] = mapped_column(String(128))
    reason_code: Mapped[str] = mapped_column(String(64))
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    label_source: Mapped[str] = mapped_column(String(64), default="HUMAN_REVIEW")
    supersedes_decision_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("review_decisions.decision_id"), nullable=True
    )
    idempotency_key: Mapped[str] = mapped_column(String(256), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(default=utc_now)


class FeedbackExportRow(Base):
    __tablename__ = "feedback_exports"

    export_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    schema_version: Mapped[str] = mapped_column(String(64))
    decision_ids_json: Mapped[str] = mapped_column(Text)
    lineage_json: Mapped[str] = mapped_column(Text)
    file_name: Mapped[str] = mapped_column(String(256))
    checksum: Mapped[str] = mapped_column(String(64))
    idempotency_key: Mapped[str] = mapped_column(String(256), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(default=utc_now)


class DriftWindowRow(Base):
    __tablename__ = "drift_windows"

    window_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    baseline_version: Mapped[str] = mapped_column(String(128))
    window_version: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    sample_count: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(32), index=True)
    report_json: Mapped[str] = mapped_column(Text)
    report_checksum: Mapped[str] = mapped_column(String(64))
    synthetic: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(default=utc_now)
