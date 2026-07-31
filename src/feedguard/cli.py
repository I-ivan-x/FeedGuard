from __future__ import annotations

import argparse
import json
from pathlib import Path

import uvicorn

from feedguard.persistence.backup import create_verified_backup, restore_backup, verify_backup
from feedguard.persistence.database import Database
from feedguard.persistence.migrations import MigrationManager


def main() -> None:
    parser = argparse.ArgumentParser(prog="feedguard")
    parser.add_argument(
        "command",
        choices=[
            "serve",
            "migrate",
            "audit-verify",
            "backup",
            "backup-verify",
            "backup-restore",
        ],
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", default=8000, type=int)
    parser.add_argument("--db-url", default="sqlite:///data/feedguard.db")
    parser.add_argument("--source", type=Path)
    parser.add_argument("--destination", type=Path)
    parser.add_argument("--metadata", type=Path)
    args = parser.parse_args()
    if args.command == "serve":
        uvicorn.run("feedguard.api.app:app", host=args.host, port=args.port, workers=1)
        return
    if args.command == "backup-verify":
        if args.metadata is None:
            parser.error("--metadata is required")
        print(json.dumps(verify_backup(args.metadata), indent=2))
        return
    if args.command == "backup-restore":
        if args.metadata is None or args.destination is None:
            parser.error("--metadata and --destination are required")
        print(json.dumps(restore_backup(args.metadata, args.destination), indent=2))
        return
    database = Database(args.db_url)
    try:
        if args.command == "migrate":
            backup = MigrationManager(database.engine).upgrade()
            print(
                json.dumps(
                    {
                        **MigrationManager(database.engine).revision_status(),
                        "backup_metadata": str(backup) if backup else None,
                    },
                    indent=2,
                )
            )
        elif args.command == "audit-verify":
            database.initialize()
            result = database.verify_audit_chain()
            print(result.model_dump_json(indent=2))
            if not result.valid:
                raise SystemExit(2)
        elif args.command == "backup":
            if args.source is None or args.destination is None:
                parser.error("--source and --destination are required")
            metadata = create_verified_backup(args.source, args.destination, label="manual")
            print(json.dumps({"backup_metadata": str(metadata)}, indent=2))
    finally:
        database.close()


if __name__ == "__main__":
    main()
