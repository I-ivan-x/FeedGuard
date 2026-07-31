from __future__ import annotations

import argparse
import json
from pathlib import Path

from feedguard.monitoring.promotion import build_baseline_artifact


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Build a checksummed monitoring baseline from the frozen WDC query split."
    )
    parser.add_argument("--bundle", type=Path, default=Path("artifacts/production"))
    parser.add_argument(
        "--source",
        type=Path,
        default=Path("data/processed/blocking_queries.parquet"),
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("artifacts/monitoring/monitoring_baseline.json"),
    )
    parser.add_argument(
        "--version",
        default="monitoring-baseline-wdc-blocking-queries-v2",
    )
    args = parser.parse_args()
    result = build_baseline_artifact(
        bundle_root=args.bundle,
        source_path=args.source,
        output_path=args.output,
        baseline_version=args.version,
    )
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
