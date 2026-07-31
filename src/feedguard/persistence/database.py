from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from feedguard.persistence.models import Base, MasterRecordRow

AUDIT_TRIGGER_SQL = (
    """
    CREATE TRIGGER IF NOT EXISTS audit_events_no_update
    BEFORE UPDATE ON audit_events
    BEGIN
      SELECT RAISE(ABORT, 'audit_events are append-only');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS audit_events_no_delete
    BEFORE DELETE ON audit_events
    BEGIN
      SELECT RAISE(ABORT, 'audit_events are append-only');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS review_decisions_no_update
    BEFORE UPDATE ON review_decisions
    BEGIN
      SELECT RAISE(ABORT, 'review_decisions are append-only');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS review_decisions_no_delete
    BEFORE DELETE ON review_decisions
    BEGIN
      SELECT RAISE(ABORT, 'review_decisions are append-only');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS review_task_evidence_no_update
    BEFORE UPDATE OF evidence_json ON review_tasks
    WHEN NEW.evidence_json != OLD.evidence_json
    BEGIN
      SELECT RAISE(ABORT, 'review task evidence is immutable');
    END
    """,
)


class Database:
    def __init__(
        self,
        url: str = "sqlite:///data/feedguard.db",
        *,
        timeout_seconds: float = 5.0,
    ) -> None:
        self._busy_timeout_ms = max(1, int(timeout_seconds * 1000))
        connect_args: dict[str, Any] = {
            "check_same_thread": False,
            "timeout": timeout_seconds,
        }
        self.engine = create_engine(url, connect_args=connect_args, future=True)
        self._sessions = sessionmaker(bind=self.engine, expire_on_commit=False, autoflush=False)
        if self.engine.dialect.name == "sqlite":
            event.listen(self.engine, "connect", self._set_sqlite_pragmas)

    def _set_sqlite_pragmas(self, dbapi_connection: Any, _connection_record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute(f"PRAGMA busy_timeout={self._busy_timeout_ms}")
        cursor.close()

    def initialize(self) -> None:
        Base.metadata.create_all(self.engine)
        with self.engine.begin() as connection:
            for statement in AUDIT_TRIGGER_SQL:
                connection.exec_driver_sql(statement)

    def session(self) -> Session:
        return self._sessions()

    def close(self) -> None:
        self.engine.dispose()

    def session_scope(self) -> Iterator[Session]:
        with self._sessions() as session:
            yield session

    def sqlite_settings(self) -> dict[str, str]:
        with self.engine.connect() as connection:
            return {
                "journal_mode": str(connection.execute(text("PRAGMA journal_mode")).scalar_one()),
                "busy_timeout": str(connection.execute(text("PRAGMA busy_timeout")).scalar_one()),
            }

    def seed_master_records(self, path: Path) -> None:
        records = json.loads(path.read_text(encoding="utf-8"))
        with self._sessions.begin() as session:
            for record in records:
                existing = session.get(MasterRecordRow, record["source_product_id"])
                if existing is None:
                    session.add(MasterRecordRow(**record))
