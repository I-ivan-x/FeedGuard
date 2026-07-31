from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any, cast

from sqlalchemy import Connection, text
from sqlalchemy.orm import Session

from feedguard.domain.errors import AuditChainInvalidError
from feedguard.domain.models import AuditVerification, utc_now
from feedguard.persistence.models import AuditEventRow, new_id

CHAIN_VERSION = 1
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


def canonical_event_payload(
    event: Mapping[str, Any],
    *,
    chain_seq: int,
    previous_hash: str,
    chain_version: int = CHAIN_VERSION,
) -> bytes:
    payload = {
        "chain_seq": chain_seq,
        "chain_version": chain_version,
        "previous_hash": previous_hash,
        **{name: event.get(name) for name in AUDIT_COLUMNS},
    }
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def event_hash(
    event: Mapping[str, Any],
    *,
    chain_seq: int,
    previous_hash: str,
    chain_version: int = CHAIN_VERSION,
) -> str:
    return hashlib.sha256(
        canonical_event_payload(
            event,
            chain_seq=chain_seq,
            previous_hash=previous_hash,
            chain_version=chain_version,
        )
    ).hexdigest()


def _row_mapping(row: Any) -> Mapping[str, Any]:
    return cast(Mapping[str, Any], row._mapping)


def verify_connection(connection: Connection) -> AuditVerification:
    rows = connection.execute(
        text(
            "SELECT chain_seq, chain_version, previous_hash, event_hash, "
            + ", ".join(AUDIT_COLUMNS)
            + " FROM audit_events ORDER BY chain_seq"
        )
    ).all()
    previous = GENESIS_HASH
    expected_sequence = 1
    for row in rows:
        item = _row_mapping(row)
        sequence = item["chain_seq"]
        if sequence != expected_sequence:
            return AuditVerification(
                valid=False,
                event_count=len(rows),
                head_hash=previous if expected_sequence > 1 else None,
                first_invalid_sequence=expected_sequence,
                reason="sequence_gap_or_duplicate",
            )
        if item["chain_version"] != CHAIN_VERSION:
            return AuditVerification(
                valid=False,
                event_count=len(rows),
                head_hash=previous if expected_sequence > 1 else None,
                first_invalid_sequence=sequence,
                reason="chain_version_unsupported",
            )
        if item["previous_hash"] != previous:
            return AuditVerification(
                valid=False,
                event_count=len(rows),
                head_hash=previous if expected_sequence > 1 else None,
                first_invalid_sequence=sequence,
                reason="previous_hash_mismatch",
            )
        expected_hash = event_hash(
            item,
            chain_seq=sequence,
            previous_hash=previous,
            chain_version=CHAIN_VERSION,
        )
        if item["event_hash"] != expected_hash:
            return AuditVerification(
                valid=False,
                event_count=len(rows),
                head_hash=previous if expected_sequence > 1 else None,
                first_invalid_sequence=sequence,
                reason="event_hash_mismatch",
            )
        previous = item["event_hash"]
        expected_sequence += 1
    return AuditVerification(
        valid=True,
        event_count=len(rows),
        head_hash=previous if rows else None,
    )


def verify_session(session: Session) -> AuditVerification:
    return verify_connection(session.connection())


def assert_chain_valid(connection: Connection) -> AuditVerification:
    result = verify_connection(connection)
    if not result.valid:
        raise AuditChainInvalidError(
            first_invalid_sequence=result.first_invalid_sequence,
            reason=result.reason or "unknown",
        )
    return result


def prepare_new_events(session: Session) -> None:
    new_events = [item for item in session.new if isinstance(item, AuditEventRow)]
    if not new_events:
        return
    connection = session.connection()
    verification = assert_chain_valid(connection)
    next_sequence = verification.event_count + 1
    previous = verification.head_hash or GENESIS_HASH
    for item in new_events:
        if not item.event_id:
            item.event_id = new_id()
        if not item.created_at:
            item.created_at = utc_now()
        item.chain_seq = next_sequence
        item.chain_version = CHAIN_VERSION
        item.previous_hash = previous
        item.event_hash = event_hash(
            {name: getattr(item, name) for name in AUDIT_COLUMNS},
            chain_seq=next_sequence,
            previous_hash=previous,
        )
        previous = item.event_hash
        next_sequence += 1


def guard_mutating_flush(
    session: Session,
    _flush_context: object,
    _instances: object,
) -> None:
    if session.info.get("audit_chain_bypass"):
        return
    if not session.new and not session.dirty and not session.deleted:
        return
    connection = session.connection()
    assert_chain_valid(connection)
    prepare_new_events(session)
