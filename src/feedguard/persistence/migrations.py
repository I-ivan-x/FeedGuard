from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, inspect

from feedguard.persistence.backup import create_verified_backup

V1_REVISION = "0001_v1"
V2_PRE_CHAIN_REVISION = "0002_v2"


class MigrationManager:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self.config = Config(str(Path("alembic.ini").resolve()))
        self.config.set_main_option("script_location", str(Path("migrations").resolve()))

    @property
    def head_revision(self) -> str:
        head = ScriptDirectory.from_config(self.config).get_current_head()
        if head is None:
            raise RuntimeError("migration_head_missing")
        return head

    def current_revision(self) -> str | None:
        with self.engine.connect() as connection:
            return MigrationContext.configure(connection).get_current_revision()

    def _legacy_revision(self) -> str | None:
        tables = set(inspect(self.engine).get_table_names())
        if not tables:
            return None
        if "alembic_version" in tables:
            return self.current_revision()
        if "review_tasks" in tables or "drift_windows" in tables:
            return V2_PRE_CHAIN_REVISION
        if "products" in tables:
            return V1_REVISION
        raise RuntimeError(f"unrecognized_existing_schema:{sorted(tables)}")

    def _database_path(self) -> Path | None:
        database = self.engine.url.database
        if self.engine.dialect.name != "sqlite" or not database or database == ":memory:":
            return None
        return Path(database).resolve()

    def _backup_before_upgrade(self, source_revision: str | None) -> Path | None:
        path = self._database_path()
        if path is None or not path.is_file() or path.stat().st_size == 0:
            return None
        configured = os.getenv("FEEDGUARD_BACKUP_DIR")
        destination = Path(configured) if configured else path.parent / "backups"
        label = f"pre-{source_revision or 'unversioned'}-to-{self.head_revision}"
        return create_verified_backup(path, destination, label=label)

    def upgrade(self, revision: str = "head") -> Path | None:
        legacy_revision = self._legacy_revision()
        current = self.current_revision() if legacy_revision is not None else None
        target = self.head_revision if revision == "head" else revision
        if current == target:
            return None
        backup = (
            self._backup_before_upgrade(current or legacy_revision)
            if legacy_revision is not None
            else None
        )
        with self.engine.begin() as connection:
            self.config.attributes["connection"] = connection
            if current is None and legacy_revision is not None:
                command.stamp(self.config, legacy_revision)
            command.upgrade(self.config, revision)
        return backup

    def downgrade(self, revision: str) -> None:
        with self.engine.begin() as connection:
            self.config.attributes["connection"] = connection
            command.downgrade(self.config, revision)

    def revision_status(self) -> dict[str, str | None]:
        return {
            "current": self.current_revision(),
            "head": self.head_revision,
            "checked_at": datetime.now(UTC).isoformat(),
        }
