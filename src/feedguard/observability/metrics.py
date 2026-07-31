from __future__ import annotations

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest


class Metrics:
    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        self.scan_requests = Counter(
            "feedguard_scan_requests_total",
            "Scan requests by outcome",
            ["outcome"],
            registry=self.registry,
        )
        self.scan_latency = Histogram(
            "feedguard_scan_latency_seconds",
            "Synchronous scan latency",
            registry=self.registry,
        )
        self.patch_operations = Counter(
            "feedguard_patch_operations_total",
            "Patch operations by action and outcome",
            ["action", "outcome"],
            registry=self.registry,
        )
        self.policy_denials = Counter(
            "feedguard_policy_denials_total",
            "Denied policy operations",
            ["code"],
            registry=self.registry,
        )
        self.verifications = Counter(
            "feedguard_post_apply_verifications_total",
            "Post-apply verification outcomes",
            ["outcome"],
            registry=self.registry,
        )
        self.revision_conflicts = Counter(
            "feedguard_revision_conflicts_total",
            "Optimistic-lock conflicts",
            registry=self.registry,
        )
        self.model_available = Gauge(
            "feedguard_model_available",
            "Whether the production matcher bundle is available",
            registry=self.registry,
        )
        self.artifact_incompatible = Gauge(
            "feedguard_artifact_incompatible",
            "Whether artifact validation forced rules-only mode",
            registry=self.registry,
        )
        self.match_scores = Histogram(
            "feedguard_match_score",
            "Calibrated match score distribution",
            buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 0.75, 0.9, 0.95, 1.0),
            registry=self.registry,
        )
        self.match_decisions = Counter(
            "feedguard_match_decisions_total",
            "Matcher decisions",
            ["decision"],
            registry=self.registry,
        )
        self.review_tasks = Counter(
            "feedguard_review_tasks_total",
            "Review tasks created",
            registry=self.registry,
        )
        self.review_decisions = Counter(
            "feedguard_review_decisions_total",
            "Latest human review submissions by label",
            ["label"],
            registry=self.registry,
        )
        self.review_unsure = Counter(
            "feedguard_review_unsure_total",
            "Human review submissions marked unsure",
            registry=self.registry,
        )
        self.review_queue_age = Histogram(
            "feedguard_review_queue_age_seconds",
            "Age of a review task when a decision is submitted",
            buckets=(60, 300, 900, 3600, 14400, 86400, 604800),
            registry=self.registry,
        )
        self.review_decision_latency = Histogram(
            "feedguard_review_decision_latency_seconds",
            "Time from review task creation to latest human decision",
            buckets=(60, 300, 900, 3600, 14400, 86400, 604800),
            registry=self.registry,
        )
        self.model_disagreements = Counter(
            "feedguard_model_disagreements_total",
            "Champion/challenger decision disagreements",
            registry=self.registry,
        )
        self.challenger_events = Counter(
            "feedguard_challenger_events_total",
            "Challenger fallback or error events",
            ["outcome"],
            registry=self.registry,
        )
        self.drift_status = Gauge(
            "feedguard_drift_status",
            "Current drift status as a one-hot gauge",
            ["status"],
            registry=self.registry,
        )
        self.drift_window_size = Gauge(
            "feedguard_drift_window_size",
            "Number of observations in the current local drift window",
            registry=self.registry,
        )
        self.feedback_sample_size = Gauge(
            "feedguard_feedback_quality_sample_size",
            "Number of latest binary human feedback labels",
            registry=self.registry,
        )
        self.audit_chain_valid = Gauge(
            "feedguard_audit_chain_valid",
            "Whether the persisted audit hash chain verifies",
            registry=self.registry,
        )
        self.backup_age = Gauge(
            "feedguard_backup_age_seconds",
            "Age of the newest verified database backup",
            registry=self.registry,
        )
        self.migration_version = Gauge(
            "feedguard_migration_version_info",
            "Current database migration version",
            ["version"],
            registry=self.registry,
        )
        self.ui_auth_denials = Counter(
            "feedguard_ui_auth_denials_total",
            "Rejected UI login attempts",
            registry=self.registry,
        )
        self.ui_csrf_denials = Counter(
            "feedguard_ui_csrf_denials_total",
            "Rejected UI mutations due to CSRF validation",
            registry=self.registry,
        )

    def render(self) -> bytes:
        return generate_latest(self.registry)
