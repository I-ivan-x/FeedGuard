# FeedGuard v2 Release Checklist

> Status: open until the final v2 audit.

## Baseline and experiments

- [ ] v1 regression manifest matches the frozen baseline.
- [ ] V2-E0/E1/E2/A1 runs are queryable in MLflow.
- [ ] ONNX FP32 parity and INT8 ranking agreement pass their frozen tolerances.
- [ ] Cascade is promoted or explicitly retained as shadow-only by the fixed gates.
- [ ] Hard-negative, seen/unseen, budget, CI, disagreement, latency, RSS and size are reported.

## Review and monitoring

- [ ] Review queue, decision, superseding decision and export lineage tests pass.
- [ ] Duplicate review creates no merge/delete mutation.
- [ ] Reviewer/operator/admin API and UI authorization tests pass.
- [ ] Drift baseline/window checksums and insufficient-data behavior pass.
- [ ] Feedback quality is suppressed below the minimum sample count.

## Reliability

- [ ] v1-to-v2 migration and migration idempotency pass on a database copy.
- [ ] Pre-migration backup, verification and restore pass.
- [ ] Audit hash chain verifies and injected tampering blocks mutation.
- [ ] Ed25519 signature verifies; missing/unknown/corrupt signatures fail closed.
- [ ] Private signing material is absent from Git, images, artifacts and logs.

## Deployment

- [ ] Lint, format, strict mypy, tests and coverage gate pass.
- [ ] CPU p95 is at most 5 seconds for Catalog=5,000 and batch=100.
- [ ] CPU service image contains no Torch, CUDA, MLflow or training data.
- [ ] Core Compose, optional observability profile, restart and rollback smoke pass.
- [ ] SBOM, dependency audit and release evidence are generated.
- [ ] v2.0.0 immutable tag and matching database rollback snapshot are verified.

## Claims

- [ ] Documentation distinguishes WDC labels, synthetic fixtures and human feedback.
- [ ] Challenger scores are described as review evidence, not duplicate truth.
- [ ] Synthetic drift is not described as live production drift.
- [ ] Audit chaining is not described as WORM or external notarization.
- [ ] README does not claim public-cloud production readiness.
