# FeedGuard v2 Data Card

## Scope

FeedGuard v2 retains the frozen v1 WDC Products benchmark and adds two operational evidence
sources: authored local fixtures and append-only reviewer decisions. These sources have different
semantics and are never merged into one undifferentiated “ground truth” dataset.

## Source classes

| Source | Label source | Purpose | May train the released model directly? |
|---|---|---|---|
| WDC Products 80% corner-cases | `WDC_BENCHMARK` | matcher training, validation, seen/unseen and hard-negative evaluation | Yes, through the frozen experiment pipeline |
| Local product/master fixtures | `SYNTHETIC_FIXTURE` | CI, API/UI demo, deterministic field and safety tests | No |
| ReviewDecision records | `HUMAN_REVIEW` | local review workflow, quality sample gating, offline export | No; export requires a new experiment and promotion |
| Synthetic drift windows | `SYNTHETIC_MONITORING_TEST` | prove detector response and fail-closed behavior | No |

## Frozen benchmark

The benchmark inputs, hashes, split policy, leakage-safe seen diagnostic, custom 500-anchor
catalog experiment, and redistribution limits are unchanged from the
[v1 data card](DATA_CARD.md). Primary quality claims continue to use the official 100%-unseen
pair split. The custom candidate experiment contains 500 catalog anchors, 556 queries, and 11,120
frozen B0 candidate pairs.

FeedGuard does not redistribute full raw or derived WDC rows. `scripts/download_data.py` records
the fixed source URLs and SHA-256 hashes; `data/manifest.json` records row counts, split lineage,
candidate hashes, and the four-offer seen-test overlap handled by the leakage-safe derivative.

## Challenger inputs

V2-E1 and V2-E2 reuse the same frozen candidate IDs. The challenger reranks at most the top two
E1 candidates per query, yielding 1,112 candidate pairs. This top-2 population has a different
class prevalence from the full top-20 population; its PR-AUC is reported only as bounded-cascade
evidence.

The Cross-Encoder revision, tokenizer files, checkpoint checksum, ONNX artifacts, and parity
inputs are fixed in `reports/v2-onnx-export.json`. No test split or UI demonstration result was
used to retune thresholds.

## Human feedback contract

Each review task stores immutable query/catalog evidence, champion/challenger versions and scores,
calibration profile, priority reasons, scan ID, and creation time. Each decision stores:

- `DUPLICATE`, `NOT_DUPLICATE`, or `UNSURE`;
- actor, reason code, bounded note, and `HUMAN_REVIEW` source;
- append time and optional superseded-decision ID;
- idempotency behavior at the write boundary.

Corrections append a superseding decision; they do not update the original row. `UNSURE` is
excluded from binary quality metrics. Fewer than 50 binary decisions yields
`INSUFFICIENT_DATA`, so the demo cannot produce a stable quality claim from a handful of labels.

`FeedbackExport` contains only a versioned local artifact name, included decision IDs and
lineage, source model/data/catalog versions, creation time, and SHA-256 checksum. An export is an
offline candidate dataset, not an automatically accepted training set.

## Monitoring data

Promotion generates a signed, versioned baseline with feature, missingness, candidate, score, and
behavior distributions. Local windows store their own version and checksum. Windows below 100
samples return `INSUFFICIENT_DATA`; no-drift and synthetic-drift fixtures validate detector
behavior but are not evidence of merchant traffic.

## Privacy and retention

The checked-in fixtures contain authored product data and no customer account. The project has no
external merchant connector. Local review notes are bounded to 1,000 characters but should still
be treated as operator-entered data; deployments are responsible for access, backup retention,
and deletion policies outside this reference implementation.

## Known limitations

- WDC labels are identifier-cluster-derived and have reported noise; they are not merchant
  adjudications.
- The custom catalog and feedback samples are small.
- English fields and a narrow schema dominate the benchmark and runtime contract.
- Static local users do not provide independent annotator agreement.
- Feedback export integrity is checksum-based; it is not encrypted or externally notarized.
