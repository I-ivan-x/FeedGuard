"""FeedGuard v1 schema baseline."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0001_v1"
down_revision = None
branch_labels = None
depends_on = None


def _created_at() -> sa.Column[object]:
    return sa.Column("created_at", sa.DateTime(), nullable=False)


def upgrade() -> None:
    op.create_table(
        "master_records",
        sa.Column("source_product_id", sa.String(128), primary_key=True),
        sa.Column("canonical_brand", sa.String(256), nullable=True),
        sa.Column("manufacturer", sa.String(256), nullable=True),
        sa.Column("revision", sa.Integer(), nullable=False),
    )
    op.create_table(
        "products",
        sa.Column("offer_id", sa.String(128), primary_key=True),
        sa.Column("source_product_id", sa.String(128), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        _created_at(),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_products_source_product_id", "products", ["source_product_id"])
    op.create_table(
        "scans",
        sa.Column("scan_id", sa.String(36), primary_key=True),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("request_json", sa.Text(), nullable=False),
        sa.Column("result_json", sa.Text(), nullable=False),
        _created_at(),
    )
    op.create_table(
        "findings",
        sa.Column("finding_id", sa.String(36), primary_key=True),
        sa.Column("scan_id", sa.String(36), sa.ForeignKey("scans.scan_id"), nullable=False),
        sa.Column("offer_id", sa.String(128), sa.ForeignKey("products.offer_id"), nullable=False),
        sa.Column("kind", sa.String(64), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("evidence_json", sa.Text(), nullable=False),
        sa.Column("resolved_by_patch_id", sa.String(36), nullable=True),
        _created_at(),
    )
    op.create_index("ix_findings_scan_id", "findings", ["scan_id"])
    op.create_index("ix_findings_offer_id", "findings", ["offer_id"])
    op.create_table(
        "patches",
        sa.Column("patch_id", sa.String(36), primary_key=True),
        sa.Column(
            "finding_id", sa.String(36), sa.ForeignKey("findings.finding_id"), nullable=False
        ),
        sa.Column("offer_id", sa.String(128), sa.ForeignKey("products.offer_id"), nullable=False),
        sa.Column("field_name", sa.String(64), nullable=False),
        sa.Column("before_value", sa.Text(), nullable=True),
        sa.Column("after_value", sa.Text(), nullable=False),
        sa.Column("expected_revision", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("evidence_json", sa.Text(), nullable=False),
        sa.Column("approved_by", sa.String(128), nullable=True),
        sa.Column("approval_reason", sa.Text(), nullable=True),
        sa.Column("approved_at", sa.DateTime(), nullable=True),
        sa.Column("applied_revision", sa.Integer(), nullable=True),
        sa.Column("before_snapshot_json", sa.Text(), nullable=True),
        sa.Column("verification_json", sa.Text(), nullable=True),
        _created_at(),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("finding_id"),
    )
    op.create_index("ix_patches_offer_id", "patches", ["offer_id"])
    op.create_table(
        "patch_executions",
        sa.Column("execution_id", sa.String(36), primary_key=True),
        sa.Column("patch_id", sa.String(36), sa.ForeignKey("patches.patch_id"), nullable=False),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("idempotency_key", sa.String(256), nullable=False),
        sa.Column("actor", sa.String(128), nullable=False),
        sa.Column("result_json", sa.Text(), nullable=False),
        _created_at(),
    )
    op.create_index("ix_patch_executions_patch_id", "patch_executions", ["patch_id"])
    op.create_index(
        "ix_patch_executions_idempotency_key",
        "patch_executions",
        ["idempotency_key"],
        unique=True,
    )
    op.create_table(
        "audit_events",
        sa.Column("event_id", sa.String(36), primary_key=True),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("actor", sa.String(128), nullable=False),
        sa.Column("entity_type", sa.String(64), nullable=False),
        sa.Column("entity_id", sa.String(128), nullable=False),
        sa.Column("before_json", sa.Text(), nullable=True),
        sa.Column("after_json", sa.Text(), nullable=True),
        sa.Column("evidence_json", sa.Text(), nullable=False),
        sa.Column("matcher_version", sa.String(128), nullable=True),
        sa.Column("ruleset_version", sa.String(128), nullable=False),
        sa.Column("data_version", sa.String(128), nullable=True),
        _created_at(),
    )
    op.create_index("ix_audit_events_entity_id", "audit_events", ["entity_id"])
    op.execute(
        "CREATE TRIGGER audit_events_no_update BEFORE UPDATE ON audit_events "
        "BEGIN SELECT RAISE(ABORT, 'audit_events are append-only'); END"
    )
    op.execute(
        "CREATE TRIGGER audit_events_no_delete BEFORE DELETE ON audit_events "
        "BEGIN SELECT RAISE(ABORT, 'audit_events are append-only'); END"
    )


def downgrade() -> None:
    for table in (
        "audit_events",
        "patch_executions",
        "patches",
        "findings",
        "scans",
        "products",
        "master_records",
    ):
        op.drop_table(table)
