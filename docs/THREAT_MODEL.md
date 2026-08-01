# FeedGuard v2 Threat Model

> Scope: the single-instance, locally deployed reference system. This is a bounded reliability
> model, not a claim of public-internet production readiness.

## Protected assets

- Product records, revisions, patch snapshots, review decisions, and feedback lineage.
- Audit history and its SHA-256 chain head.
- Model bundle, monitoring baseline, manifest, and Ed25519 release signature.
- SQLite pre-migration backups.
- The release signing private key.

## Trust boundaries

1. API/UI clients enter through API-key or signed-session authentication.
2. Business mutations enter one SQLite writer and must pass role, idempotency, revision, and
   audit-chain checks.
3. Model artifacts cross a file-system boundary and are accepted only after schema, checksum,
   dependency, profile, and—on schema v2—signature verification.
4. Migrations cross a schema boundary and require a verified SQLite backup first.
5. Reviewer feedback is human input, not WDC ground truth and not an automatic merge command.
6. Prometheus/Grafana scrape and visualize service metrics but are optional local components.
7. SBOM, dependency audit, container scan, image digest, and release evidence cross a build
   supply-chain boundary before an immutable release is accepted.

## Threats and controls

| Threat | Control | Residual limitation |
|---|---|---|
| Unauthorized patch or export | Role checks, CSRF for UI, API key, explicit destructive confirmation | Development keys are illustrative |
| Replay or duplicate write | Scoped idempotency keys and single-instance serialization | No distributed lock |
| Stale product write | Optimistic product revision check | One SQLite writer only |
| Audit history modification | UPDATE/DELETE triggers plus SHA-256 hash chain | A host administrator who replaces both DB and trusted evidence is outside scope |
| Audit chain already broken | Every ORM mutation verifies the existing chain and fails with 503; reads and verification remain available | Raw SQL is not a supported mutation path |
| Failed migration destroys state | SQLite online backup, checksum, integrity check, revision and row-count verification before migration | Operator must retain backup storage |
| Wrong-schema rollback | Restore metadata records Alembic revision; target must be new and explicitly selected | No automatic image orchestrator |
| Corrupt or substituted model | File checksums, manifest checksum, contract checks, Ed25519 schema-v2 signature | Trusted public-key registry must itself be distributed safely |
| Private signing-key disclosure | Private PEM lives under ignored `.secrets/`; only public raw key is committed; key is not copied into bundle | Local workstation security remains the operator's responsibility |
| Misleading drift/quality claim | Frozen baseline/window checksums, sample gates, explicit synthetic scope | Local windows are not claimed to be live production traffic |
| Vulnerable service dependency | Pinned service requirements, CycloneDX SBOM, pip-audit, container scan and explicit unfixed-findings report | Scanner databases and upstream base-image fixes change over time |
| Observability outage | Core service has no dependency on Prometheus/Grafana; profile smoke verifies separation | Metrics history and dashboards are local only |
| Misreported image/schema | Release endpoint exposes image digest, source hash, manifest checksum and Alembic revision; rollback uses matching snapshot metadata | Local image digest must be regenerated after a rebuild |

## Fail-closed boundaries

- Invalid audit chain blocks any ORM flush that would mutate data.
- Missing, unknown, malformed, or invalid schema-v2 signature rejects the model bundle.
- Backup checksum, integrity, revision, or row-count mismatch rejects restore.
- Restore refuses to overwrite an existing database.
- Samples below the quality/drift minimum return `INSUFFICIENT_DATA`.

Rules-only diagnosis remains available when model or drift evidence is unavailable. It never
authorizes duplicate merge/delete.

## Secret handling

- Never commit `.secrets/`, private PEM files, API keys, session secrets, or database snapshots.
- The committed `configs/trusted_public_keys.json` contains only Ed25519 public material.
- Do not print private key content; promotion receives only its path.
- Rotate by generating a new key ID, committing the new public key, signing a new immutable
  release, and retaining the old public key for verification of old evidence.
