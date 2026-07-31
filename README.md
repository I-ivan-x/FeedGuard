# FeedGuard

FeedGuard v1 is a small, complete ML Systems / MLOps reference project for product-feed quality.
It compares a batch of English product offers with a frozen catalog, produces calibrated
duplicate-review candidates, diagnoses deterministic field problems, and applies only one
strictly controlled repair: filling a missing `brand` from an exact internal master record.

It never automatically merges, deletes, changes GTIN, price, or availability, and it has no real
merchant-account integration.

## What the project demonstrates

- **Model capability:** WDC Products labels, fixed B0 blocking, E0/E1/E2/E3 experiments,
  hard-negative and unseen evaluation, calibration, and abstention.
- **Experiment capability:** fixed splits and hashes, MLflow SQLite tracking, an ablation,
  group/paired bootstrap intervals, failure-run retention, and model/data cards.
- **System capability:** Scan → Finding → Proposal → Approval → Apply → Verify / Rollback with
  persistent revisions and audit evidence.
- **Deployment capability:** pinned CPU-only Linux image, non-root user, local volume, health
  checks, Compose, CI, promote, smoke, and immutable-tag rollback.
- **Reliability:** fail-closed policy, static development RBAC, idempotency, optimistic locking,
  short SQLite transactions, append-only triggers, post-apply verification, and fault injection.

## Architecture

```text
ProductInput batch (<=100)             read-only Catalog Snapshot
          |                                      |
          v                                      v
deterministic validators --> B0 char 3-5 TF-IDF exact cosine top-20
          |                                      |
          +----------------> calibrated E1 matcher
                                         |
                              human review finding only

missing brand + exact MasterRecord
          |
          v
proposal -> operator approval -> transactional apply -> re-read/verify
                                                    |
                                       failure -> compensation rollback
```

SQLite is a single-instance runtime invariant: one Uvicorn worker, WAL, 5-second busy timeout,
short transactions, and a Docker local volume. SMB, NFS, OneDrive, and other network/sync
filesystems are unsupported.

## Quick start

Use the existing environment:

```powershell
conda activate pytorch_env
python -m pip install -e . --no-deps
python -m pytest -q
python -m uvicorn feedguard.api.app:app --host 127.0.0.1 --port 8000 --workers 1
```

Open <http://127.0.0.1:8000/docs>. Development keys are `dev-operator-key` and
`dev-admin-key`; change them through environment variables before sharing the service.

Scan the demo fixture:

```powershell
$headers = @{"X-API-Key" = "dev-operator-key"}
$products = Get-Content -Raw data/fixtures/demo_products.json | ConvertFrom-Json
$body = @{products = $products; dry_run = $true} | ConvertTo-Json -Depth 10
$scan = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/v1/scans `
  -Headers $headers -ContentType application/json -Body $body
$scan
```

Approval and apply require separate calls. Apply also requires a unique `Idempotency-Key`.
All responses include a request ID; matching responses include blocking, matcher, threshold, and
calibration-profile versions.

## Reproduce the ML pipeline

```powershell
python scripts/download_data.py
python scripts/prepare_data.py
python scripts/train.py --models e0,e1,e2
python scripts/train_cross_encoder.py --epochs 1 --micro-batch 4 --gradient-accumulation 8
python scripts/ablate.py
python scripts/bootstrap_ci.py
python scripts/evaluate.py
python scripts/promote.py
python scripts/export_mlflow_runs.py
```

Raw and derived WDC rows are intentionally ignored by Git. Downloads are fixed by URL and
SHA-256. The downloaded official files contain four offer IDs shared by medium validation and
the fully-seen test variant; the raw file is retained, while seen diagnostic metrics use a
leakage-safe derivative. Primary claims use the clean 100%-unseen test.

View experiments:

```powershell
mlflow ui --backend-store-uri sqlite:///mlflow.db --port 5000
```

Production selects E1 because it is the only learned matcher satisfying the independent review
queue gate. E2 and E3 improve unseen pair PR-AUC but fail that gate, so complexity does not
override safety. See [Model Card](docs/MODEL_CARD.md) and
[Evaluation Report](docs/EVALUATION_REPORT.md).

Reviewable experiment and release evidence is exported under `reports/`, including MLflow run
IDs, calibration and queue-tradeoff charts, error cases, coverage, performance, container smoke,
and immutable-image rollback smoke.

## Performance evidence

On the development CPU, a synthetic scalability fixture with Catalog=5,000, batch=100,
concurrency=1, three warmups and 30 measured full-service scans produced:

- p50: 1.99 seconds
- p95: 2.10 seconds
- maximum: 2.12 seconds

The fixture supports a latency claim only, not an ML quality claim. Exact output is in
`reports/performance.json`.

## Container deployment

```powershell
docker compose build
docker compose up -d
docker compose ps
Invoke-RestMethod http://127.0.0.1:8000/health/ready
```

The image is CPU-only and does not include MLflow, PyTorch, CUDA, training data, or training
scripts. The artifact bundle is baked into the image and fully validated at startup. If any
checksum, dependency, schema, profile, or threshold is incompatible, readiness remains
observable but reports `DEGRADED_RULES_ONLY`; model findings are suppressed while deterministic
rules continue.

Container data lives in the named local volume `feedguard-data`. Scale must remain one replica
and Uvicorn must remain one worker. This is a local Linux-container reference deployment, not a
public cloud or multi-instance production architecture.

## Tests and release gates

```powershell
python -m ruff check src tests scripts
python -m ruff format --check src tests scripts
python -m mypy src
python -m pytest --cov=feedguard --cov-report=term-missing
python scripts/benchmark_service.py
```

Tests cover 12 golden scenarios, API contracts, unknown fields, dangerous-field denial,
unapproved and stale writes, duplicate idempotency keys, concurrent applies, post-apply
verification and compensation, matcher timeout, artifact/schema/dependency incompatibilities,
SQLite busy and transaction failures, SQLite pragmas, and direct illegal UPDATE/DELETE against
the audit table.

## Important limits

- English and the declared v1 schema only.
- One writable field (`brand`) and only exact `source_product_id` master evidence.
- Duplicate scores are ranking evidence for humans, not automatic decisions.
- Calibration profiles are hypothetical 1%/5%/10% sensitivity scenarios, not observed traffic.
- The demo catalog and rule-anomaly fixtures are synthetic.
- Audit is application-enforced append-only via SQLite triggers, not cryptographic/WORM storage.
- No OAuth, web UI, external merchant writes, online catalog updates, drift claims, or canary.

See [Data Card](docs/DATA_CARD.md), [ADR-001](docs/adr/ADR-001-product-matching-over-router.md),
[Environment](ENVIRONMENT.md), and [Release Checklist](docs/RELEASE_CHECKLIST.md).

The scoped final-version roadmap is documented in [FeedGuard v2 Task Plan](TASK_PLAN_V2.md).
