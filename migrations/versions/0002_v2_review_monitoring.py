"""Add v2 review feedback and monitoring tables."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002_v2"
down_revision = "0001_v1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "review_tasks",
        sa.Column("review_task_id", sa.String(36), primary_key=True),
        sa.Column("scan_id", sa.String(36), sa.ForeignKey("scans.scan_id"), nullable=False),
        sa.Column(
            "query_offer_id", sa.String(128), sa.ForeignKey("products.offer_id"), nullable=False
        ),
        sa.Column("catalog_id", sa.String(128), nullable=False),
        sa.Column("champion_score", sa.Float(), nullable=False),
        sa.Column("champion_version", sa.String(128), nullable=False),
        sa.Column("challenger_score", sa.Float(), nullable=True),
        sa.Column("challenger_version", sa.String(128), nullable=True),
        sa.Column("calibration_profile", sa.String(128), nullable=False),
        sa.Column("priority", sa.Float(), nullable=False),
        sa.Column("priority_reasons_json", sa.Text(), nullable=False),
        sa.Column("evidence_json", sa.Text(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("latest_decision_id", sa.String(36), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    for name in ("scan_id", "query_offer_id", "catalog_id", "priority", "status"):
        op.create_index(f"ix_review_tasks_{name}", "review_tasks", [name])
    op.create_table(
        "review_decisions",
        sa.Column("decision_id", sa.String(36), primary_key=True),
        sa.Column(
            "review_task_id",
            sa.String(36),
            sa.ForeignKey("review_tasks.review_task_id"),
            nullable=False,
        ),
        sa.Column("label", sa.String(32), nullable=False),
        sa.Column("actor", sa.String(128), nullable=False),
        sa.Column("reason_code", sa.String(64), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("label_source", sa.String(64), nullable=False),
        sa.Column(
            "supersedes_decision_id",
            sa.String(36),
            sa.ForeignKey("review_decisions.decision_id"),
            nullable=True,
        ),
        sa.Column("idempotency_key", sa.String(256), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_review_decisions_review_task_id", "review_decisions", ["review_task_id"])
    op.create_index(
        "ix_review_decisions_idempotency_key",
        "review_decisions",
        ["idempotency_key"],
        unique=True,
    )
    op.create_table(
        "feedback_exports",
        sa.Column("export_id", sa.String(36), primary_key=True),
        sa.Column("schema_version", sa.String(64), nullable=False),
        sa.Column("decision_ids_json", sa.Text(), nullable=False),
        sa.Column("lineage_json", sa.Text(), nullable=False),
        sa.Column("file_name", sa.String(256), nullable=False),
        sa.Column("checksum", sa.String(64), nullable=False),
        sa.Column("idempotency_key", sa.String(256), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index(
        "ix_feedback_exports_idempotency_key",
        "feedback_exports",
        ["idempotency_key"],
        unique=True,
    )
    op.create_table(
        "drift_windows",
        sa.Column("window_id", sa.String(36), primary_key=True),
        sa.Column("baseline_version", sa.String(128), nullable=False),
        sa.Column("window_version", sa.String(128), nullable=False),
        sa.Column("sample_count", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("report_json", sa.Text(), nullable=False),
        sa.Column("report_checksum", sa.String(64), nullable=False),
        sa.Column("synthetic", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index(
        "ix_drift_windows_window_version",
        "drift_windows",
        ["window_version"],
        unique=True,
    )
    op.create_index("ix_drift_windows_status", "drift_windows", ["status"])
    op.execute(
        "CREATE TRIGGER review_decisions_no_update BEFORE UPDATE ON review_decisions "
        "BEGIN SELECT RAISE(ABORT, 'review_decisions are append-only'); END"
    )
    op.execute(
        "CREATE TRIGGER review_decisions_no_delete BEFORE DELETE ON review_decisions "
        "BEGIN SELECT RAISE(ABORT, 'review_decisions are append-only'); END"
    )
    op.execute(
        "CREATE TRIGGER review_task_evidence_no_update "
        "BEFORE UPDATE OF evidence_json ON review_tasks "
        "WHEN NEW.evidence_json != OLD.evidence_json "
        "BEGIN SELECT RAISE(ABORT, 'review task evidence is immutable'); END"
    )


def downgrade() -> None:
    for trigger in (
        "review_task_evidence_no_update",
        "review_decisions_no_delete",
        "review_decisions_no_update",
    ):
        op.execute(f"DROP TRIGGER IF EXISTS {trigger}")
    for table in ("drift_windows", "feedback_exports", "review_decisions", "review_tasks"):
        op.drop_table(table)
