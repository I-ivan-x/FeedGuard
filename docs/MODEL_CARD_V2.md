# FeedGuard v2 Model Card

## Final production decision

FeedGuard v2 keeps `e1-tfidf-lr-v1` as the only online champion. The FP32 ONNX
Cross-Encoder is retained as `offline_shadow`; the INT8 variant is rejected.

This is a gate-driven decision, not a failure hidden behind a simpler model:

- FP32 ONNX matched the PyTorch reference with maximum absolute error `4.62e-7`.
- FP32 top-2 cascade candidate PR-AUC was `0.522`, with P@10 `0.70` and R@10 `0.318`.
- No frozen threshold met both queue precision and matched-query recall requirements.
- An isolated 200-pair batch benchmark measured FP32 p95 `6.88s`, above the `5s` gate; the
  full 1,112-pair candidate workload implied an even larger `16.24s` per 100-query scan.
- INT8 reduced the model from about 91 MB to 23 MB, but top-20 set agreement was only `0.90`
  against the frozen `0.98` requirement.

The online E1 path therefore retains the v1 latency, safety, and calibration evidence. The
challenger remains queryable through MLflow and reproducible offline, but is not baked into the
service image or called during scans.

## Intended use

The production matcher ranks catalog pairs for human review. A score is not duplicate truth and
never causes automatic merge, delete, or product mutation.

The offline challenger is intended for:

- replay experiments;
- disagreement and uncertainty research;
- demonstrating PyTorch-to-ONNX parity and quantization gates;
- future human-feedback evaluation without changing the v2 production decision.

## Experiments

| Run | Result |
|---|---|
| V2-E0 v1 champion replay | Production baseline retained |
| V2-E1 FP32 ONNX cascade | Offline shadow; latency and queue gates failed |
| V2-E2 INT8 ONNX cascade | Rejected; rank and queue gates failed |
| V2-A1 no challenger | Confirms E1 production fallback |

Exact run IDs and metrics are recorded in `reports/v2-cascade-evaluation.json`.

The local MLflow registered model is `FeedGuardEntityMatcher`. Alias `champion` points to
`e1-tfidf-lr-v1` (version 1, `online_cpu`) and alias `candidate` points to
`e3-cross-encoder-onnx-fp32-v2` (version 2, `offline_shadow`). Registry aliases record the offline
decision only; the service uses the immutable signed bundle and does not query MLflow at runtime.

## Limits

- The cascade candidate experiment evaluates only E1 top-2 pairs and is not directly comparable
  to the full top-20 candidate prevalence without that qualification.
- Full cascade seen/unseen scoring was stopped after the online latency gate failed. Existing
  fixed E3 component results are retained as component evidence; they are not relabeled as
  cascade results.
- Calibration profiles remain hypothetical sensitivity analyses.
- The WDC benchmark is not human-adjudicated merchant traffic.
- Reviewer decisions are local human evidence with a minimum-sample gate; they are not silently
  substituted for WDC labels or used for automatic retraining.
