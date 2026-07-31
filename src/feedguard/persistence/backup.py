from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast


class BackupVerificationError(RuntimeError):
    pass


def sha256_path(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _inspect_database(path: Path) -> dict[str, Any]:
    connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        integrity = str(connection.execute("PRAGMA integrity_check").fetchone()[0])
        tables = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        counts = {
            table: int(connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
            for table in tables
            if table != "alembic_version"
        }
        revision = None
        if "alembic_version" in tables:
            row = connection.execute("SELECT version_num FROM alembic_version").fetchone()
            revision = row[0] if row else None
        return {"integrity_check": integrity, "revision": revision, "row_counts": counts}
    finally:
        connection.close()


def create_verified_backup(
    source: Path,
    destination_dir: Path,
    *,
    label: str,
) -> Path:
    source = source.resolve()
    if not source.is_file():
        raise BackupVerificationError(f"backup_source_missing:{source}")
    destination_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    target = destination_dir / f"{source.stem}-{label}-{timestamp}.db"
    temporary = target.with_suffix(".tmp")
    source_connection = sqlite3.connect(source)
    target_connection = sqlite3.connect(temporary)
    try:
        source_connection.backup(target_connection)
    finally:
        target_connection.close()
        source_connection.close()
    os.replace(temporary, target)
    inspection = _inspect_database(target)
    if inspection["integrity_check"] != "ok":
        target.unlink(missing_ok=True)
        raise BackupVerificationError("backup_integrity_check_failed")
    metadata = {
        "schema_version": "feedguard-sqlite-backup-v1",
        "source": str(source),
        "backup": target.name,
        "created_at": datetime.now(UTC).isoformat(),
        "sha256": sha256_path(target),
        **inspection,
    }
    metadata_path = target.with_suffix(".metadata.json")
    metadata_path.write_text(json.dumps(metadata, indent=2, sort_keys=True), encoding="utf-8")
    verify_backup(metadata_path)
    return metadata_path


def verify_backup(metadata_path: Path) -> dict[str, Any]:
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    backup = metadata_path.parent / metadata["backup"]
    if not backup.is_file():
        raise BackupVerificationError("backup_file_missing")
    if sha256_path(backup) != metadata.get("sha256"):
        raise BackupVerificationError("backup_checksum_mismatch")
    inspection = _inspect_database(backup)
    if inspection["integrity_check"] != "ok":
        raise BackupVerificationError("backup_integrity_check_failed")
    if inspection["revision"] != metadata.get("revision"):
        raise BackupVerificationError("backup_revision_mismatch")
    if inspection["row_counts"] != metadata.get("row_counts"):
        raise BackupVerificationError("backup_row_counts_mismatch")
    return cast(dict[str, Any], metadata)


def restore_backup(metadata_path: Path, target: Path) -> dict[str, Any]:
    metadata = verify_backup(metadata_path)
    target = target.resolve()
    if target.exists():
        raise BackupVerificationError("restore_target_must_not_exist")
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".restore.tmp")
    shutil.copy2(metadata_path.parent / metadata["backup"], temporary)
    os.replace(temporary, target)
    restored = _inspect_database(target)
    if restored["integrity_check"] != "ok":
        target.unlink(missing_ok=True)
        raise BackupVerificationError("restored_integrity_check_failed")
    if restored["revision"] != metadata.get("revision"):
        target.unlink(missing_ok=True)
        raise BackupVerificationError("restored_revision_mismatch")
    if restored["row_counts"] != metadata.get("row_counts"):
        target.unlink(missing_ok=True)
        raise BackupVerificationError("restored_row_counts_mismatch")
    return restored


def latest_verified_backup_age(directory: Path) -> float | None:
    candidates = sorted(
        directory.glob("*.metadata.json"),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    for metadata_path in candidates:
        try:
            verify_backup(metadata_path)
        except (BackupVerificationError, OSError, json.JSONDecodeError):
            continue
        return max(0.0, time.time() - metadata_path.stat().st_mtime)
    return None
