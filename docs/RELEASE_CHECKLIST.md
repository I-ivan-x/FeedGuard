# FeedGuard v1 Release Checklist

Completed on 2026-07-31. Machine-readable evidence is under `reports/`.

## Code and tests

- [x] Ruff check and format check pass.
- [x] Strict mypy passes.
- [x] Unit, integration, safety, and E2E tests pass: 42 passed.
- [x] Coverage threshold passes: 81.32% ≥ 75%.
- [x] 5,000/100 performance benchmark p95 is at most 5 seconds: 2.10 seconds.

## Data and model

- [x] WDC source hashes match `scripts/download_data.py`.
- [x] `data/manifest.json` hashes and split audit are current.
- [x] E0/E1/E2/E3 and E4 ablation runs exist in MLflow.
- [x] Production selection is based only on validation/calibration/threshold evidence.
- [x] Model and data cards match current artifacts.

## Artifact

- [x] `scripts/promote.py` completes.
- [x] Production manifest contains exactly one matcher and one blocking bundle.
- [x] Every file checksum and manifest checksum validates.
- [x] Runtime dependency, schema, profile, and threshold compatibility validates.
- [x] Corruption and component-incompatibility tests produce observable `DEGRADED_RULES_ONLY`.

## Container

- [x] Base image digest is pinned.
- [x] Image runs as non-root and is CPU-only.
- [x] Uvicorn has exactly one worker.
- [x] SQLite uses a Docker local volume, WAL, and busy timeout.
- [x] Health/readiness/model/metrics endpoints pass container smoke.
- [x] Container restart preserves scan/audit/patch state.
- [x] Previous immutable image tag is deployed and passes rollback smoke.

## Claims

- [x] README does not claim public-cloud production readiness.
- [x] Duplicate findings are described as human review only.
- [x] Synthetic fixtures and WDC labels are clearly separated.
- [x] Calibration profiles are described as sensitivity analyses.
- [x] Audit is called application-enforced append-only, not tamper-proof.
