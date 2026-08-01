# FeedGuard v2 Limitations

FeedGuard v2 is the final scoped version of this project. The items below document boundaries;
they are not a future-version backlog.

## Product and data

- English product fields and the declared schema only.
- One frozen catalog snapshot per release; no runtime catalog update.
- WDC benchmark labels, synthetic fixtures, and human review feedback have different meanings.
- No real merchant account, external write, business-impact measurement, or live traffic sample.
- Duplicate evidence never triggers merge or delete.
- Only missing `brand` may be repaired, and only from an exact internal master record.

## Model and monitoring

- E1 remains the online champion; FP32 Cross-Encoder is offline shadow because it failed frozen
  latency and queue gates.
- INT8 is rejected because ranking agreement failed its frozen tolerance.
- Calibration profiles are hypothetical prevalence sensitivity analyses.
- Human feedback is too small in the demo to support a stable quality estimate.
- Monitoring compares local windows with a frozen baseline. Synthetic drift is a detector test,
  not an observation about deployed traffic.
- No online learning, automatic retraining, automatic model promotion, or runtime MLflow lookup.

## Security and reliability

- Authentication uses static local keys and a signed session cookie; there is no OAuth, SSO,
  multi-tenancy, account recovery, or centralized secret manager.
- The audit hash chain detects changes within the SQLite history. It is not WORM storage,
  third-party notarization, or protection against an administrator replacing both the database
  and trusted evidence.
- The signing private key is locally managed. Public-key distribution and workstation security
  remain operator responsibilities.
- Remaining container findings without an available upstream fix are recorded in
  `reports/v2-container-security-summary.json`.

## Deployment

- Exactly one FastAPI worker and one SQLite writer.
- Local disk or Docker local volume only; SMB, NFS, OneDrive, and similar synchronized storage
  are unsupported.
- No PostgreSQL, queue, distributed lock, horizontal scaling, Kubernetes, or public ingress
  design.
- Prometheus and Grafana are optional local demonstrations, not a managed alerting service.
- Rollback requires a database snapshot whose Alembic revision matches the selected image.

The project is deliberately closed at this boundary so its evidence remains coherent and
maintainable.
