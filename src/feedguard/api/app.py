from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Annotated
from uuid import UUID, uuid4

import structlog
from fastapi import Depends, FastAPI, Header, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from starlette.middleware.sessions import SessionMiddleware
from starlette.staticfiles import StaticFiles

from feedguard.api.auth import Principal, authenticate
from feedguard.config import V2_POLICY
from feedguard.domain.errors import FeedGuardError
from feedguard.domain.models import (
    ApprovalRequest,
    AuditVerification,
    DriftReport,
    DriftStatus,
    ErrorBody,
    ErrorResponse,
    FeedbackExport,
    FeedbackQuality,
    PatchResponse,
    ReviewDecision,
    ReviewDecisionRequest,
    ReviewLabel,
    ReviewTask,
    ReviewTaskPage,
    ReviewTaskStatus,
    ScanRequest,
    ScanResult,
)
from feedguard.matching.artifact import ArtifactIncompatible, ProductionBundle
from feedguard.monitoring.service import MonitoringService
from feedguard.observability.metrics import Metrics
from feedguard.observability.time import elapsed_seconds
from feedguard.persistence.backup import latest_verified_backup_age
from feedguard.persistence.database import Database
from feedguard.services.patches import PatchService
from feedguard.services.reviews import ReviewService
from feedguard.services.scan import ScanService
from feedguard.web.routes import build_ui_router

structlog.configure(
    processors=[
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.add_log_level,
        structlog.processors.JSONRenderer(),
    ]
)
LOGGER = structlog.get_logger("feedguard")
PrincipalDependency = Annotated[Principal, Depends(authenticate)]
IdempotencyHeader = Annotated[str | None, Header(alias="Idempotency-Key")]


def _error_response(
    request: Request,
    *,
    code: str,
    message: str,
    status_code: int,
    details: dict[str, object] | None = None,
) -> JSONResponse:
    body = ErrorResponse(
        error=ErrorBody(
            code=code,
            message=message,
            request_id=getattr(request.state, "request_id", "unknown"),
            details=details or {},
        )
    )
    return JSONResponse(status_code=status_code, content=body.model_dump(mode="json"))


def create_app(
    *,
    database: Database | None = None,
    bundle_root: Path | None = None,
    feedback_export_root: Path | None = None,
    monitoring_baseline_path: Path | None = None,
    ui_session_secret: str | None = None,
) -> FastAPI:
    db = database or Database(os.getenv("FEEDGUARD_DB_URL", "sqlite:///data/feedguard.db"))
    db.initialize()
    master_fixture = Path("data/fixtures/master_records.json")
    if master_fixture.exists():
        db.seed_master_records(master_fixture)

    selected_root = bundle_root or Path(os.getenv("FEEDGUARD_BUNDLE_PATH", "artifacts/production"))
    bundle: ProductionBundle | None = None
    degraded_reason: str | None = None
    try:
        bundle = ProductionBundle.load(selected_root)
    except ArtifactIncompatible as exc:
        degraded_reason = str(exc)

    metrics = Metrics()
    metrics.model_available.set(1 if bundle else 0)
    metrics.artifact_incompatible.set(1 if degraded_reason else 0)
    schema_revision = db.schema_revision() or "unversioned"
    metrics.migration_version.labels(version=schema_revision).set(1)
    audit_at_start = db.verify_audit_chain()
    metrics.audit_chain_valid.set(1 if audit_at_start.valid else 0)
    database_file = db.engine.url.database
    if database_file and database_file != ":memory:":
        configured_backup_root = os.getenv("FEEDGUARD_BACKUP_DIR")
        backup_root = (
            Path(configured_backup_root)
            if configured_backup_root
            else Path(database_file).resolve().parent / "backups"
        )
        backup_age = latest_verified_backup_age(backup_root)
        metrics.backup_age.set(backup_age if backup_age is not None else -1)
    scan_service = ScanService(db, bundle)
    patch_service = PatchService(db)
    review_service = ReviewService(
        db,
        feedback_export_root
        or Path(os.getenv("FEEDGUARD_FEEDBACK_EXPORT_DIR", "data/feedback_exports")),
    )
    configured_monitoring_baseline = os.getenv("FEEDGUARD_MONITORING_BASELINE")
    bundled_monitoring_baseline: Path | None = None
    if bundle is not None:
        baseline_metadata = bundle.manifest.get("monitoring_baseline")
        if isinstance(baseline_metadata, dict):
            baseline_relative_path = baseline_metadata.get("path")
            if isinstance(baseline_relative_path, str):
                bundled_monitoring_baseline = selected_root / baseline_relative_path
    monitoring_service = MonitoringService(
        db,
        monitoring_baseline_path
        or (Path(configured_monitoring_baseline) if configured_monitoring_baseline else None)
        or bundled_monitoring_baseline
        or Path("artifacts/monitoring/monitoring_baseline.json"),
    )

    app = FastAPI(
        title="FeedGuard",
        version="0.2.0",
        description=(
            "Single-instance product feed quality reference service. "
            "Duplicate findings are review-only; v1 never auto-merges or deletes."
        ),
    )
    session_secret = (
        ui_session_secret
        or os.getenv("FEEDGUARD_SESSION_SECRET")
        or "dev-feedguard-session-secret-change-me"
    )
    app.add_middleware(
        SessionMiddleware,
        secret_key=session_secret,
        session_cookie=str(V2_POLICY["session"]["cookie_name"]),
        max_age=int(V2_POLICY["session"]["lifetime_minutes"]) * 60,
        same_site="strict",
        https_only=os.getenv("FEEDGUARD_SECURE_COOKIES", "0") == "1",
    )
    web_root = Path(__file__).parents[1] / "web"
    app.mount("/ui/static", StaticFiles(directory=web_root / "static"), name="ui-static")
    app.state.database = db
    app.state.bundle = bundle
    app.state.degraded_reason = degraded_reason
    app.state.metrics = metrics
    app.state.review_service = review_service
    app.state.monitoring_service = monitoring_service
    app.include_router(
        build_ui_router(
            database=db,
            bundle=bundle,
            review_service=review_service,
            patch_service=patch_service,
            monitoring_service=monitoring_service,
            metrics=metrics,
        )
    )

    @app.middleware("http")
    async def request_context(request: Request, call_next):  # type: ignore[no-untyped-def]
        request_id = request.headers.get("X-Request-ID", str(uuid4()))[:128]
        request.state.request_id = request_id
        started = time.perf_counter()
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        LOGGER.info(
            "request_completed",
            request_id=request_id,
            method=request.method,
            path=request.url.path,
            status_code=response.status_code,
            elapsed_ms=round((time.perf_counter() - started) * 1000, 3),
        )
        return response

    @app.exception_handler(FeedGuardError)
    async def handle_domain_error(request: Request, exc: FeedGuardError) -> JSONResponse:
        if exc.code == "policy_denied":
            metrics.policy_denials.labels(code=exc.code).inc()
        if "revision_conflict" in exc.code:
            metrics.revision_conflicts.inc()
        return _error_response(
            request,
            code=exc.code,
            message=exc.message,
            status_code=exc.status_code,
            details=exc.details,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        return _error_response(
            request,
            code="validation_error",
            message="Request body or parameters failed validation",
            status_code=422,
            details={"errors": exc.errors()},
        )

    @app.post("/v1/scans", response_model=ScanResult, tags=["v1 compatibility"])
    def create_scan(
        payload: ScanRequest,
        _principal: PrincipalDependency,
    ) -> ScanResult:
        started = time.perf_counter()
        try:
            result = scan_service.scan(payload)
        except Exception:
            metrics.scan_requests.labels(outcome="error").inc()
            raise
        metrics.scan_requests.labels(outcome="success").inc()
        metrics.scan_latency.observe(time.perf_counter() - started)
        metrics.review_tasks.inc(review_service.count_tasks_for_scan(result.scan_id))
        for matches in result.matches.values():
            for match in matches:
                metrics.match_scores.observe(match.score)
                metrics.match_decisions.labels(decision=match.decision.value).inc()
                if match.model_disagreement:
                    metrics.model_disagreements.inc()
                if match.challenger_status in {"error", "fallback"}:
                    metrics.challenger_events.labels(outcome=match.challenger_status).inc()
        if result.model_status_reason:
            metrics.challenger_events.labels(outcome=result.model_status_reason).inc()
        return result

    @app.get(
        "/v1/scans/{scan_id}",
        response_model=ScanResult,
        tags=["v1 compatibility"],
    )
    def get_scan(
        scan_id: UUID,
        _principal: PrincipalDependency,
    ) -> ScanResult:
        return scan_service.get(scan_id)

    @app.post(
        "/v1/patches/{patch_id}/approve",
        response_model=PatchResponse,
        tags=["v1 compatibility"],
    )
    def approve_patch(
        patch_id: UUID,
        payload: ApprovalRequest,
        principal: PrincipalDependency,
        idempotency_key: IdempotencyHeader = None,
    ) -> PatchResponse:
        response = patch_service.approve(
            patch_id,
            actor=principal.actor,
            role=principal.role,
            reason=payload.reason,
            idempotency_key=idempotency_key,
        )
        metrics.patch_operations.labels(action="approve", outcome="success").inc()
        return response

    @app.post(
        "/v1/patches/{patch_id}/apply",
        response_model=PatchResponse,
        tags=["v1 compatibility"],
    )
    def apply_patch(
        patch_id: UUID,
        principal: PrincipalDependency,
        idempotency_key: IdempotencyHeader = None,
    ) -> PatchResponse:
        response = patch_service.apply(
            patch_id,
            actor=principal.actor,
            role=principal.role,
            idempotency_key=idempotency_key or "",
        )
        metrics.patch_operations.labels(action="apply", outcome="success").inc()
        metrics.verifications.labels(
            outcome=("passed" if response.verification.get("passed") else "failed_or_rolled_back")
        ).inc()
        return response

    @app.post(
        "/v1/patches/{patch_id}/rollback",
        response_model=PatchResponse,
        tags=["v1 compatibility"],
    )
    def rollback_patch(
        patch_id: UUID,
        principal: PrincipalDependency,
        idempotency_key: IdempotencyHeader = None,
    ) -> PatchResponse:
        response = patch_service.rollback(
            patch_id,
            actor=principal.actor,
            role=principal.role,
            idempotency_key=idempotency_key or "",
        )
        metrics.patch_operations.labels(action="rollback", outcome="success").inc()
        return response

    @app.get("/v1/model", tags=["v1 compatibility"])
    def model_info() -> dict[str, object]:
        if bundle is None:
            return {
                "mode": "DEGRADED_RULES_ONLY",
                "model_available": False,
                "reason": degraded_reason,
                "ruleset_version": "ruleset-v1",
            }
        return {
            "mode": "FULL",
            "model_available": True,
            "release": bundle.manifest["release"],
            "matcher": bundle.manifest["matcher"],
            "blocking": bundle.manifest["blocking"],
            "calibration_profiles": bundle.manifest["calibration_profiles"],
            "thresholds": bundle.manifest["thresholds"],
            "ruleset_version": bundle.manifest["ruleset_version"],
        }

    @app.get("/v2/reviews", response_model=ReviewTaskPage, tags=["v2 additions"])
    def list_reviews(
        principal: PrincipalDependency,
        status: ReviewTaskStatus | None = None,
        label: ReviewLabel | None = None,
        limit: int = Query(default=10, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
    ) -> ReviewTaskPage:
        return review_service.list_tasks(
            role=principal.role,
            status=status,
            limit=limit,
            offset=offset,
            label=label,
        )

    @app.get(
        "/v2/reviews/{review_task_id}",
        response_model=ReviewTask,
        tags=["v2 additions"],
    )
    def get_review(
        review_task_id: UUID,
        principal: PrincipalDependency,
    ) -> ReviewTask:
        return review_service.get_task(review_task_id, role=principal.role)

    @app.get(
        "/v2/reviews/{review_task_id}/decisions",
        response_model=list[ReviewDecision],
        tags=["v2 additions"],
    )
    def list_review_decisions(
        review_task_id: UUID,
        principal: PrincipalDependency,
    ) -> list[ReviewDecision]:
        return review_service.list_decisions(review_task_id, role=principal.role)

    @app.post(
        "/v2/reviews/{review_task_id}/decisions",
        response_model=ReviewDecision,
        tags=["v2 additions"],
    )
    def decide_review(
        review_task_id: UUID,
        payload: ReviewDecisionRequest,
        principal: PrincipalDependency,
        idempotency_key: IdempotencyHeader = None,
    ) -> ReviewDecision:
        task = review_service.get_task(review_task_id, role=principal.role)
        response = review_service.decide(
            review_task_id,
            payload,
            actor=principal.actor,
            role=principal.role,
            idempotency_key=idempotency_key or "",
        )
        if not response.idempotent_replay:
            metrics.review_decisions.labels(label=response.label.value).inc()
            if response.label == ReviewLabel.UNSURE:
                metrics.review_unsure.inc()
            age = elapsed_seconds(task.created_at)
            metrics.review_queue_age.observe(age)
            metrics.review_decision_latency.observe(age)
        return response

    @app.get(
        "/v2/feedback/quality",
        response_model=FeedbackQuality,
        tags=["v2 additions"],
    )
    def feedback_quality(principal: PrincipalDependency) -> FeedbackQuality:
        quality = review_service.feedback_quality(role=principal.role)
        metrics.feedback_sample_size.set(quality.binary_label_count)
        return quality

    @app.post(
        "/v2/feedback/exports",
        response_model=FeedbackExport,
        tags=["v2 additions"],
    )
    def create_feedback_export(
        principal: PrincipalDependency,
        idempotency_key: IdempotencyHeader = None,
    ) -> FeedbackExport:
        return review_service.export_feedback(
            actor=principal.actor,
            role=principal.role,
            idempotency_key=idempotency_key or "",
        )

    @app.get(
        "/v2/feedback/exports/{export_id}",
        response_model=FeedbackExport,
        tags=["v2 additions"],
    )
    def get_feedback_export(
        export_id: UUID,
        principal: PrincipalDependency,
    ) -> FeedbackExport:
        return review_service.get_export(export_id, role=principal.role)

    @app.get(
        "/v2/monitoring/drift",
        response_model=DriftReport,
        tags=["v2 additions"],
    )
    def monitoring_drift(principal: PrincipalDependency) -> DriftReport:
        _ = principal
        report = monitoring_service.current_report()
        for status in DriftStatus:
            metrics.drift_status.labels(status=status.value).set(
                1 if status == report.status else 0
            )
        metrics.drift_window_size.set(report.sample_count)
        return report

    @app.get(
        "/v2/audit/verify",
        response_model=AuditVerification,
        tags=["v2 additions"],
    )
    def verify_audit(_principal: PrincipalDependency) -> AuditVerification:
        result = db.verify_audit_chain()
        metrics.audit_chain_valid.set(1 if result.valid else 0)
        return result

    @app.get("/v2/releases/current", tags=["v2 additions"])
    def current_release(_principal: PrincipalDependency) -> dict[str, object]:
        if bundle is None:
            return {
                "available": False,
                "reason": degraded_reason,
                "database_schema_revision": db.schema_revision(),
            }
        return {
            "available": True,
            "release": bundle.manifest["release"],
            "bundle_schema_version": bundle.manifest["bundle_schema_version"],
            "manifest_checksum": bundle.manifest["manifest_checksum"],
            "signature": bundle.manifest.get("signature"),
            "code_version": bundle.manifest.get("code_version"),
            "monitoring_baseline": bundle.manifest.get("monitoring_baseline"),
            "release_evidence": bundle.release_evidence(),
            "database_schema_revision": db.schema_revision(),
            "image_digest": os.getenv("FEEDGUARD_IMAGE_DIGEST"),
        }

    @app.get("/health/live")
    def live() -> dict[str, str]:
        return {"status": "live"}

    @app.get("/health/ready")
    def ready() -> dict[str, object]:
        audit = db.verify_audit_chain()
        metrics.audit_chain_valid.set(1 if audit.valid else 0)
        return {
            "status": "ready",
            "mode": "FULL" if bundle else "DEGRADED_RULES_ONLY",
            "model_available": bundle is not None,
            "artifact_incompatible": degraded_reason is not None,
            "reason": degraded_reason,
            "sqlite": db.sqlite_settings(),
            "schema_revision": db.schema_revision(),
            "audit_chain_valid": audit.valid,
        }

    @app.get("/metrics")
    def prometheus_metrics() -> Response:
        return Response(content=metrics.render(), media_type="text/plain; version=0.0.4")

    return app


app = create_app()
