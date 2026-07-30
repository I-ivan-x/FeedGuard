# FeedGuard v1 Evaluation Report

## Evaluation protocol

All pair models use the official WDC 80% corner-case medium train/validation configuration.
Primary pair reporting uses the 100%-unseen test. The fully-seen test is diagnostic and removes
pairs involving four offer IDs found to overlap medium validation. B0 candidates are frozen
before matcher comparison. Calibration and threshold slices are separated by product cluster.

## Blocking

- catalog anchors: 500
- reference queries: 556
- queries with catalog match: 56
- B0 Recall@5: 1.00
- B0 Recall@20: 1.00
- frozen candidate pairs: 11,120

This is a custom small retrieval experiment built from WDC Products, not WDC Block.

## Model results

E1 is promoted because it alone passes the release queue gate. E2 and E3 have higher unseen pair
PR-AUC, demonstrating model capability, but their independent candidate rankings do not produce
a threshold with both queue precision ≥0.90 and matched-query recall ≥0.10.

At the 10% sensitivity profile E1 selects four threshold-slice pairs, all true matches, covering
15.4% of the true matched queries. Precision@10 is 0.50 and Recall@10 is 0.192; Precision@20 is
0.45 and Recall@20 is 0.346. Candidate PR-AUC is 0.424 with a 95% group-bootstrap interval of
0.262–0.597.

Primary 100%-unseen pair PR-AUC:

- E0: 0.298 (95% CI 0.266–0.333)
- E1: 0.370 (95% CI 0.332–0.410)
- E2: 0.388 (95% CI 0.348–0.429)
- E3: 0.422 (95% CI 0.382–0.472)

## Calibration sensitivity

The 1%, 5%, and 10% profiles use prior-probability adjustment of the same Platt calibrator; the
matcher is not retrained. E1 preserves the same selected ranking and satisfies the release gate
in all three profiles with different numeric thresholds. Brier score and ECE are reported in
each experiment artifact and MLflow run.

The exported [reliability diagram](../reports/reliability-e1.png) shows that E1 is overconfident
on the independent unseen pair split, which is one reason v1 restricts scores to a human-review
queue. The [precision/coverage curve](../reports/precision-coverage-e1.png) makes the narrow
four-pair release threshold visible. Machine-readable false-positive and false-negative examples
are in `reports/e1-error-analysis.json`; MLflow run IDs, parameters, and metrics are exported in
`reports/mlflow-runs.json`.

## Cross-Encoder run

The first E3 attempt completed all 188 training steps but failed during trainer metric lookup
because the installed CrossEncoderTrainer does not expose `compute_metrics`. That attempt is
retained. The second attempt used the official CrossEncoder evaluator and succeeded:

- model revision: `c5ee24cb16019beea0893ab7796b1df96625c6b8`
- train pairs: 6,000 (1,500 positive, 4,500 negative)
- hard negatives: 3,000 (66.7% of negatives)
- one epoch, 83 seconds training runtime
- validation AP: 0.425
- peak allocated VRAM: 526,285,312 bytes
- checkpoint checksum: `1d183169a25dc3cf44f03de4d0d42c62d1b1a770797b8c6b9146ebeb2254f541`

## Interpretation

The results support a small human-review system and a credible experiment pipeline. They do not
support automatic duplicate decisions. The candidate intervals are wide because only 56 queries
have catalog matches; expanding and externally adjudicating the catalog experiment is the
highest-value follow-up.
