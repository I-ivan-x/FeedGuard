# Eight-to-ten-minute v2 final demo

The final demonstration uses the server-rendered console and does not require Swagger. Use the
immutable `feedguard:v2.0.0` image and the local fixture; the evidence is intentionally bounded to
one instance, one SQLite volume, and no external merchant side effect.

1. Start the service with `docker compose up -d`, open `/ui/login`, and sign in with the local
   reviewer key. Point out the signed, HttpOnly, SameSite session and fixed one-hour expiry.
2. Open `/ui/` and show `FULL` mode, `feedguard-v2.0.0`, champion, Catalog version, open review
   tasks, feedback sample size, SQLite WAL state, and audit count.
3. Open `/ui/reviews`. Explain that queue priority is deterministic and that the model score is a
   ranking signal—not a duplicate verdict.
4. Open a pair and show champion score, threshold/profile, offline challenger status, priority
   reasons, and immutable query/Catalog evidence snapshots.
5. Submit `DUPLICATE`, repeat the request with the same idempotency key, then append a
   `NOT_DUPLICATE` correction. Show the superseding history and confirm no merge/delete/catalog
   mutation was created.
6. Sign in as operator, open `/ui/patches`, approve an evidence-backed brand proposal, explicitly
   confirm the before/after values, then apply it. Show `VERIFIED`, revision checking, and the
   audit events.
7. Sign in as reviewer again and show that approval/apply controls are absent and server-side
   authorization still rejects a forged mutation.
8. Open `/ui/monitoring` and show the versioned WDC baseline, `INSUFFICIENT_DATA` sample gate, and
   explicit local-window scope instead of an unstable feedback or drift conclusion.
9. Open `/ui/releases` and explain why E1 remains champion, FP32 remains offline shadow, and INT8
   was rejected. Point out the Ed25519 key ID, manifest checksum, and Alembic revision.
10. Open `/ui/audit`; show the verified SHA-256 chain head and sequence. Explain that chain failure
    keeps diagnosis readable while all supported mutations fail closed.
11. In a terminal, show `/v2/releases/current`, `reports/v2-release-evidence.json`, and the
    `v2-container-smoke.json` / `v2-rollback-smoke.json` summaries. Finish by showing that the
    optional Prometheus/Grafana profile can stop without affecting `/health/ready`.

Reference screenshots:

- [Overview](../reports/screenshots/v2-overview.png)
- [Review evidence](../reports/screenshots/v2-review-detail.png)
- [Verified patch](../reports/screenshots/v2-patch-verified.png)
- [375 px mobile layout](../reports/screenshots/v2-overview-mobile.png)
- [Signed release evidence](../reports/screenshots/v2-release-evidence.png)
- [Monitoring sample gate](../reports/screenshots/v2-monitoring-gate.png)
- [Verified audit chain](../reports/screenshots/v2-audit-chain.png)

## Legacy v1 API demo

1. Show `/v1/model` and `/health/ready`; identify the E1 matcher, B0 blocker, threshold profile,
   ruleset, and full-bundle startup validation.
2. POST `data/fixtures/demo_products.json` to `/v1/scans`.
3. Show the exact catalog match as `review_candidate` and an unrelated product as
   `insufficient_duplicate_evidence`; confirm no merge/delete proposal exists.
4. Show invalid GTIN, price, availability, unknown-attribute, and missing-brand findings.
5. Approve the Sony brand patch, apply it with an `Idempotency-Key`, and show `VERIFIED`, product
   revision 2, finding resolution, and audit evidence.
6. Repeat the same key and show `idempotent_replay=true` with no second revision.
7. Run the injected verification-failure test and show compensation rollback.
8. Run the audit UPDATE/DELETE test and artifact-corruption test.
9. Show `reports/performance.json`, MLflow E0–E4 runs, the failed first E3 attempt, and the
   successful E3 curve.
10. Show Compose persistence restart and immutable-tag rollback smoke evidence.
