# FeedGuard v2 Final Release Evidence

Release: `feedguard-v2.0.0`
Audit date: 2026-08-01
Scope: one local Linux container, one worker, one SQLite local volume

This is the human-readable handoff for the machine-readable index at
[`reports/v2-release-evidence.json`](../reports/v2-release-evidence.json). It maps every v2
Definition of Done item to current evidence and records the final model decision without
upgrading an offline result into a production claim.

## Final release identity

| Item | Value |
|---|---|
| image | `feedguard:v2.0.0` |
| image digest | `sha256:95522245308cd69b0ac8e5626bbd2cbaa3bd35cc5dfade92c208cf7884051340` |
| image size | `196,692,052` bytes |
| runtime user | `feedguard` / UID `999` |
| bundle schema | `2` |
| manifest checksum | `8e7193bab53cae0a98ce306744c75b037ff410045f4aed6976834731c51935b4` |
| signature | Ed25519, key `2055f60268ecb516` |
| signature file SHA-256 | `87bced1dcfd2ddeba8067e6d80d37eb416a00d07a3cb2a7d8e7edff00e18be40` |
| database head | Alembic `0003_audit` |
| source-tree hash | `aa0ecc579d023faf590c0e1ae7966ab718243fc4ad855f9cf03bd8636151e55a` |
| monitoring baseline | version `monitoring-baseline-wdc-blocking-queries-v2`, checksum `630c436dce93b6ad8fa89ef070a68327fbec224bcc1add6347237a7146301186` |

## DoD audit

| Requirement | Status | Authoritative evidence |
|---|---|---|
| v1 E1 replay remains within frozen tolerance | PASS | [`v2-mlflow-run-audit.json`](../reports/v2-mlflow-run-audit.json), [`v1-regression-baseline.json`](../reports/v1-regression-baseline.json) |
| FP32 parity and INT8 decision are explicit | PASS | [`v2-onnx-export.json`](../reports/v2-onnx-export.json), [`v2-cascade-evaluation.json`](../reports/v2-cascade-evaluation.json) |
| cascade is promoted or honestly shadow-only | PASS | [`MODEL_CARD_V2.md`](MODEL_CARD_V2.md), [`v2-mlflow-registry.json`](../reports/v2-mlflow-registry.json) |
| V2-E0/E1/E2/A1 have MLflow runs, hashes, params, metrics, artifacts | PASS | [`v2-mlflow-run-audit.json`](../reports/v2-mlflow-run-audit.json), local `mlflow.db` |
| hard-negative, seen/unseen, budget, CI, disagreement, latency, size are reported | PASS | [`EVALUATION_REPORT_V2.md`](EVALUATION_REPORT_V2.md), [`v2-cascade-evaluation.json`](../reports/v2-cascade-evaluation.json), v1 evaluation reports |
| no test/demo threshold tuning | PASS | MLflow tag `feedguard.threshold_selection=frozen_before_test_and_demo`; [`TASK_PLAN_V2.md`](../TASK_PLAN_V2.md) |
| production image excludes Torch/CUDA | PASS | [`v2-container-security-summary.json`](../reports/v2-container-security-summary.json), final image inspection |
| ReviewTask/Decision/Export schema, lineage, checksum, idempotency | PASS | [`v2-checkpoint-m2.json`](../reports/v2-checkpoint-m2.json), review integration tests |
| duplicate/not-duplicate/unsure paths | PASS | [`v2-checkpoint-m2.json`](../reports/v2-checkpoint-m2.json), [`test_v2_review_workflow.py`](../tests/integration/test_v2_review_workflow.py) |
| duplicate decisions create no dangerous mutation | PASS | checkpoint M2 safety field; patch/invariant tests |
| reviewer/operator/admin API and UI boundaries | PASS | [`v2-checkpoint-b.json`](../reports/v2-checkpoint-b.json), UI E2E tests |
| core review and safe repair work without Swagger | PASS | [`DEMO.md`](DEMO.md), screenshots, [`v2-container-smoke.json`](../reports/v2-container-smoke.json) |
| feedback sample insufficiency is explicit | PASS | checkpoint M2/M4; [`v2-monitoring-gate.png`](../reports/screenshots/v2-monitoring-gate.png) |
| baseline/window/threshold/status versioned | PASS | [`v2-checkpoint-m4.json`](../reports/v2-checkpoint-m4.json), signed production baseline |
| no-drift, synthetic drift, small-window, baseline failure tests | PASS | checkpoint M4 monitoring test matrix |
| v1→v2 migration, restart, backup restore | PASS | [`v2-checkpoint-c.json`](../reports/v2-checkpoint-c.json), [`v2-rollback-smoke.json`](../reports/v2-rollback-smoke.json) |
| audit hash chain verifies and blocks mutation when broken | PASS | checkpoint C, safety tests, [`v2-audit-chain.png`](../reports/screenshots/v2-audit-chain.png) |
| artifact/checksum/schema/dependency/profile failures fail closed | PASS | checkpoint C fault injection; artifact contract tests |
| private key absent from Git/image/artifact/logs | PASS | checkpoint C, `.gitignore`, `.dockerignore`, final image inspection |
| apply approval/idempotency/lock/transaction/verify/rollback | PASS | patch integration and safety tests; container smoke |
| SQLite one-worker/WAL/local-volume contract | PASS | [`ARCHITECTURE.md`](ARCHITECTURE.md), readiness evidence, Compose config |
| full quality gate and coverage | PASS | final 83-test run, [`coverage-v2.json`](../reports/coverage-v2.json) |
| 5,000/100/1 scan p95 ≤ 5s | PASS | [`performance.json`](../reports/performance.json): p50 `2.46s`, p95 `2.63s`, max `2.73s` |
| Docker/Compose smoke, restart, rollback | PASS | [`v2-container-smoke.json`](../reports/v2-container-smoke.json), [`v2-rollback-smoke.json`](../reports/v2-rollback-smoke.json) |
| optional Prometheus/Grafana profile and core independence | PASS | [`v2-observability-smoke.json`](../reports/v2-observability-smoke.json) |
| SBOM, dependency audit, release evidence, digest/source/schema queryability | PASS | [`sbom-service.cdx.json`](../reports/sbom-service.cdx.json), [`dependency-audit.json`](../reports/dependency-audit.json), release index |
| documentation agrees with implementation and limits | PASS | README, v2 cards/reports, [`API_GUIDE.md`](API_GUIDE.md), runbook, threat model, limitations |
| no unsupported readiness/merge/live-drift wording | PASS | final doc review and claims sections in cards/README |
| immutable `v2.0.0` tag and clean tree | PASS | final audit command below; tag `v2.0.0` points to the release commit |

## Final commands

```powershell
$py = 'C:\Users\LEGION\.conda\envs\pytorch_env\python.exe'
& $py scripts/sign_release.py verify --manifest artifacts/production/manifest.json `
  --public-registry configs/trusted_public_keys.json
& $py -m ruff check src tests scripts migrations
& $py -m ruff format --check src tests scripts migrations
& $py -m mypy src
& $py -m pytest --cov=feedguard --cov-report=term-missing --cov-fail-under=80
docker compose config --quiet
docker compose --profile observability config --quiet
```

After these commands pass, create the immutable tag only once and confirm `git status --short` is
empty. The final release intentionally has no v3 backlog; boundaries are documented in
[`LIMITATIONS.md`](LIMITATIONS.md).
