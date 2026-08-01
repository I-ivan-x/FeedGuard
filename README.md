# FeedGuard

FeedGuard v2 is a small, complete ML Systems / MLOps reference project for product-feed quality.
It combines a reproducible product-matching experiment, a human review queue, a safe single-field
repair workflow, monitoring, database recovery, and signed immutable release evidence in one
single-instance service.

The system never automatically merges or deletes products. Its only writable product field is a
missing `brand`, and even that requires an exact internal master record, operator approval,
optimistic locking, transactional apply, post-apply verification, and audit evidence.

## What v2 demonstrates

- **Model capability:** a frozen E1 TF-IDF/structured champion, an FP32 ONNX Cross-Encoder
  challenger, parity and INT8 quantization tests, hard-negative/unseen slices, calibration,
  bootstrap intervals, and explicit abstention.
- **Experiment governance:** fixed data hashes and candidate IDs, MLflow runs and registry aliases,
  frozen promotion gates, and an honest `online champion + offline shadow` decision when the
  challenger fails latency or queue-quality gates.
- **System capability:** scan, review, superseding human decisions, lineage-preserving feedback
  export, safe patch approval/apply/verify/rollback, and deterministic drift/quality windows.
- **Deployment capability:** a signed CPU-only image, non-root runtime, Alembic migrations,
  verified SQLite backup/restore, optional Prometheus/Grafana, SBOM, dependency audit, and
  digest-addressed rollback evidence.
- **Reliability:** fail-closed artifact and audit checks, CSRF/session/RBAC boundaries,
  idempotency, optimistic locking, short SQLite transactions, SHA-256 audit chaining, fault
  injection, and schema-matched rollback snapshots.

## Architecture

```text
ProductInput batch (<=100)          frozen Catalog + B0 top-20 retrieval
          |                                      |
          +-------------------+------------------+
                              v
                    calibrated E1 champion
                              |
                bounded FP32 challenger evidence
                    (offline shadow only)
                              |
                 deterministic review priority
                              |
              ReviewTask -> append-only decisions
                              |
                 feedback export + quality/drift

missing brand + exact MasterRecord -> proposal -> approve -> apply -> verify
                                                               |
                                                       failure -> rollback

SQLite WAL + Alembic + verified backups + AuditEvent hash chain
signed artifact -> non-root CPU-only image -> optional observability profile
```

SQLite is a runtime invariant: one Uvicorn worker, WAL, a five-second busy timeout, short
transactions, and a local disk or Docker local volume. Network and synchronized filesystems are
unsupported.

## Quick start

Reuse the existing Conda environment:

```powershell
conda activate pytorch_env
python -m pip install -e . --no-deps
python -m feedguard.cli migrate --db-url sqlite:///data/feedguard.db
python -m feedguard.cli serve --host 127.0.0.1 --port 8000
```

Open <http://127.0.0.1:8000/ui/login>. Local demonstration keys are:

- reviewer: `dev-reviewer-key`
- operator: `dev-operator-key`
- admin: `dev-admin-key`

Change all keys and `FEEDGUARD_SESSION_SECRET` before sharing the service. Swagger remains
available at <http://127.0.0.1:8000/docs>, but the full review and safe-repair path is usable from
the server-rendered UI.

To scan the included fixture through the API:

```powershell
$headers = @{"X-API-Key" = "dev-operator-key"}
$products = Get-Content -Raw data/fixtures/demo_products.json | ConvertFrom-Json
$body = @{products = $products; dry_run = $true} | ConvertTo-Json -Depth 10
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/v1/scans `
  -Headers $headers -ContentType application/json -Body $body
```

Approval, apply, review decisions, feedback export, and rollback are separate authenticated
operations. Every mutation uses an `Idempotency-Key`; UI forms add CSRF protection.

## Final model decision

The production service retains `e1-tfidf-lr-v1` as its online champion. FP32 ONNX matches its
PyTorch reference within `4.62e-7` maximum absolute error, but its isolated top-2 p95 was
`6.88s`, above the frozen five-second gate, and no candidate threshold met the queue gate. INT8
reduced the artifact from about 91 MB to 23 MB but reached only `0.90` top-20 set agreement
against the required `0.98`.

The final, evidence-backed decision is therefore:

```text
E1 online champion + FP32 offline shadow; INT8 rejected
```

The candidate and champion are queryable in the local MLflow registry; the runtime image does
not contact MLflow or dynamically load a model.

## Reproduce experiments

```powershell
python scripts/download_data.py
python scripts/prepare_data.py
python scripts/train.py --models e0,e1,e2
python scripts/train_cross_encoder.py --epochs 1 --micro-batch 4 --gradient-accumulation 8
python scripts/export_onnx.py
python scripts/evaluate_cascade.py
python scripts/build_monitoring_baseline.py
python scripts/register_models.py
```

WDC raw and derived rows are intentionally ignored by Git. Downloads are fixed by URL and
SHA-256. WDC benchmark labels, authored synthetic fixtures, and local human-review feedback are
stored and reported as different sources.

## Container deployment

```powershell
docker compose up -d --build
docker compose ps
Invoke-RestMethod http://127.0.0.1:8000/health/ready
```

Optional local observability:

```powershell
docker compose --profile observability up -d
```

This starts pinned Prometheus and Grafana containers on ports `9090` and `3000`. The core service
does not depend on either one and remains healthy if they are stopped.

The v2 service image is `196,689,347` bytes, runs as UID `999`, and contains no Torch, CUDA,
MLflow, ONNX tooling, training Parquet, package installer, or private signing key. The verified
local image digest is recorded in `reports/v2-release-evidence.json`; rebuilds on another engine
may produce a different digest and must generate fresh release evidence.

## Verification

```powershell
python -m ruff check src tests scripts migrations
python -m ruff format --check src tests scripts migrations
python -m mypy src
python -m pytest --cov=feedguard --cov-report=term-missing --cov-fail-under=80
python scripts/benchmark_service.py
python scripts/sign_release.py verify `
  --manifest artifacts/production/manifest.json `
  --public-registry configs/trusted_public_keys.json
docker compose config --quiet
docker compose --profile observability config --quiet
```

The final local run passed 83 tests with 81.48% combined statement/branch coverage. The
Catalog=5,000, batch=100, concurrency=1 benchmark measured p50 `2.46s`, p95 `2.63s`, and
maximum `2.73s` against the `5s` gate.
Container, restart, backup/restore, v2 rollback, and a schema-matched v1 snapshot rollback were
also executed rather than documented only.

## Important limits

- English and the declared product schema only.
- Static local development keys and a signed local session; no OAuth, SSO, or multi-tenancy.
- One writable field (`brand`) backed only by exact `source_product_id` master evidence.
- Duplicate scores and reviewer labels are review evidence, not automatic truth or product
  mutations.
- Calibration profiles are sensitivity scenarios, not observed traffic prevalence.
- Drift reports compare a local window with a frozen baseline; synthetic drift tests prove
  response behavior only.
- Audit chaining detects changes inside the application database but is not external
  notarization or immutable storage.
- Single-instance local Linux-container deployment; no real merchant integration, distributed
  workers, online learning, or automatic promotion.

See the [architecture](docs/ARCHITECTURE.md), [API/UI guide](docs/API_GUIDE.md),
[v2 data card](docs/DATA_CARD_V2.md), [v2 model card](docs/MODEL_CARD_V2.md),
[v2 evaluation](docs/EVALUATION_REPORT_V2.md), [operations runbook](docs/OPERATIONS_RUNBOOK.md),
[threat model](docs/THREAT_MODEL.md), [release evidence](docs/RELEASE_EVIDENCE_V2.md), and
[limitations](docs/LIMITATIONS.md).

The original v1 evidence remains available in `docs/DATA_CARD.md`, `docs/MODEL_CARD.md`,
`docs/EVALUATION_REPORT.md`, `docs/RELEASE_CHECKLIST.md`, and `reports/`. v1 completed with 42
tests, 81.32% coverage, and a 2.10-second p95; v2 extends it without rewriting that history.
