# FeedGuard v2 Architecture

## Runtime boundary

FeedGuard is one FastAPI process with one Uvicorn worker and one local SQLite database. The
server-rendered UI, JSON API, model loader, review workflow, monitoring logic, and patch service
share that process. Prometheus and Grafana are an optional Compose profile and are never runtime
dependencies of the core service.

```text
Browser / API client
        |
        v
FastAPI auth + session + CSRF
        |
        +---- ScanService ---- frozen Catalog/B0/E1 bundle
        |          |
        |          +--------- ReviewTask queue
        |
        +---- ReviewService -- append-only decisions/export
        |
        +---- PatchService --- approve/apply/verify/rollback
        |
        +---- MonitoringService -- signed baseline/local window
        |
        v
SQLite WAL -- Alembic 0003_audit -- AuditEvent SHA-256 chain
```

## Model and decision flow

1. Strict Pydantic validation accepts at most 100 products.
2. Deterministic validators create field findings.
3. B0 retrieves the frozen top 20 catalog candidates using char 3–5 gram TF-IDF.
4. E1 scores and calibrates all candidates.
5. The FP32 challenger exists as reproducible offline shadow evidence; it is not loaded into the
   production service image because it failed frozen gates.
6. Review priority uses transparent threshold proximity, model disagreement evidence,
   hard-negative signals, field conflicts, and age.
7. A reviewer label closes or supersedes a task but never mutates a product.

Artifact loading verifies file checksums, manifest checksum, schema, dependencies, calibration
profile, monitoring baseline reference, and Ed25519 signature. Incompatibility keeps
deterministic diagnosis available in `DEGRADED_RULES_ONLY` and suppresses model findings.

## Safe repair state machine

```text
PROPOSED -> APPROVED -> APPLIED -> VERIFIED
                           |
                           +-> VERIFICATION_FAILED -> ROLLED_BACK
```

Only `brand` is writable. A proposal requires exact `source_product_id` master evidence.
Approval and apply are separate operations. Apply uses an idempotency key, expected product
revision, a short transaction, an audit event, a re-read, and the same brand validator. Manual
rollback is admin-only and succeeds only if the current revision is the one produced by that
apply.

## Data model

| Entity | Role |
|---|---|
| `products`, `master_records` | writable feed state and exact read-only repair evidence |
| `scans`, `findings` | immutable diagnostic context and resolution linkage |
| `patches`, `approvals`, `patch_executions` | controlled repair state and idempotent execution |
| `review_tasks`, `review_decisions` | immutable pair evidence and append-only human labels |
| `feedback_exports` | versioned offline export metadata and checksum |
| `drift_windows` | versioned local monitoring results |
| `audit_events` | append-only event sequence, previous hash, and event hash |
| `alembic_version` | schema revision; v2 head is `0003_audit` |

SQLite uses WAL, `busy_timeout=5000`, one writer, and local-volume storage. ORM mutations verify
the existing audit chain; an invalid chain leaves reads and `/v2/audit/verify` available but
blocks supported writes.

## Routes

The JSON API retains `/v1` scan/patch/model compatibility and adds `/v2` review, feedback,
monitoring, audit, and release evidence. The UI mirrors the same services at `/ui/`,
`/ui/reviews`, `/ui/patches`, `/ui/monitoring`, `/ui/releases`, and `/ui/audit`. The exact route
and role matrix is in [API_GUIDE.md](API_GUIDE.md); the generated schema is
[`openapi.json`](openapi.json).

The v2 route boundary is:

```text
GET  /v2/reviews
GET  /v2/reviews/{review_task_id}
GET  /v2/reviews/{review_task_id}/decisions
POST /v2/reviews/{review_task_id}/decisions
GET  /v2/feedback/quality
POST /v2/feedback/exports
GET  /v2/feedback/exports/{export_id}
GET  /v2/monitoring/drift
GET  /v2/audit/verify
GET  /v2/releases/current
```

## Release and recovery

Promotion generates a signed bundle, monitoring baseline, release evidence, and immutable
manifest. The CPU-only image runs as UID 999 and exposes its digest and database revision through
`/v2/releases/current`.

Alembic upgrades create and verify a pre-migration backup. Backup metadata records SHA-256,
integrity result, schema revision, and row counts. Restore refuses to overwrite an existing
database. Application rollback uses a v2 snapshot at revision `0003_audit`; a v1 image requires
its own v1 snapshot.

## Design choices

- Server rendering avoids a second frontend build/runtime stack.
- Static local authentication fits the bounded demonstration while keeping role/CSRF/session
  tests concrete.
- Offline registry aliases make governance visible without runtime registry coupling.
- A rejected challenger is retained as evidence instead of weakening frozen gates.
- Single-instance SQLite preserves a complete recovery and concurrency story within the project
  budget.
