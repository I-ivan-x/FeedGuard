from __future__ import annotations

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text

from feedguard.api.app import create_app
from feedguard.domain.errors import AuditChainInvalidError
from feedguard.persistence.backup import (
    BackupVerificationError,
    restore_backup,
    sha256_path,
    verify_backup,
)
from feedguard.persistence.database import Database
from feedguard.persistence.migrations import MigrationManager
from feedguard.persistence.models import AuditEventRow, MasterRecordRow


def _create_v1_database(path: Path) -> tuple[Database, dict[str, int]]:
    database = Database(f"sqlite:///{path.as_posix()}")
    manager = MigrationManager(database.engine)
    manager.upgrade("0001_v1")
    with database.engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO products "
                "(offer_id, source_product_id, payload_json, revision, created_at, updated_at) "
                "VALUES ('legacy-offer', 'legacy-source', :payload, 1, :now, :now)"
            ),
            {"payload": json.dumps({"offer_id": "legacy-offer"}), "now": "2026-01-01 00:00:00"},
        )
        connection.execute(
            text(
                "INSERT INTO audit_events "
                "(event_id, event_type, actor, entity_type, entity_id, before_json, "
                "after_json, evidence_json, matcher_version, ruleset_version, "
                "data_version, created_at) "
                "VALUES ('legacy-event', 'legacy_created', 'migration-fixture', 'product', "
                "'legacy-offer', NULL, :after, '{}', NULL, 'ruleset-v1', 'legacy', :now)"
            ),
            {"after": json.dumps({"revision": 1}), "now": "2026-01-01 00:00:01"},
        )
    return database, {"products": 1, "audit_events": 1}


@pytest.mark.integration
def test_v1_migration_backup_restart_restore_and_hash_backfill(tmp_path: Path) -> None:
    path = tmp_path / "legacy-v1.db"
    database, expected_counts = _create_v1_database(path)
    manager = MigrationManager(database.engine)
    assert manager.current_revision() == "0001_v1"

    backup_metadata = manager.upgrade()
    assert backup_metadata is not None
    assert manager.current_revision() == "0003_audit"
    verification = database.verify_audit_chain()
    assert verification.valid is True
    assert verification.event_count == 1
    with database.engine.connect() as connection:
        for table, expected in expected_counts.items():
            assert connection.scalar(text(f'SELECT COUNT(*) FROM "{table}"')) == expected
        assert connection.scalar(text("SELECT chain_seq FROM audit_events")) == 1

    database.close()
    restarted = Database(f"sqlite:///{path.as_posix()}")
    restarted.initialize()
    assert restarted.schema_revision() == "0003_audit"
    assert restarted.verify_audit_chain().valid is True
    restarted.close()

    metadata = verify_backup(backup_metadata)
    assert metadata["revision"] == "0001_v1"
    restored_path = tmp_path / "restored-v1.db"
    restored = restore_backup(backup_metadata, restored_path)
    assert restored["revision"] == "0001_v1"
    assert restored["row_counts"]["products"] == 1
    assert restored["row_counts"]["audit_events"] == 1


@pytest.mark.integration
def test_pre_chain_v2_migration_preserves_patch_review_and_audit_counts(tmp_path: Path) -> None:
    path = tmp_path / "pre-chain-v2.db"
    database = Database(f"sqlite:///{path.as_posix()}")
    manager = MigrationManager(database.engine)
    manager.upgrade("0002_v2")
    now = "2026-01-01 00:00:00"
    with database.engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO products "
                "(offer_id, source_product_id, payload_json, revision, created_at, updated_at) "
                "VALUES ('offer', 'source', '{}', 1, :now, :now)"
            ),
            {"now": now},
        )
        connection.execute(
            text(
                "INSERT INTO scans (scan_id, status, request_json, result_json, created_at) "
                "VALUES ('scan', 'completed', '{}', '{}', :now)"
            ),
            {"now": now},
        )
        connection.execute(
            text(
                "INSERT INTO findings "
                "(finding_id, scan_id, offer_id, kind, status, message, evidence_json, created_at) "
                "VALUES ('finding', 'scan', 'offer', 'missing_brand', 'OPEN', 'fixture', '{}', :now)"
            ),
            {"now": now},
        )
        connection.execute(
            text(
                "INSERT INTO patches "
                "(patch_id, finding_id, offer_id, field_name, before_value, after_value, "
                "expected_revision, status, evidence_json, created_at, updated_at) "
                "VALUES ('patch', 'finding', 'offer', 'brand', NULL, 'Sony', 1, "
                "'PROPOSED', '{}', :now, :now)"
            ),
            {"now": now},
        )
        connection.execute(
            text(
                "INSERT INTO review_tasks "
                "(review_task_id, scan_id, query_offer_id, catalog_id, champion_score, "
                "champion_version, calibration_profile, priority, priority_reasons_json, "
                "evidence_json, status, created_at) VALUES "
                "('review', 'scan', 'offer', 'catalog', 0.5, 'champion', 'profile', "
                "1.0, '[\"threshold_uncertainty\"]', '{}', 'OPEN', :now)"
            ),
            {"now": now},
        )
        connection.execute(
            text(
                "INSERT INTO audit_events "
                "(event_id, event_type, actor, entity_type, entity_id, evidence_json, "
                "ruleset_version, created_at) VALUES "
                "('audit', 'patch_proposed', 'system', 'patch', 'patch', '{}', "
                "'ruleset-v1', :now)"
            ),
            {"now": now},
        )
    before = {"patches": 1, "review_tasks": 1, "audit_events": 1}
    backup = manager.upgrade()
    assert backup is not None
    with database.engine.connect() as connection:
        after = {
            table: int(connection.scalar(text(f"SELECT COUNT(*) FROM {table}")) or 0)
            for table in before
        }
    assert after == before
    assert database.verify_audit_chain().valid is True
    assert manager.current_revision() == "0003_audit"
    database.close()


@pytest.mark.integration
def test_migration_failure_leaves_a_verified_recovery_copy(tmp_path: Path) -> None:
    path = tmp_path / "migration-failure.db"
    database, _ = _create_v1_database(path)
    manager = MigrationManager(database.engine)
    before_hash = sha256_path(path)
    with (
        patch(
            "feedguard.persistence.migrations.command.upgrade",
            side_effect=RuntimeError("injected migration failure"),
        ),
        pytest.raises(RuntimeError, match="injected migration failure"),
    ):
        manager.upgrade()
    backups = list((tmp_path / "backups").glob("*.metadata.json"))
    assert len(backups) == 1
    metadata = verify_backup(backups[0])
    assert metadata["revision"] == "0001_v1"
    assert metadata["row_counts"]["products"] == 1
    assert sha256_path(path) == before_hash
    database.close()


@pytest.mark.integration
def test_backup_checksum_corruption_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "backup-corruption.db"
    database, _ = _create_v1_database(path)
    metadata = MigrationManager(database.engine).upgrade()
    assert metadata is not None
    payload = json.loads(metadata.read_text(encoding="utf-8"))
    backup = metadata.parent / payload["backup"]
    with backup.open("ab") as handle:
        handle.write(b"tamper")
    with pytest.raises(BackupVerificationError, match="backup_checksum_mismatch"):
        verify_backup(metadata)
    database.close()


@pytest.mark.integration
def test_audit_tampering_is_diagnosable_and_blocks_mutations(tmp_path: Path) -> None:
    database = Database(f"sqlite:///{(tmp_path / 'audit.db').as_posix()}")
    app = create_app(database=database, bundle_root=Path("artifacts/production"))
    with database.session() as session:
        session.add(
            AuditEventRow(
                event_type="fixture_event",
                actor="test",
                entity_type="fixture",
                entity_id="one",
                before_json=None,
                after_json="{}",
                evidence_json="{}",
                ruleset_version="ruleset-v1",
            )
        )
        session.commit()
    assert database.verify_audit_chain().valid is True

    with database.engine.begin() as connection:
        connection.exec_driver_sql("DROP TRIGGER audit_events_no_update")
        connection.execute(
            text("UPDATE audit_events SET evidence_json=:tampered WHERE chain_seq=1"),
            {"tampered": '{"tampered":true}'},
        )
        connection.exec_driver_sql(
            "CREATE TRIGGER audit_events_no_update BEFORE UPDATE ON audit_events "
            "BEGIN SELECT RAISE(ABORT, 'audit_events are append-only'); END"
        )

    verification = database.verify_audit_chain()
    assert verification.valid is False
    assert verification.first_invalid_sequence == 1
    assert verification.reason == "event_hash_mismatch"
    with database.session() as session:
        assert session.scalar(select(func.count()).select_from(AuditEventRow)) == 1
        session.add(
            MasterRecordRow(
                source_product_id="blocked-write",
                canonical_brand="Blocked",
                revision=1,
            )
        )
        with pytest.raises(AuditChainInvalidError):
            session.commit()

    with TestClient(app) as client:
        audit = client.get("/v2/audit/verify", headers={"X-API-Key": "dev-reviewer-key"})
        assert audit.status_code == 200
        assert audit.json()["valid"] is False
        mutation = client.post(
            "/v1/scans",
            headers={"X-API-Key": "dev-reviewer-key"},
            json={
                "products": [
                    {
                        "offer_id": "blocked-offer",
                        "source_product_id": "blocked-source",
                        "title": "Read only after tamper",
                    }
                ]
            },
        )
        assert mutation.status_code == 503
        assert mutation.json()["error"]["code"] == "audit_chain_invalid"
    database.close()


@pytest.mark.integration
def test_concurrent_audit_writers_form_one_contiguous_chain(tmp_path: Path) -> None:
    database = Database(f"sqlite:///{(tmp_path / 'audit-concurrency.db').as_posix()}")
    database.initialize()

    def write_event(index: int) -> None:
        with database.session() as session:
            session.add(
                AuditEventRow(
                    event_type="concurrency_fixture",
                    actor=f"writer-{index}",
                    entity_type="fixture",
                    entity_id=str(index),
                    before_json=None,
                    after_json="{}",
                    evidence_json="{}",
                    ruleset_version="ruleset-v1",
                )
            )
            session.commit()

    with ThreadPoolExecutor(max_workers=4) as executor:
        list(executor.map(write_event, range(12)))
    verification = database.verify_audit_chain()
    assert verification.valid is True
    assert verification.event_count == 12
    with database.session() as session:
        sequences = session.scalars(
            select(AuditEventRow.chain_seq).order_by(AuditEventRow.chain_seq)
        ).all()
    assert sequences == list(range(1, 13))
    database.close()


@pytest.mark.integration
def test_restore_refuses_to_overwrite_existing_target(tmp_path: Path) -> None:
    path = tmp_path / "restore-source.db"
    database, _ = _create_v1_database(path)
    metadata = MigrationManager(database.engine).upgrade()
    assert metadata is not None
    target = tmp_path / "existing.db"
    sqlite3.connect(target).close()
    with pytest.raises(BackupVerificationError, match="restore_target_must_not_exist"):
        restore_backup(metadata, target)
    database.close()
