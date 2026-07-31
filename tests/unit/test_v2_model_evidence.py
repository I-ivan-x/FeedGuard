from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from feedguard.matching.calibration import PlattCalibrator
from feedguard.matching.challenger import CascadeBundle, decision_disagreement


def test_cascade_bundle_blends_and_calibrates_deterministically() -> None:
    calibrator = PlattCalibrator.fit(
        np.asarray([0.1, 0.2, 0.8, 0.9]),
        np.asarray([0, 0, 1, 1]),
    )
    bundle = CascadeBundle(
        version="test",
        champion_version="champion",
        challenger_version="challenger",
        blend_champion_weight=0.5,
        calibrator=calibrator,
        thresholds={"profile": 0.5},
        target_prevalences={"profile": 0.1},
    )
    champion = np.asarray([0.2, 0.8])
    challenger = np.asarray([0.4, 0.6])
    assert np.allclose(bundle.raw_scores(champion, challenger), [0.3, 0.7])
    scores = bundle.calibrated_scores(champion, challenger, "profile")
    assert scores[0] < scores[1]


def test_v2_model_evidence_records_gate_driven_rejection() -> None:
    export = json.loads(Path("reports/v2-onnx-export.json").read_text(encoding="utf-8"))
    evaluation = json.loads(Path("reports/v2-cascade-evaluation.json").read_text(encoding="utf-8"))
    assert export["fp32_parity_passed"] is True
    assert export["int8_rank_gate_passed"] is False
    assert evaluation["fp32"]["gates"]["latency"] is False
    assert evaluation["fp32"]["gates"]["quality_passed"] is False
    assert evaluation["decision"] == "champion_e1_with_shadow_fp32_challenger"
    assert evaluation["int8_decision"] == "rejected"


def test_disagreement_is_explicit_and_missing_challenger_falls_back() -> None:
    assert decision_disagreement(0.9, 0.8, 0.4, 0.8) is True
    assert decision_disagreement(0.9, 0.8, None, None) is False
