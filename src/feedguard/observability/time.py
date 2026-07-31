from __future__ import annotations

from datetime import UTC, datetime

from feedguard.domain.models import utc_now


def elapsed_seconds(created_at: datetime) -> float:
    normalized = created_at.replace(tzinfo=UTC) if created_at.tzinfo is None else created_at
    return max(0.0, (utc_now() - normalized).total_seconds())
