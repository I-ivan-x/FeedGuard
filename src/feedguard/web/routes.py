from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import quote
from uuid import UUID, uuid4

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select
from starlette.responses import Response
from starlette.templating import Jinja2Templates

from feedguard.api.auth import Principal, principal_from_api_key
from feedguard.config import CASCADE_CONFIG, V2_POLICY
from feedguard.domain.errors import FeedGuardError
from feedguard.domain.models import (
    DriftStatus,
    PatchStatus,
    ReviewDecisionRequest,
    ReviewLabel,
    ReviewTaskStatus,
    Role,
)
from feedguard.matching.artifact import ProductionBundle
from feedguard.monitoring.service import MonitoringService
from feedguard.observability.metrics import Metrics
from feedguard.observability.time import elapsed_seconds
from feedguard.persistence.database import Database
from feedguard.persistence.models import (
    AuditEventRow,
    PatchRow,
    ReviewTaskRow,
)
from feedguard.services.patches import PatchService
from feedguard.services.reviews import ReviewService
from feedguard.web.auth import (
    csrf_token,
    establish_session,
    require_csrf,
    rotate_csrf,
    session_principal,
)

TEMPLATES = Jinja2Templates(directory=Path(__file__).parent / "templates")
FormText = Annotated[str, Form()]


def _safe_next(value: str) -> str:
    return value if value.startswith("/ui/") and not value.startswith("//") else "/ui/"


def _login_redirect(request: Request) -> RedirectResponse:
    path = request.url.path
    if request.url.query:
        path = f"{path}?{request.url.query}"
    return RedirectResponse(f"/ui/login?next={quote(path, safe='/')}", status_code=303)


def _flash(request: Request, kind: str, message: str) -> None:
    request.session["flash"] = {"kind": kind, "message": message[:1000]}


def _context(
    request: Request,
    *,
    principal: Principal | None,
    page: str,
    **values: Any,
) -> dict[str, Any]:
    return {
        "request": request,
        "principal": principal,
        "page": page,
        "csrf_token": csrf_token(request),
        "flash": request.session.pop("flash", None),
        "policy_version": V2_POLICY["version"],
        **values,
    }


def _render(
    request: Request,
    name: str,
    *,
    principal: Principal | None,
    page: str,
    status_code: int = 200,
    **values: Any,
) -> Response:
    return TEMPLATES.TemplateResponse(
        request=request,
        name=name,
        context=_context(
            request,
            principal=principal,
            page=page,
            **values,
        ),
        status_code=status_code,
    )


def _principal_or_redirect(request: Request) -> Principal | RedirectResponse:
    principal = session_principal(request)
    return principal if principal is not None else _login_redirect(request)


def _action_error(
    request: Request,
    exc: FeedGuardError,
    target: str,
    metrics: Metrics,
) -> RedirectResponse:
    if exc.code == "policy_denied" and "CSRF" in exc.message:
        metrics.ui_csrf_denials.inc()
    _flash(request, "error", f"{exc.code}: {exc.message}")
    return RedirectResponse(target, status_code=303)


def build_ui_router(
    *,
    database: Database,
    bundle: ProductionBundle | None,
    review_service: ReviewService,
    patch_service: PatchService,
    monitoring_service: MonitoringService,
    metrics: Metrics,
) -> APIRouter:
    router = APIRouter(include_in_schema=False)

    @router.get("/ui/login")
    def login_page(request: Request, next: str = "/ui/") -> Response:
        if session_principal(request) is not None:
            return RedirectResponse(_safe_next(next), status_code=303)
        return _render(
            request,
            "login.html",
            principal=None,
            page="login",
            next_path=_safe_next(next),
        )

    @router.post("/ui/login")
    def login(
        request: Request,
        api_key: FormText,
        csrf: FormText,
        next: Annotated[str, Form()] = "/ui/",
    ) -> Response:
        try:
            require_csrf(request, csrf)
            principal = principal_from_api_key(api_key)
        except FeedGuardError as exc:
            metrics.ui_auth_denials.inc()
            return _render(
                request,
                "login.html",
                principal=None,
                page="login",
                next_path=_safe_next(next),
                error="Login failed. Check the local API key and try again.",
                status_code=exc.status_code,
            )
        establish_session(request, principal)
        _flash(request, "success", f"Signed in with {principal.role.value} permissions.")
        return RedirectResponse(_safe_next(next), status_code=303)

    @router.post("/ui/logout")
    def logout(request: Request, csrf: FormText) -> Response:
        try:
            require_csrf(request, csrf)
        except FeedGuardError as exc:
            return _action_error(request, exc, "/ui/", metrics)
        request.session.clear()
        return RedirectResponse("/ui/login", status_code=303)

    @router.get("/ui/")
    def overview(request: Request) -> Response:
        principal = _principal_or_redirect(request)
        if isinstance(principal, RedirectResponse):
            return principal
        with database.session() as session:
            open_reviews = session.scalar(
                select(func.count())
                .select_from(ReviewTaskRow)
                .where(ReviewTaskRow.status == ReviewTaskStatus.OPEN.value)
            )
            open_patches = session.scalar(
                select(func.count())
                .select_from(PatchRow)
                .where(
                    PatchRow.status.in_([PatchStatus.PROPOSED.value, PatchStatus.APPROVED.value])
                )
            )
            audit_events = session.scalar(select(func.count()).select_from(AuditEventRow))
        quality = review_service.feedback_quality(role=principal.role)
        bundle_summary = (
            {
                "release": bundle.manifest["release"],
                "matcher": bundle.manifest["matcher"]["version"],
                "catalog_version": bundle.manifest["blocking"]["catalog_version"],
                "catalog_size": bundle.manifest["blocking"]["catalog_size"],
            }
            if bundle is not None
            else None
        )
        return _render(
            request,
            "overview.html",
            principal=principal,
            page="overview",
            mode="FULL" if bundle is not None else "DEGRADED_RULES_ONLY",
            bundle=bundle_summary,
            sqlite=database.sqlite_settings(),
            open_reviews=int(open_reviews or 0),
            open_patches=int(open_patches or 0),
            audit_events=int(audit_events or 0),
            feedback_quality=quality,
        )

    @router.get("/ui/reviews")
    def reviews(
        request: Request,
        filter: str = "OPEN",
        budget: int = 10,
        offset: int = 0,
    ) -> Response:
        principal = _principal_or_redirect(request)
        if isinstance(principal, RedirectResponse):
            return principal
        normalized = filter.upper()
        status = (
            ReviewTaskStatus.DECIDED
            if normalized in {"DECIDED", "UNSURE"}
            else ReviewTaskStatus.OPEN
        )
        label = ReviewLabel.UNSURE if normalized == "UNSURE" else None
        try:
            page_data = review_service.list_tasks(
                role=principal.role,
                status=status,
                label=label,
                limit=budget,
                offset=max(0, offset),
            )
        except FeedGuardError as exc:
            _flash(request, "error", f"{exc.code}: {exc.message}")
            return RedirectResponse("/ui/reviews?filter=OPEN&budget=10", status_code=303)
        latest_labels: dict[str, str] = {}
        for task in page_data.items:
            decisions = review_service.list_decisions(task.review_task_id, role=principal.role)
            if decisions:
                latest_labels[str(task.review_task_id)] = decisions[-1].label.value
        return _render(
            request,
            "reviews.html",
            principal=principal,
            page="reviews",
            queue=page_data,
            active_filter=normalized,
            budget=budget,
            latest_labels=latest_labels,
        )

    @router.get("/ui/reviews/{review_task_id}")
    def review_detail(request: Request, review_task_id: UUID) -> Response:
        principal = _principal_or_redirect(request)
        if isinstance(principal, RedirectResponse):
            return principal
        try:
            task = review_service.get_task(review_task_id, role=principal.role)
            decisions = review_service.list_decisions(review_task_id, role=principal.role)
        except FeedGuardError as exc:
            return _action_error(request, exc, "/ui/reviews", metrics)
        return _render(
            request,
            "review_detail.html",
            principal=principal,
            page="reviews",
            task=task,
            decisions=decisions,
            query=task.evidence.get("query_snapshot", {}),
            catalog=task.evidence.get("catalog_snapshot", {}),
            match=task.evidence.get("match_snapshot", {}),
            reason_codes=V2_POLICY["review_reason_codes"],
            idempotency_key=f"ui-review-{uuid4()}",
        )

    @router.post("/ui/reviews/{review_task_id}/decisions")
    def decide_review(
        request: Request,
        review_task_id: UUID,
        label: FormText,
        reason_code: FormText,
        note: Annotated[str, Form()] = "",
        idempotency_key: FormText = "",
        csrf: FormText = "",
    ) -> Response:
        principal = _principal_or_redirect(request)
        if isinstance(principal, RedirectResponse):
            return principal
        target = f"/ui/reviews/{review_task_id}"
        try:
            require_csrf(request, csrf)
            task = review_service.get_task(review_task_id, role=principal.role)
            response = review_service.decide(
                review_task_id,
                ReviewDecisionRequest(
                    label=ReviewLabel(label),
                    reason_code=reason_code,
                    note=note or None,
                ),
                actor=principal.actor,
                role=principal.role,
                idempotency_key=idempotency_key,
            )
        except (FeedGuardError, ValueError) as exc:
            if isinstance(exc, FeedGuardError):
                return _action_error(request, exc, target, metrics)
            _flash(request, "error", "Invalid review label or form value.")
            return RedirectResponse(target, status_code=303)
        rotate_csrf(request)
        if not response.idempotent_replay:
            metrics.review_decisions.labels(label=response.label.value).inc()
            if response.label == ReviewLabel.UNSURE:
                metrics.review_unsure.inc()
            age = elapsed_seconds(task.created_at)
            metrics.review_queue_age.observe(age)
            metrics.review_decision_latency.observe(age)
        replay = " (idempotent replay)" if response.idempotent_replay else ""
        _flash(
            request,
            "success",
            (
                f"Review saved as {response.label.value}{replay}. "
                "No merge, delete, or catalog mutation was created."
            ),
        )
        return RedirectResponse(target, status_code=303)

    @router.get("/ui/patches")
    def patches(request: Request) -> Response:
        principal = _principal_or_redirect(request)
        if isinstance(principal, RedirectResponse):
            return principal
        with database.session() as session:
            rows = session.scalars(
                select(PatchRow).order_by(PatchRow.created_at.desc()).limit(100)
            ).all()
            patch_items = [
                {
                    "row": row,
                    "evidence": json.loads(row.evidence_json),
                    "can_approve": (
                        principal.role in {Role.OPERATOR, Role.ADMIN}
                        and row.status == PatchStatus.PROPOSED.value
                    ),
                    "can_apply": (
                        principal.role in {Role.OPERATOR, Role.ADMIN}
                        and row.status == PatchStatus.APPROVED.value
                    ),
                    "can_rollback": (
                        principal.role == Role.ADMIN
                        and row.status == PatchStatus.VERIFICATION_FAILED.value
                    ),
                    "idempotency_key": f"ui-patch-{row.patch_id}-{uuid4()}",
                    "approval_idempotency_key": f"ui-approve-{row.patch_id}-{uuid4()}",
                }
                for row in rows
            ]
        return _render(
            request,
            "patches.html",
            principal=principal,
            page="patches",
            patches=patch_items,
        )

    @router.post("/ui/patches/{patch_id}/approve")
    def approve_patch(
        request: Request,
        patch_id: UUID,
        reason: FormText,
        idempotency_key: FormText,
        csrf: FormText,
    ) -> Response:
        principal = _principal_or_redirect(request)
        if isinstance(principal, RedirectResponse):
            return principal
        try:
            require_csrf(request, csrf)
            response = patch_service.approve(
                patch_id,
                actor=principal.actor,
                role=principal.role,
                reason=reason,
                idempotency_key=idempotency_key,
            )
        except FeedGuardError as exc:
            return _action_error(request, exc, "/ui/patches", metrics)
        rotate_csrf(request)
        metrics.patch_operations.labels(action="approve", outcome="success").inc()
        _flash(request, "success", f"Patch approved; current state is {response.status.value}.")
        return RedirectResponse("/ui/patches", status_code=303)

    @router.post("/ui/patches/{patch_id}/apply")
    def apply_patch(
        request: Request,
        patch_id: UUID,
        idempotency_key: FormText,
        confirmation: FormText,
        csrf: FormText,
    ) -> Response:
        principal = _principal_or_redirect(request)
        if isinstance(principal, RedirectResponse):
            return principal
        if confirmation != "APPLY":
            _flash(request, "error", "Apply confirmation was not provided.")
            return RedirectResponse("/ui/patches", status_code=303)
        try:
            require_csrf(request, csrf)
            response = patch_service.apply(
                patch_id,
                actor=principal.actor,
                role=principal.role,
                idempotency_key=idempotency_key,
            )
        except FeedGuardError as exc:
            return _action_error(request, exc, "/ui/patches", metrics)
        rotate_csrf(request)
        metrics.patch_operations.labels(action="apply", outcome="success").inc()
        metrics.verifications.labels(
            outcome=("passed" if response.verification.get("passed") else "failed_or_rolled_back")
        ).inc()
        verification = (
            "verification passed"
            if response.verification.get("passed")
            else "verification failed or compensated"
        )
        _flash(
            request,
            "success",
            f"Patch state: {response.status.value}; {verification}.",
        )
        return RedirectResponse("/ui/patches", status_code=303)

    @router.post("/ui/patches/{patch_id}/rollback")
    def rollback_patch(
        request: Request,
        patch_id: UUID,
        idempotency_key: FormText,
        confirmation: FormText,
        csrf: FormText,
    ) -> Response:
        principal = _principal_or_redirect(request)
        if isinstance(principal, RedirectResponse):
            return principal
        if confirmation != "ROLLBACK":
            _flash(request, "error", "Rollback confirmation was not provided.")
            return RedirectResponse("/ui/patches", status_code=303)
        try:
            require_csrf(request, csrf)
            response = patch_service.rollback(
                patch_id,
                actor=principal.actor,
                role=principal.role,
                idempotency_key=idempotency_key,
            )
        except FeedGuardError as exc:
            return _action_error(request, exc, "/ui/patches", metrics)
        rotate_csrf(request)
        metrics.patch_operations.labels(action="rollback", outcome="success").inc()
        _flash(request, "success", f"Rollback completed: {response.status.value}.")
        return RedirectResponse("/ui/patches", status_code=303)

    @router.get("/ui/monitoring")
    def monitoring(request: Request) -> Response:
        principal = _principal_or_redirect(request)
        if isinstance(principal, RedirectResponse):
            return principal
        quality = review_service.feedback_quality(role=principal.role)
        report = monitoring_service.current_report()
        metrics.feedback_sample_size.set(quality.binary_label_count)
        for status in DriftStatus:
            metrics.drift_status.labels(status=status.value).set(
                1 if status == report.status else 0
            )
        metrics.drift_window_size.set(report.sample_count)
        return _render(
            request,
            "monitoring.html",
            principal=principal,
            page="monitoring",
            quality=quality,
            drift=report,
        )

    @router.get("/ui/releases")
    def releases(request: Request) -> Response:
        principal = _principal_or_redirect(request)
        if isinstance(principal, RedirectResponse):
            return principal
        return _render(
            request,
            "releases.html",
            principal=principal,
            page="releases",
            cascade=CASCADE_CONFIG,
            manifest=bundle.manifest if bundle is not None else None,
            release_evidence=bundle.release_evidence() if bundle is not None else None,
            database_schema_revision=database.schema_revision(),
        )

    @router.get("/ui/audit")
    def audit(request: Request) -> Response:
        principal = _principal_or_redirect(request)
        if isinstance(principal, RedirectResponse):
            return principal
        with database.session() as session:
            events = session.scalars(
                select(AuditEventRow).order_by(AuditEventRow.chain_seq.desc()).limit(50)
            ).all()
        verification = database.verify_audit_chain()
        metrics.audit_chain_valid.set(1 if verification.valid else 0)
        return _render(
            request,
            "audit.html",
            principal=principal,
            page="audit",
            events=events,
            verification_status=("VERIFIED" if verification.valid else "INVALID"),
            verification_message=(
                f"{verification.event_count} chained event(s); "
                f"head {verification.head_hash or 'GENESIS'}."
                if verification.valid
                else (
                    f"First invalid sequence {verification.first_invalid_sequence}: "
                    f"{verification.reason}. Mutations are fail-closed; reads remain available."
                )
            ),
        )

    return router
