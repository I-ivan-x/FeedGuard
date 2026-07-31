from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from threading import RLock
from typing import Any

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from feedguard.audit.chain import guard_mutating_flush, verify_session
from feedguard.domain.models import AuditVerification
from feedguard.persistence.models import MasterRecordRow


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
        self._mutation_lock = RLock()
        event.listen(self._sessions, "before_flush", self._guard_mutating_flush)
        event.listen(self._sessions, "after_transaction_end", self._release_mutation_lock)
        if self.engine.dialect.name == "sqlite":
            event.listen(self.engine, "connect", self._set_sqlite_pragmas)

    def _set_sqlite_pragmas(self, dbapi_connection: Any, _connection_record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute(f"PRAGMA busy_timeout={self._busy_timeout_ms}")
        cursor.close()

    def _guard_mutating_flush(
        self,
        session: Session,
        flush_context: object,
        instances: object,
    ) -> None:
        if not session.info.get("feedguard_mutation_lock"):
            self._mutation_lock.acquire()
            session.info["feedguard_mutation_lock"] = True
        guard_mutating_flush(session, flush_context, instances)

    def _release_mutation_lock(self, session: Session, transaction: Any) -> None:
        if transaction.parent is not None:
            return
        if session.info.pop("feedguard_mutation_lock", False):
            self._mutation_lock.release()

    def initialize(self) -> None:
        from feedguard.persistence.migrations import MigrationManager

        MigrationManager(self.engine).upgrade()

    def session(self) -> Session:
        return self._sessions()

    def close(self) -> None:
        self.engine.dispose()

    def verify_audit_chain(self) -> AuditVerification:
        with self.session() as session:
            return verify_session(session)

    def schema_revision(self) -> str | None:
        from feedguard.persistence.migrations import MigrationManager

        return MigrationManager(self.engine).current_revision()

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
