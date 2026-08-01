# FeedGuard Project Guide

## Environment

- Use `C:\Users\LEGION\.conda\envs\pytorch_env\python.exe` or activate `pytorch_env`.
- Reuse the installed GPU PyTorch stack; do not reinstall or upgrade Torch/CUDA for routine work.
- Install the project with `python -m pip install -e . --no-deps`.
- The service image is intentionally CPU-only and must not contain Torch, CUDA, MLflow, ONNX,
  ONNX Runtime, training data, pip, setuptools, wheel, or a private signing key.

## Runtime invariants

- One FastAPI process, one Uvicorn worker, one SQLite writer.
- SQLite must use WAL, `busy_timeout=5000`, short transactions, and local disk/Docker local volume.
- Only `brand` is writable, and only with exact master evidence plus approval/apply/verify.
- Duplicate review decisions never create merge/delete or other product mutations.
- Artifact or audit-chain incompatibility must fail closed while preserving diagnostic reads.
- Production model decision is fixed: E1 online champion, FP32 challenger offline shadow, INT8
  rejected.

## Main commands

```powershell
python -m feedguard.cli migrate --db-url sqlite:///data/feedguard.db
python -m feedguard.cli serve --host 127.0.0.1 --port 8000
python -m pytest --cov=feedguard --cov-fail-under=80
python -m ruff check src tests scripts migrations
python -m ruff format --check src tests scripts migrations
python -m mypy src
docker compose config --quiet
docker compose --profile observability config --quiet
```

## Key paths

- API/runtime: `src/feedguard/api/app.py`
- UI routes/templates: `src/feedguard/web/`
- persistence/migrations: `src/feedguard/persistence/`, `migrations/`
- audit/signing: `src/feedguard/audit/`, `src/feedguard/security/`
- signed production bundle: `artifacts/production/`
- public release evidence: `reports/v2-release-evidence.json`
- operator docs: `docs/OPERATIONS_RUNBOOK.md`
- exact API and role matrix: `docs/API_GUIDE.md`

V2 API routes: `/v2/reviews`, `/v2/reviews/{review_task_id}`,
`/v2/reviews/{review_task_id}/decisions`, `/v2/feedback/quality`, `/v2/feedback/exports`,
`/v2/feedback/exports/{export_id}`, `/v2/monitoring/drift`, `/v2/audit/verify`, and
`/v2/releases/current`.

## Persistence additions

V2 adds `review_tasks`, `review_decisions`, `feedback_exports`, `drift_windows`, and chained
`audit_events` fields; Alembic head is `0003_audit`. The complete data model and state transitions
are in `docs/ARCHITECTURE.md`.

Private release keys stay under ignored `.secrets/`. Do not print, stage, copy into an artifact, or
place them in Docker build context.

Runtime variables are documented in `docs/OPERATIONS_RUNBOOK.md`; the supported names are
`FEEDGUARD_DB_URL`, `FEEDGUARD_BUNDLE_PATH`, `FEEDGUARD_TRUSTED_PUBLIC_KEYS`,
`FEEDGUARD_BACKUP_DIR`, `FEEDGUARD_FEEDBACK_EXPORT_DIR`, `FEEDGUARD_MONITORING_BASELINE`,
`FEEDGUARD_CONFIG_DIR`, `FEEDGUARD_IMAGE_DIGEST`, `FEEDGUARD_IMAGE_REVISION`,
`FEEDGUARD_REVIEWER_KEY`, `FEEDGUARD_OPERATOR_KEY`, `FEEDGUARD_ADMIN_KEY`,
`FEEDGUARD_SESSION_SECRET`, and `FEEDGUARD_SECURE_COOKIES`.
