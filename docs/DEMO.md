# Five-minute v1 demo

1. Show `/v1/model` and `/health/ready`; identify the E1 matcher, B0 blocker, threshold profile,
   ruleset, and full-bundle startup validation.
2. POST `data/fixtures/demo_products.json` to `/v1/scans`.
3. Show the exact catalog match as `review_candidate` and an unrelated product as
   `insufficient_duplicate_evidence`; confirm no merge/delete proposal exists.
4. Show invalid GTIN, price, availability, unknown-attribute, and missing-brand findings.
5. Approve the Sony brand patch, apply it with an `Idempotency-Key`, and show `VERIFIED`,
   product revision 2, finding resolution, and audit evidence.
6. Repeat the same key and show `idempotent_replay=true` with no second revision.
7. Run the injected verification-failure test and show compensation rollback.
8. Run the audit UPDATE/DELETE test and artifact-corruption test.
9. Show `reports/performance.json`, MLflow E0–E4 runs, the failed first E3 attempt, and the
   successful E3 curve.
10. Show Compose persistence restart and immutable-tag rollback smoke evidence.
