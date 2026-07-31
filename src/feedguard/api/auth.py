from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from typing import Annotated

from fastapi import Header

from feedguard.domain.errors import FeedGuardError
from feedguard.domain.models import Role


@dataclass(frozen=True)
class Principal:
    actor: str
    role: Role


def authenticate(
    x_api_key: Annotated[str | None, Header(alias="X-API-Key")] = None,
) -> Principal:
    operator_key = os.getenv("FEEDGUARD_OPERATOR_KEY", "dev-operator-key")
    admin_key = os.getenv("FEEDGUARD_ADMIN_KEY", "dev-admin-key")
    reviewer_key = os.getenv("FEEDGUARD_REVIEWER_KEY", "dev-reviewer-key")
    if x_api_key and secrets.compare_digest(x_api_key, admin_key):
        return Principal(actor="admin-api-key", role=Role.ADMIN)
    if x_api_key and secrets.compare_digest(x_api_key, operator_key):
        return Principal(actor="operator-api-key", role=Role.OPERATOR)
    if x_api_key and secrets.compare_digest(x_api_key, reviewer_key):
        return Principal(actor="reviewer-api-key", role=Role.REVIEWER)
    raise FeedGuardError(
        "authentication_required",
        "A valid X-API-Key is required",
        status_code=401,
    )
