# FeedGuard v2 API and UI Guide

## Authentication

JSON endpoints use `X-API-Key`. Local defaults map to these roles:

| Key | Role |
|---|---|
| `dev-reviewer-key` | reviewer |
| `dev-operator-key` | operator |
| `dev-admin-key` | admin |

The UI exchanges the same key for a signed, HttpOnly, SameSite=Strict session. Every UI mutation
also requires a CSRF token. Set `FEEDGUARD_SECURE_COOKIES=1` behind HTTPS.

## Route matrix

| Route | Method | Minimum role | Purpose |
|---|---|---|---|
| `/v1/scans` | POST | reviewer | validate, match, create findings/tasks/proposals |
| `/v1/scans/{scan_id}` | GET | reviewer | retrieve immutable scan result |
| `/v1/patches/{id}/approve` | POST | operator | approve safe brand proposal |
| `/v1/patches/{id}/apply` | POST | operator | apply and verify approved proposal |
| `/v1/patches/{id}/rollback` | POST | admin | revision-checked manual rollback |
| `/v1/model` | GET | public | active bundle and threshold metadata |
| `/v2/reviews` | GET | reviewer | paginated/filterable review queue |
| `/v2/reviews/{id}` | GET | reviewer | pair evidence |
| `/v2/reviews/{id}/decisions` | GET/POST | reviewer | history or append decision |
| `/v2/feedback/quality` | GET | reviewer | sample-gated local quality summary |
| `/v2/feedback/exports` | POST | admin | create lineage/checksum export |
| `/v2/feedback/exports/{id}` | GET | admin | retrieve export metadata |
| `/v2/monitoring/drift` | GET | reviewer | current local-window drift report |
| `/v2/audit/verify` | GET | reviewer | chain validity and first break |
| `/v2/releases/current` | GET | reviewer | signature, source, schema and image evidence |
| `/health/live`, `/health/ready` | GET | public | process and dependency readiness |
| `/metrics` | GET | public | Prometheus exposition |

The generated OpenAPI schema is in [`docs/openapi.json`](openapi.json).

Canonical path templates (including the path parameters) are:

```text
/v1/patches/{patch_id}/approve
/v1/patches/{patch_id}/apply
/v1/patches/{patch_id}/rollback
/v2/reviews/{review_task_id}
/v2/reviews/{review_task_id}/decisions
/v2/feedback/exports/{export_id}
```

## Scan example

```powershell
$headers = @{
  "X-API-Key" = "dev-reviewer-key"
  "X-Request-ID" = "demo-scan-001"
}
$products = Get-Content -Raw data/fixtures/demo_products.json | ConvertFrom-Json
$body = @{
  products = $products
  dry_run = $true
  calibration_profile = "match_prevalence_10pct_v1"
} | ConvertTo-Json -Depth 10
$scan = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/v1/scans `
  -Headers $headers -ContentType application/json -Body $body
```

Use the returned scan ID to list review tasks:

```powershell
$reviews = Invoke-RestMethod -Uri `
  "http://127.0.0.1:8000/v2/reviews?status=OPEN&limit=10&offset=0" `
  -Headers @{"X-API-Key" = "dev-reviewer-key"}
```

## Review decision example

```powershell
$decisionHeaders = @{
  "X-API-Key" = "dev-reviewer-key"
  "Idempotency-Key" = "demo-review-001"
}
$decision = @{
  label = "UNSURE"
  reason_code = "insufficient_evidence"
  note = "Model token differs; send to a domain reviewer."
} | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri `
  "http://127.0.0.1:8000/v2/reviews/$($reviews.items[0].review_task_id)/decisions" `
  -Headers $decisionHeaders -ContentType application/json -Body $decision
```

Reusing the same idempotency key returns the original decision. A correction uses a new key and
appends a superseding record.

## Safe patch sequence

1. Scan a product with missing brand and exact master evidence.
2. Approve its returned patch using an operator key, a reason body, and a unique idempotency key.
3. Apply using another unique key.
4. Verify the response is `VERIFIED` and contains post-apply evidence.
5. If manual rollback is required, use an admin key and a new key.

No endpoint exists for merge, delete, GTIN, price, or availability mutation.

## Errors and request IDs

Unknown top-level JSON fields are rejected with 422. Domain errors use:

```json
{
  "error": {
    "code": "policy_denied",
    "message": "operation is not allowed",
    "request_id": "client-or-generated-id",
    "details": {}
  }
}
```

Send `X-Request-ID` to correlate a request. The response echoes it. Audit-chain failure blocks
supported mutations with 503 while verification and other diagnostic reads remain available.

## UI

- `/ui/login`: exchange local key for session.
- `/ui/`: release, database, queue, feedback, and audit overview.
- `/ui/reviews`: budgeted deterministic queue.
- `/ui/reviews/{id}`: evidence and three-way decision.
- `/ui/patches`: approve/apply/rollback controls filtered by role.
- `/ui/monitoring`: drift and feedback sample gates.
- `/ui/releases`: signed artifact and rollback contract.
- `/ui/audit`: chain head, event count, and validity.
