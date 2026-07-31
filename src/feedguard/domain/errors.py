from __future__ import annotations

from typing import Any


class FeedGuardError(RuntimeError):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int = 400,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or {}


class NotFoundError(FeedGuardError):
    def __init__(self, entity: str, identifier: str) -> None:
        super().__init__(
            "not_found",
            f"{entity} '{identifier}' was not found",
            status_code=404,
            details={"entity": entity, "identifier": identifier},
        )


class ConflictError(FeedGuardError):
    def __init__(self, code: str, message: str, **details: Any) -> None:
        super().__init__(code, message, status_code=409, details=details)


class PolicyDeniedError(FeedGuardError):
    def __init__(self, message: str, **details: Any) -> None:
        super().__init__("policy_denied", message, status_code=403, details=details)


class AuditChainInvalidError(FeedGuardError):
    def __init__(self, *, first_invalid_sequence: int | None, reason: str) -> None:
        super().__init__(
            "audit_chain_invalid",
            "Mutation blocked because the audit chain did not verify",
            status_code=503,
            details={
                "first_invalid_sequence": first_invalid_sequence,
                "reason": reason,
                "read_only_diagnostics_available": True,
            },
        )
