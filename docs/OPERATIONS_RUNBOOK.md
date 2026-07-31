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

## Recovery decision table

| Failure | Service mode | Operator action |
|---|---|---|
| Model checksum/signature invalid | Rules-only degraded mode | Restore a verified signed bundle |
| Drift baseline/window invalid | Diagnosis available; promotion blocked | Rebuild/verify monitoring evidence |
| Audit chain invalid | Read-only diagnostics; mutations blocked | Restore verified DB to a new target |
| Migration failure | Old DB plus verified pre-migration backup retained | Diagnose on a copy, then retry |
| Backup verification failure | No restore | Select another backup or recreate one |
