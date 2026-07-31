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
    return principal_from_api_key(x_api_key)


def principal_from_api_key(api_key: str | None) -> Principal:
    operator_key = os.getenv("FEEDGUARD_OPERATOR_KEY", "dev-operator-key")
    admin_key = os.getenv("FEEDGUARD_ADMIN_KEY", "dev-admin-key")
    reviewer_key = os.getenv("FEEDGUARD_REVIEWER_KEY", "dev-reviewer-key")
    if api_key and secrets.compare_digest(api_key, admin_key):
        return Principal(actor="admin-api-key", role=Role.ADMIN)
    if api_key and secrets.compare_digest(api_key, operator_key):
        return Principal(actor="operator-api-key", role=Role.OPERATOR)
    if api_key and secrets.compare_digest(api_key, reviewer_key):
        return Principal(actor="reviewer-api-key", role=Role.REVIEWER)
    raise FeedGuardError(
        "authentication_required",
        "A valid X-API-Key is required",
        status_code=401,
    )
