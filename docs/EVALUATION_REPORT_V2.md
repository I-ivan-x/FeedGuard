# FeedGuard v2 Evaluation Report

## Protocol

V2-E0 replays the frozen E1 champion. V2-E1 and V2-E2 rerank at most the top two E1 candidates
per query. Calibration and threshold selection continue to use disjoint candidate slices.
The original WDC validation, fully-seen diagnostic, and 100%-unseen split remain unchanged.

## ONNX export

| Artifact | Size | Reference error | Decision |
|---|---:|---:|---|
| FP32 ONNX | 90,974,967 bytes | max `4.62e-7`, mean `7.25e-8` | Parity pass |
| INT8 ONNX | 23,027,076 bytes | top-20 set agreement `0.90` | Rejected |

The frozen INT8 gate requires `0.98` top-set agreement. No additional quantization tuning was
performed after this failure.

## Candidate cascade

The top-2 policy reduced 11,120 pairs to 1,112 reranked pairs across 556 queries.

| Model | Candidate PR-AUC | P@10 | R@10 | Frozen queue |
|---|---:|---:|---:|---|
| E1 v1 full candidate baseline | 0.424 | 0.50 | 0.192 | precision 1.0, recall 0.154 |
| FP32 top-2 cascade | 0.522 | 0.70 | 0.318 | no valid threshold |
| INT8 top-2 cascade | 0.517 | 0.70 | 0.318 | no valid threshold |

The top-2 population has a different prevalence from the full top-20 population, so its PR-AUC
is useful for the bounded cascade decision but is not presented as a direct full-candidate lift.

## Latency stop

An isolated 200-pair benchmark (top-2 for 100 queries) measured FP32 p50 `6.76s` and p95 `6.88s`,
with about 109 MB incremental RSS. The full 1,112-pair candidate workload took `90.27s`, implying
`16.24s` per 100 queries under its mixed-length workload. Both exceed the `5s` end-to-end gate.
INT8 p95 was `4.55s` with about 36 MB incremental RSS, but it had already failed the frozen rank
and queue gates.

The expensive full cascade seen/unseen run was stopped rather than spending more compute after
an independent release blocker was proven. The existing E3 component results remain:

- validation PR-AUC `0.425`;
- seen diagnostic PR-AUC `0.382`;
- unseen PR-AUC `0.422`;
- fixed confidence intervals and hard-negative metrics in the v1 E3 run.

These are explicitly component metrics, not full cascade metrics.

## Decision

The final mode is `E1 online champion + FP32 offline shadow`; INT8 is rejected. This gives v2 a
reproducible neural challenger, export parity, quantization evidence, and MLflow comparison
without weakening latency or review-queue policy.

## Final system gates

- Full suite: 83 passed; combined statement/branch coverage `81.48%` against an `80%` gate.
- Online E1 service: Catalog=5,000, batch=100, concurrency=1, 30 measured scans, p50 `2.46s`,
  p95 `2.63s`, maximum `2.73s`.
- Service dependency audit: 39 dependencies, 0 known vulnerabilities at audit time.
- Final container scan: 0 fixable critical/high findings; remaining unfixed upstream findings are
  disclosed in `reports/v2-container-security-summary.json`.
- Runtime image: 196,689,347 bytes, non-root UID 999, no Torch/CUDA/MLflow/ONNX runtime or
  training data.

These system results validate the bounded local reference deployment. They do not change the
offline model-quality interpretation above.
