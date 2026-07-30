# FeedGuard v1 Data Card

## Primary benchmark

FeedGuard uses the public WDC Products benchmark, 80% corner-cases, medium development
configuration. Pair-wise data trains and evaluates matchers. Multi-class data creates a custom
small catalog retrieval experiment. The official page describes 11,715 offers and 2,162 product
entities and states that offers are separated across train, validation, and test splits.

Source: <https://webdatacommons.org/largescaleproductcorpus/wdc-products/>

## Files used

- `80pair.zip`
- `80multi.zip`
- `val_pair.zip`
- `val_multi.zip`

Download URLs and SHA-256 digests are fixed in `scripts/download_data.py`. Raw archives,
extracted files, and full derived Parquet files are excluded from Git.

## Labels and known limitations

WDC labels originate from product-identifier clustering rather than exhaustive manual labeling.
The benchmark authors report an estimated label-noise rate around four percent in their sampled
manual evaluation. `is_hard_negative` is retained for pair-wise error analysis and `unseen` is
retained for multi-class analysis.

The WDC page offers the benchmark for public download but does not display an explicit
redistribution license on the download page. FeedGuard therefore does not redistribute raw or
derived benchmark rows. Users download the files directly from WDC.

## Split policy

- Official train, validation, seen-test, and 100%-unseen-test files are not re-split.
- The same offer must not occur across official pair-wise splits.
- Additional validation is used for custom blocking calibration and threshold slices.
- Those slices are assigned by cluster so one product entity cannot cross the boundary.
- Test results never select features, models, calibrators, or thresholds.

### Observed split anomaly

The downloaded files with the pinned hashes contain four offer IDs shared by medium validation
and the fully-seen test variant. Train has no overlap with validation or either test variant, and
the primary 100%-unseen test has no overlap with validation. FeedGuard retains the raw seen file
for provenance and creates `pair_test_seen_leakage_safe.parquet` by dropping every pair involving
those four offers. Main claims use the clean 100%-unseen test; seen results are explicitly
diagnostic and use the leakage-safe derivative. The exact IDs and row counts are recorded in
`data/manifest.json`.

## Custom blocking experiment

One deterministic training offer per cluster becomes a read-only catalog anchor. Additional
validation records are queries. Exact self matches are removed. Positive queries have a cluster
anchor in the catalog; negative queries do not. A fixed seed samples a 10%/90% reference stream.
This is a FeedGuard experiment built from WDC Products, not the WDC Block benchmark.

## Synthetic fixtures

Small electronics fixtures under `data/fixtures/` are authored for CI, API examples, field
validation, and patch safety tests. Their anomaly labels are synthetic and are never mixed with
or described as WDC ground truth.
