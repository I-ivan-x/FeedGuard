"""Backfill and enforce the v2 audit hash chain."""

from __future__ import annotations

import hashlib
import json
from typing import Any

import sqlalchemy as sa
from alembic import op

revision = "0003_audit"
down_revision = "0002_v2"
branch_labels = None
depends_on = None

GENESIS_HASH = "0" * 64
AUDIT_COLUMNS = (
    "event_id",
    "event_type",
    "actor",
    "entity_type",
    "entity_id",
    "before_json",
    "after_json",
    "evidence_json",
    "matcher_version",
    "ruleset_version",
    "data_version",
)


def _hash(row: dict[str, Any], sequence: int, previous: str) -> str:
    payload = {
        "chain_seq": sequence,
        "chain_version": 1,
        "previous_hash": previous,
        **{name: row.get(name) for name in AUDIT_COLUMNS},
    }
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _append_only_triggers() -> None:
    op.execute(
        "CREATE TRIGGER audit_events_no_update BEFORE UPDATE ON audit_events "
        "BEGIN SELECT RAISE(ABORT, 'audit_events are append-only'); END"
    )
    op.execute(
        "CREATE TRIGGER audit_events_no_delete BEFORE DELETE ON audit_events "
        "BEGIN SELECT RAISE(ABORT, 'audit_events are append-only'); END"
    )
    op.execute(
        "CREATE TRIGGER audit_events_chain_fields BEFORE INSERT ON audit_events "
        "WHEN NEW.chain_seq != COALESCE((SELECT MAX(chain_seq) + 1 FROM audit_events), 1) "
        "OR length(NEW.previous_hash) != 64 OR length(NEW.event_hash) != 64 "
        "BEGIN SELECT RAISE(ABORT, 'audit chain fields invalid'); END"
    )


def upgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS audit_events_no_update")
    op.execute("DROP TRIGGER IF EXISTS audit_events_no_delete")
    op.add_column(
        "audit_events",
        sa.Column("chain_seq", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "audit_events",
        sa.Column("previous_hash", sa.String(64), nullable=False, server_default=""),
    )
    op.add_column(
        "audit_events",
        sa.Column("event_hash", sa.String(64), nullable=False, server_default=""),
    )
    op.add_column(
        "audit_events",
        sa.Column("chain_version", sa.Integer(), nullable=False, server_default="1"),
    )
    connection = op.get_bind()
    rows = connection.execute(
        sa.text(
            "SELECT rowid, " + ", ".join(AUDIT_COLUMNS) + " "
            "FROM audit_events ORDER BY created_at, rowid"
        )
    ).mappings()
    previous = GENESIS_HASH
    for sequence, row in enumerate(rows, start=1):
        digest = _hash(dict(row), sequence, previous)
        connection.execute(
            sa.text(
                "UPDATE audit_events SET chain_seq=:sequence, previous_hash=:previous, "
                "event_hash=:digest, chain_version=1 WHERE rowid=:rowid"
            ),
            {
                "sequence": sequence,
                "previous": previous,
                "digest": digest,
                "rowid": row["rowid"],
            },
        )
        previous = digest
    op.create_index("ix_audit_events_chain_seq", "audit_events", ["chain_seq"], unique=True)
    op.create_index("uq_audit_events_event_hash", "audit_events", ["event_hash"], unique=True)
    _append_only_triggers()


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS audit_events_chain_fields")
    op.execute("DROP TRIGGER IF EXISTS audit_events_no_update")
    op.execute("DROP TRIGGER IF EXISTS audit_events_no_delete")
    op.drop_index("uq_audit_events_event_hash", table_name="audit_events")
    op.drop_index("ix_audit_events_chain_seq", table_name="audit_events")
    with op.batch_alter_table("audit_events") as batch:
        batch.drop_column("chain_version")
        batch.drop_column("event_hash")
        batch.drop_column("previous_hash")
        batch.drop_column("chain_seq")
    op.execute(
        "CREATE TRIGGER audit_events_no_update BEFORE UPDATE ON audit_events "
        "BEGIN SELECT RAISE(ABORT, 'audit_events are append-only'); END"
    )
    op.execute(
        "CREATE TRIGGER audit_events_no_delete BEFORE DELETE ON audit_events "
        "BEGIN SELECT RAISE(ABORT, 'audit_events are append-only'); END"
    )
