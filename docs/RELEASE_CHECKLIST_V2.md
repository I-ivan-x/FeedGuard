# FeedGuard v2 Release Checklist

> Status: closed on 2026-08-01.

## Baseline and experiments

- [x] v1 regression manifest matches the frozen baseline.
- [x] V2-E0/E1/E2/A1 runs are queryable in MLflow.
- [x] ONNX FP32 parity and INT8 ranking agreement pass their frozen tolerances.
- [x] Cascade is promoted or explicitly retained as shadow-only by the fixed gates.
- [x] Hard-negative, seen/unseen, budget, CI, disagreement, latency, RSS and size are reported.

## Review and monitoring

- [x] Review queue, decision, superseding decision and export lineage tests pass.
- [x] Duplicate review creates no merge/delete mutation.
- [x] Reviewer/operator/admin API and UI authorization tests pass.
- [x] Drift baseline/window checksums and insufficient-data behavior pass.
- [x] Feedback quality is suppressed below the minimum sample count.

## Reliability

- [x] v1-to-v2 migration and migration idempotency pass on a database copy.
- [x] Pre-migration backup, verification and restore pass.
- [x] Audit hash chain verifies and injected tampering blocks mutation.
- [x] Ed25519 signature verifies; missing/unknown/corrupt signatures fail closed.
- [x] Private signing material is absent from Git, images, artifacts and logs.

## Deployment

- [x] Lint, format, strict mypy, tests and coverage gate pass.
- [x] CPU p95 is at most 5 seconds for Catalog=5,000 and batch=100.
- [x] CPU service image contains no Torch, CUDA, MLflow or training data.
- [x] Core Compose, optional observability profile, restart and rollback smoke pass.
- [x] SBOM, dependency audit and release evidence are generated.
- [x] v2.0.0 immutable tag and matching database rollback snapshot are verified.

## Claims

- [x] Documentation distinguishes WDC labels, synthetic fixtures and human feedback.
- [x] Challenger scores are described as review evidence, not duplicate truth.
- [x] Synthetic drift is not described as live production drift.
- [x] Audit chaining is not described as WORM or external notarization.
- [x] README does not claim public-cloud production readiness.
