# FeedGuard v2 Operations Runbook

All commands below use the existing `pytorch_env`; runtime work does not require reinstalling
PyTorch or CUDA.

```powershell
$py = 'C:\Users\LEGION\.conda\envs\pytorch_env\python.exe'
```

## Start and inspect

```powershell
& $py -m feedguard.cli migrate --db-url sqlite:///data/feedguard.db
& $py -m feedguard.cli audit-verify --db-url sqlite:///data/feedguard.db
& $py -m feedguard.cli serve --host 127.0.0.1 --port 8000
```

Readiness reports the SQLite settings, Alembic revision, model mode, and audit-chain state.
`GET /v2/audit/verify` is authenticated but remains available when the chain is invalid.

For the verified container release:

```powershell
docker compose up -d
docker compose ps
Invoke-RestMethod http://127.0.0.1:8000/health/ready
Invoke-RestMethod http://127.0.0.1:8000/v2/releases/current `
  -Headers @{"X-API-Key" = "dev-admin-key"}
```

The expected schema head is `0003_audit`. One worker and the `feedguard-data` local volume are
mandatory runtime contracts.

## Runtime configuration

| Variable | Purpose |
|---|---|
| `FEEDGUARD_DB_URL` | SQLite URL; default container path is `/data/feedguard.db` |
| `FEEDGUARD_BUNDLE_PATH` | signed production bundle |
| `FEEDGUARD_TRUSTED_PUBLIC_KEYS` | Ed25519 public-key registry |
| `FEEDGUARD_REVIEWER_KEY`, `FEEDGUARD_OPERATOR_KEY`, `FEEDGUARD_ADMIN_KEY` | local role keys |
| `FEEDGUARD_SESSION_SECRET` | UI session signature secret |
| `FEEDGUARD_SECURE_COOKIES` | set to `1` only when served through HTTPS |
| `FEEDGUARD_BACKUP_DIR` | verified backup metadata/database directory |
| `FEEDGUARD_FEEDBACK_EXPORT_DIR` | local feedback export directory |
| `FEEDGUARD_MONITORING_BASELINE` | signed monitoring baseline path |
| `FEEDGUARD_IMAGE_DIGEST` | release evidence surfaced by the API/UI |
| `FEEDGUARD_IMAGE_REVISION` | Docker build label; set to the immutable release name |
| `FEEDGUARD_CONFIG_DIR` | versioned runtime configuration root |

Never use the checked-in development keys or session secret for a shared deployment.

## Migration procedure

1. Stop the single service writer.
2. Run `feedguard migrate`.
3. If the database is behind head, FeedGuard creates a SQLite online backup in the database's
   sibling `backups/` directory (or `FEEDGUARD_BACKUP_DIR`).
4. The backup is accepted only after SHA-256, `PRAGMA integrity_check`, schema revision, and
   per-table row counts verify.
5. Confirm `current == head`, restart, then compare product, patch, review, drift, and audit counts.

An unversioned legacy database is recognized as v1 when it has the core tables, or as pre-chain v2
when it has review/drift tables. Unrecognized schemas stop instead of being guessed.

## Manual backup and restore

```powershell
& $py -m feedguard.cli backup --db-url sqlite:///data/feedguard.db `
  --source data/feedguard.db --destination data/backups
& $py -m feedguard.cli backup-verify `
  --metadata data/backups/<name>.metadata.json
& $py -m feedguard.cli backup-restore `
  --metadata data/backups/<name>.metadata.json `
  --destination data/restore-check/feedguard.db
```

Restore always targets a new path. After verification, point a matching-schema image at that
database. A v1 image must use a v1 snapshot; never point it at a v2 database and call that rollback.

## Audit incident

1. Stop writes; do not edit the affected database.
2. Run `audit-verify` and record `first_invalid_sequence`, reason, event count, and last valid head.
3. Keep read-only diagnostic endpoints available.
4. Verify the newest backup and restore it to a new location.
5. Compare row counts and audit head; switch only after operator approval.

There is intentionally no “repair hash” command: rewriting history would hide the incident.

## Release signing

One-time local key generation:

```powershell
& $py scripts/sign_release.py generate `
  --private-key .secrets/release-v2-ed25519.pem `
  --public-registry configs/trusted_public_keys.json
```

Build and verify a signed bundle:

```powershell
& $py scripts/promote.py --output artifacts/production-v2 `
  --signing-key .secrets/release-v2-ed25519.pem
& $py scripts/sign_release.py verify `
  --manifest artifacts/production-v2/manifest.json `
  --public-registry configs/trusted_public_keys.json
```

The private path is ignored by Git and must never enter the image, artifact directory, or logs.
Schema-v2 bundles fail closed if the signature is missing, references an unknown key, or no longer
matches the manifest.

The final release can be inspected without the private key:

```powershell
& $py scripts/sign_release.py verify `
  --manifest artifacts/production/manifest.json `
  --public-registry configs/trusted_public_keys.json
Get-Content -Raw reports/v2-release-evidence.json
```

The release index records manifest/signature/source/baseline checksums, image digest, database
revision, rollback snapshot checksum, registry aliases, and linked smoke evidence.

## Observability profile

```powershell
docker compose --profile observability up -d
docker compose --profile observability ps
```

Prometheus is available at `127.0.0.1:9090`; Grafana is at `127.0.0.1:3000` with the provisioned
FeedGuard overview dashboard. Stop either or both containers and confirm `/health/ready` remains
healthy. They are optional consumers of `/metrics`, not service dependencies.

## Rollback

- **v2 application rollback:** stop the writer, verify a revision `0003_audit` backup, restore to
  a new target/volume, then start the exact v2 image digest against that target.
- **v1 snapshot rollback:** use the v1 image only with a v1 snapshot. Never point a v1 image at a
  migrated v2 database.
- Verify `/health/ready`, `/v2/audit/verify` (v2 only), row counts, and a known scan/patch before
  switching traffic.

Executed rollback evidence, including both exact image digests and the v2 backup checksum, is in
`reports/v2-rollback-smoke.json`.

## Recovery decision table

| Failure | Service mode | Operator action |
|---|---|---|
| Model checksum/signature invalid | Rules-only degraded mode | Restore a verified signed bundle |
| Drift baseline/window invalid | Diagnosis available; promotion blocked | Rebuild/verify monitoring evidence |
| Audit chain invalid | Read-only diagnostics; mutations blocked | Restore verified DB to a new target |
| Migration failure | Old DB plus verified pre-migration backup retained | Diagnose on a copy, then retry |
| Backup verification failure | No restore | Select another backup or recreate one |
| Prometheus/Grafana unavailable | Core service remains healthy | Restore profile independently |
| Container scan has unfixed upstream findings | Release decision remains evidence-based | Review `v2-container-security-summary.json`; rebuild when fixes exist |
