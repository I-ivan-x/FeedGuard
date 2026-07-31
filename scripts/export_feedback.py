from __future__ import annotations

import argparse
import json
from pathlib import Path

from feedguard.domain.models import Role
from feedguard.persistence.database import Database
from feedguard.services.reviews import ReviewService


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Export the latest human-review decisions as a versioned offline artifact."
    )
    parser.add_argument("--database-url", default="sqlite:///data/feedguard.db")
    parser.add_argument("--output-dir", type=Path, default=Path("data/feedback_exports"))
    parser.add_argument("--idempotency-key", required=True)
    parser.add_argument("--actor", default="offline-feedback-export")
    args = parser.parse_args()

    database = Database(args.database_url)
    database.initialize()
    try:
        exported = ReviewService(database, args.output_dir).export_feedback(
            actor=args.actor,
            role=Role.ADMIN,
            idempotency_key=args.idempotency_key,
        )
        print(json.dumps(exported.model_dump(mode="json"), indent=2, sort_keys=True))
    finally:
        database.close()


if __name__ == "__main__":
    main()
