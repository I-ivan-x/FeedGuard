from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DatabaseError

from feedguard.domain.errors import ConflictError
from feedguard.domain.models import (
    ApprovalRequest,
    PatchStatus,
    ProductInput,
    Role,
    ScanRequest,
)
from feedguard.persistence.database import Database
from feedguard.persistence.models import AuditEventRow, PatchRow, ProductRow
from feedguard.services.patches import PatchService
from feedguard.services.scan import ScanService


@pytest.fixture
def database(tmp_path: Path) -> Database:
    database = Database(f"sqlite:///{(tmp_path / 'feedguard.db').as_posix()}")
    database.initialize()
    database.seed_master_records(Path("data/fixtures/master_records.json"))
    return database


def _proposal(database: Database, source_id: str, offer_id: str):
    result = ScanService(database, None).scan(
        ScanRequest(
            products=[
                ProductInput(
                    offer_id=offer_id,
                    source_product_id=source_id,
                    title="Product with missing brand",
                )
            ]
        )
    )
    assert len(result.patches) == 1
    return result, result.patches[0]


@pytest.mark.integration
def test_approve_apply_verify_and_idempotent_replay(database: Database) -> None:
    result, proposal = _proposal(database, "src-missing-brand-sony", "offer-brand-fix")
    service = PatchService(database)
    approved = service.approve(
        proposal.patch_id,
        actor="operator-a",
        role=Role.OPERATOR,
        reason=ApprovalRequest(reason="Exact master record checked").reason,
    )
    assert approved.status == PatchStatus.APPROVED
    applied = service.apply(
        proposal.patch_id,
        actor="operator-a",
        role=Role.OPERATOR,
        idempotency_key="apply-brand-fix-1",
    )
    assert applied.status == PatchStatus.VERIFIED
    assert applied.verification["passed"] is True

    replay = service.apply(
        proposal.patch_id,
        actor="operator-a",
        role=Role.OPERATOR,
        idempotency_key="apply-brand-fix-1",
    )
    assert replay.status == PatchStatus.VERIFIED
    assert replay.idempotent_replay is True
    with database.session() as session:
        product = session.get(ProductRow, "offer-brand-fix")
        assert product is not None
        assert product.revision == 2
        assert json.loads(product.payload_json)["brand"] == "Sony"
    assert result.findings


@pytest.mark.integration
def test_approval_idempotency_is_scoped_to_one_patch_operation(database: Database) -> None:
    _, proposal = _proposal(database, "src-missing-brand-sony", "approval-idempotent")
    _, other = _proposal(database, "src-missing-brand-logitech", "approval-other")
    service = PatchService(database)
    first = service.approve(
        proposal.patch_id,
        actor="operator-a",
        role=Role.OPERATOR,
        reason="Exact evidence",
        idempotency_key="approve-once",
    )
    replay = service.approve(
        proposal.patch_id,
        actor="operator-a",
        role=Role.OPERATOR,
        reason="Exact evidence",
        idempotency_key="approve-once",
    )
    assert first.status == PatchStatus.APPROVED
    assert replay.idempotent_replay is True
    with pytest.raises(ConflictError, match="different patch operation"):
        service.approve(
            other.patch_id,
            actor="operator-a",
            role=Role.OPERATOR,
            reason="Exact evidence",
            idempotency_key="approve-once",
        )


@pytest.mark.integration
def test_concurrent_approval_with_same_key_writes_once(database: Database) -> None:
    _, proposal = _proposal(database, "src-missing-brand-sony", "approval-concurrent")
    service = PatchService(database)

    def approve() -> tuple[PatchStatus, bool]:
        result = service.approve(
            proposal.patch_id,
            actor="operator-a",
            role=Role.OPERATOR,
            reason="Exact evidence",
            idempotency_key="approve-concurrent-once",
        )
        return result.status, result.idempotent_replay

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(executor.map(lambda _index: approve(), range(2)))
    assert [status for status, _replay in outcomes] == [
        PatchStatus.APPROVED,
        PatchStatus.APPROVED,
    ]
    assert sum(replay for _status, replay in outcomes) == 1


@pytest.mark.integration
def test_manual_rollback_is_revision_checked_and_idempotent(database: Database) -> None:
    _, proposal = _proposal(database, "src-missing-brand-sony", "manual-rollback")
    service = PatchService(database)
    service.approve(
        proposal.patch_id,
        actor="operator-a",
        role=Role.OPERATOR,
        reason="Exact evidence",
    )
    with database.session() as session:
        product = session.get(ProductRow, proposal.offer_id)
        patch = session.get(PatchRow, str(proposal.patch_id))
        assert product is not None
        assert patch is not None
        before = json.loads(product.payload_json)
        applied = {**before, "brand": "Sony", "revision": 2}
        product.payload_json = json.dumps(applied)
        product.revision = 2
        patch.before_snapshot_json = json.dumps(before)
        patch.applied_revision = 2
        patch.status = PatchStatus.VERIFICATION_FAILED.value
        patch.verification_json = json.dumps({"passed": False})
        session.commit()

    rolled_back = service.rollback(
        proposal.patch_id,
        actor="admin-a",
        role=Role.ADMIN,
        idempotency_key="manual-rollback-once",
    )
    replay = service.rollback(
        proposal.patch_id,
        actor="admin-a",
        role=Role.ADMIN,
        idempotency_key="manual-rollback-once",
    )
    assert rolled_back.status == PatchStatus.ROLLED_BACK
    assert replay.idempotent_replay is True
    with database.session() as session:
        product = session.get(ProductRow, proposal.offer_id)
        assert product is not None
        assert product.revision == 3
        assert json.loads(product.payload_json)["brand"] is None


@pytest.mark.integration
def test_verification_failure_compensates_without_claiming_success(
    database: Database,
) -> None:
    _, proposal = _proposal(database, "src-missing-brand-logitech", "offer-compensate")
    service = PatchService(database)
    service.approve(
        proposal.patch_id,
        actor="operator-a",
        role=Role.OPERATOR,
        reason="Exact master record checked",
    )
    response = service.apply(
        proposal.patch_id,
        actor="operator-a",
        role=Role.OPERATOR,
        idempotency_key="apply-compensate-1",
        force_verification_failure=True,
    )
    assert response.status == PatchStatus.ROLLED_BACK
    assert response.verification["passed"] is False
    with database.session() as session:
        product = session.get(ProductRow, "offer-compensate")
        assert product is not None
        payload = json.loads(product.payload_json)
        assert payload["brand"] is None
        assert product.revision == 3


@pytest.mark.integration
@pytest.mark.safety
def test_audit_events_are_database_enforced_append_only(database: Database) -> None:
    with database.session() as session:
        event = AuditEventRow(
            event_type="test",
            actor="test",
            entity_type="test",
            entity_id="1",
            evidence_json="{}",
            ruleset_version="ruleset-v1",
        )
        session.add(event)
        session.commit()
        event_id = event.event_id

    with (
        database.engine.begin() as connection,
        pytest.raises(DatabaseError, match="append-only"),
    ):
        connection.execute(
            text("UPDATE audit_events SET actor='tamper' WHERE event_id=:event_id"),
            {"event_id": event_id},
        )
    with (
        database.engine.begin() as connection,
        pytest.raises(DatabaseError, match="append-only"),
    ):
        connection.execute(
            text("DELETE FROM audit_events WHERE event_id=:event_id"),
            {"event_id": event_id},
        )


@pytest.mark.integration
def test_sqlite_runtime_settings(database: Database) -> None:
    settings = database.sqlite_settings()
    assert settings["journal_mode"].lower() == "wal"
    assert settings["busy_timeout"] == "5000"


@pytest.mark.integration
@pytest.mark.safety
def test_sqlite_busy_fails_closed_while_reads_continue(tmp_path: Path) -> None:
    database = Database(
        f"sqlite:///{(tmp_path / 'busy.db').as_posix()}",
        timeout_seconds=0.05,
    )
    database.initialize()
    with database.engine.connect() as writer:
        writer.exec_driver_sql("BEGIN IMMEDIATE")
        writer.execute(
            text(
                "INSERT INTO master_records "
                "(source_product_id, canonical_brand, manufacturer, revision) "
                "VALUES ('held-write', 'Held', NULL, 1)"
            )
        )
        with database.engine.connect() as reader:
            assert reader.execute(text("SELECT COUNT(1) FROM master_records")).scalar_one() == 0
            with pytest.raises(DatabaseError, match="locked"):
                reader.execute(
                    text(
                        "INSERT INTO master_records "
                        "(source_product_id, canonical_brand, manufacturer, revision) "
                        "VALUES ('blocked-write', 'Blocked', NULL, 1)"
                    )
                )
        writer.rollback()

    with database.engine.connect() as connection:
        assert connection.execute(text("SELECT COUNT(1) FROM master_records")).scalar_one() == 0
    database.close()


@pytest.mark.integration
@pytest.mark.safety
def test_patch_transaction_failure_leaves_product_and_audit_unchanged(
    database: Database,
) -> None:
    _, proposal = _proposal(database, "src-missing-brand-sony", "offer-tx-failure")
    service = PatchService(database)
    service.approve(
        proposal.patch_id,
        actor="operator-a",
        role=Role.OPERATOR,
        reason="Exact master record checked",
    )
    with database.engine.begin() as connection:
        connection.exec_driver_sql(
            """
            CREATE TRIGGER fail_product_update
            BEFORE UPDATE ON products
            BEGIN
              SELECT RAISE(ABORT, 'injected product transaction failure');
            END
            """
        )

    with pytest.raises(DatabaseError, match="injected product transaction failure"):
        service.apply(
            proposal.patch_id,
            actor="operator-a",
            role=Role.OPERATOR,
            idempotency_key="apply-transaction-failure",
        )

    with database.session() as session:
        product = session.get(ProductRow, "offer-tx-failure")
        assert product is not None
        assert product.revision == 1
        assert json.loads(product.payload_json)["brand"] is None
        assert (
            session.execute(
                text(
                    "SELECT COUNT(1) FROM audit_events "
                    "WHERE event_type='patch_applied' AND entity_id='offer-tx-failure'"
                )
            ).scalar_one()
            == 0
        )
        assert (
            session.execute(
                text("SELECT status FROM patches WHERE patch_id=:patch_id"),
                {"patch_id": str(proposal.patch_id)},
            ).scalar_one()
            == PatchStatus.APPROVED.value
        )
