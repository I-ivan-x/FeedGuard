from __future__ import annotations

import secrets

from fastapi import Request

from feedguard.api.auth import Principal
from feedguard.domain.errors import PolicyDeniedError
from feedguard.domain.models import Role


def session_principal(request: Request) -> Principal | None:
    payload = request.session.get("principal")
    if not isinstance(payload, dict):
        return None
    actor = payload.get("actor")
    role = payload.get("role")
    if not isinstance(actor, str) or not isinstance(role, str):
        return None
    try:
        return Principal(actor=actor, role=Role(role))
    except ValueError:
        return None


def establish_session(request: Request, principal: Principal) -> None:
    request.session.clear()
    request.session["principal"] = {
        "actor": principal.actor,
        "role": principal.role.value,
    }
    request.session["csrf_token"] = secrets.token_urlsafe(32)


def csrf_token(request: Request) -> str:
    token = request.session.get("csrf_token")
    if not isinstance(token, str) or len(token) < 32:
        token = secrets.token_urlsafe(32)
        request.session["csrf_token"] = token
    return token


def require_csrf(request: Request, submitted: str) -> None:
    expected = request.session.get("csrf_token")
    if (
        not isinstance(expected, str)
        or not submitted
        or not secrets.compare_digest(expected, submitted)
    ):
        raise PolicyDeniedError("invalid or missing CSRF token")


def rotate_csrf(request: Request) -> str:
    token = secrets.token_urlsafe(32)
    request.session["csrf_token"] = token
    return token
