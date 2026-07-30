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

    def render(self) -> bytes:
        return generate_latest(self.registry)
