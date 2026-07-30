from __future__ import annotations

import argparse
import json
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Print bootstrap confidence intervals recorded by scripts/train.py"
    )
    parser.add_argument(
        "--results",
        type=Path,
        default=Path("data/artifacts/experiments/experiment_results.json"),
    )
    args = parser.parse_args()
    payload = json.loads(args.results.read_text(encoding="utf-8"))
    for version, experiment in payload["experiments"].items():
        unseen = experiment["splits"]["test_unseen_primary"]
        print(version, "unseen PR-AUC", unseen["pr_auc"], unseen["pr_auc_ci"])
    if comparison := payload.get("paired_bootstrap_e1_vs_e2_unseen_pr_auc"):
        print("E1 vs E2 paired difference", comparison)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
