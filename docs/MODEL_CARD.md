# FeedGuard v1 Model Card

## Production decision

The production bundle uses `e1-tfidf-lr-v1`: character/word similarity and structured pair
features followed by Logistic Regression and profile-aware Platt calibration. It is the only
learned candidate that satisfied the independent candidate-queue gate:

- queue precision: 1.00
- matched-query recall: 0.154
- false alerts per 100 threshold queries: 0
- custom B0 Recall@20: 1.00

These figures come from a small custom catalog experiment and have wide confidence intervals.
They are evidence for a review-queue prototype, not a claim about production merchant traffic.

## Experiments

| Experiment | Candidate PR-AUC | 100% unseen pair PR-AUC | Queue gate |
|---|---:|---:|---|
| E0 rules | 0.265 | 0.298 | Fail |
| E1 TF-IDF/structured LR | 0.424 | 0.370 | Pass |
| E2 frozen MiniLM cosine + LR | 0.386 | 0.388 | Fail |
| E3 fine-tuned Cross-Encoder | 0.408 | 0.422 | Fail |
| E4 E1 without brand | 0.431 | 0.371 | Pass (ablation only) |

E2 improved unseen pair PR-AUC over E1 by a paired-bootstrap mean of 0.017
(95% CI 0.007–0.030), but did not satisfy the independent queue gate. E3 achieved the best
unseen pair PR-AUC but likewise failed the queue gate. Model complexity never overrides the
release policy.

## Intended use

Rank catalog candidates for human duplicate review after B0 blocking. A score below the
profile-specific review threshold means only `insufficient_duplicate_evidence`. No score can
trigger automatic merge, delete, or product mutation.

## Training and calibration

- WDC Products 80% corner-cases, medium pair-wise split.
- Official train/validation and 100%-unseen test are kept separate.
- Calibrator and review threshold use disjoint cluster-grouped slices of additional validation.
- Profiles represent sensitivity scenarios at 1%, 5%, and 10% match prevalence.
- E3 used a fixed MiniLM revision, 6,000 pairs, one epoch, FP16, micro-batch 4, and effective
  batch 32. Peak allocated VRAM was approximately 502 MB.

## Limitations

- WDC labels contain estimated noise and are not merchant adjudications.
- Calibration profiles are hypothetical sensitivity analyses.
- The catalog experiment is only 500 products; the shipped demo catalog is synthetic.
- English-only fields and a narrow schema are supported.
- The system is a single-instance reference deployment and is not designed for external writes.
