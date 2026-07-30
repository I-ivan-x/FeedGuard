# Data layout

- `raw/`: official WDC archives and extracted JSONL gzip files; ignored by Git.
- `processed/`: deterministic Parquet materializations; ignored by Git.
- `artifacts/`: fitted blocking/model bundles; ignored by Git until promotion.
- `fixtures/`: small synthetic records used by CI and the demo.
- `manifest.json`: hashes, row counts, split lineage, profile definitions, and blocking metrics.

Run:

```powershell
python scripts/download_data.py
python scripts/prepare_data.py
```

The preparation command never re-splits official pair-wise train, validation, or test data.
The custom catalog/query experiment is reported separately from the official benchmark.
