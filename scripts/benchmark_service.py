from __future__ import annotations

import json
import statistics
import tempfile
import time
from pathlib import Path

import pandas as pd

from feedguard.domain.models import ProductInput, ScanRequest
from feedguard.matching.artifact import ProductionBundle
from feedguard.matching.blocking import B0Blocker
from feedguard.persistence.database import Database
from feedguard.services.scan import ScanService


def synthetic_catalog(size: int = 5000) -> pd.DataFrame:
    brands = ("Sony", "Samsung", "Logitech", "Apple", "Anker")
    records = []
    for index in range(size):
        brand = brands[index % len(brands)]
        records.append(
            {
                "id": f"perf-cat-{index}",
                "cluster_id": f"perf-cluster-{index}",
                "title": f"{brand} electronics model X{index:05d} capacity {index % 8 + 1}TB",
                "brand": brand,
                "description": "Synthetic scalability fixture; not benchmark ground truth.",
                "price": str(50 + index % 500),
                "priceCurrency": "USD",
            }
        )
    return pd.DataFrame(records)


def benchmark() -> dict[str, object]:
    production = ProductionBundle.load(Path("artifacts/production"))
    catalog = synthetic_catalog()
    blocker = B0Blocker().fit(catalog)
    bundle = ProductionBundle(
        root=production.root,
        manifest={
            **production.manifest,
            "blocking": {
                **production.manifest["blocking"],
                "catalog_size": len(catalog),
                "catalog_version": "synthetic-performance-5000-v1",
            },
        },
        blocker=blocker,
        matcher=production.matcher,
    )
    brands = ("Sony", "Samsung", "Logitech", "Apple", "Anker")
    products = [
        ProductInput(
            offer_id=f"perf-query-{index}",
            source_product_id=f"perf-source-{index}",
            title=f"{brands[index % 5]} electronics X{index:05d} {index % 8 + 1}TB",
            brand=brands[index % 5],
        )
        for index in range(100)
    ]
    request = ScanRequest(products=products)
    with tempfile.TemporaryDirectory() as temporary:
        database = Database(f"sqlite:///{(Path(temporary) / 'benchmark.db').as_posix()}")
        database.initialize()
        service = ScanService(database, bundle)
        for _ in range(3):
            service.scan(request)
        durations = []
        for _ in range(30):
            started = time.perf_counter()
            service.scan(request)
            durations.append(time.perf_counter() - started)
        database.close()
    ordered = sorted(durations)
    p95 = ordered[int(0.95 * (len(ordered) - 1))]
    result: dict[str, object] = {
        "catalog_size": 5000,
        "batch_size": 100,
        "concurrency": 1,
        "warmup_runs": 3,
        "measured_runs": 30,
        "hardware": "FeedGuard development CPU",
        "p50_seconds": statistics.median(durations),
        "p95_seconds": p95,
        "maximum_seconds": max(durations),
        "target_p95_seconds": 5.0,
        "passed": p95 <= 5.0,
        "fixture": "synthetic scalability fixture; no ML quality claim",
    }
    Path("reports").mkdir(exist_ok=True)
    Path("reports/performance.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
    return result


if __name__ == "__main__":
    raise SystemExit(0 if benchmark()["passed"] else 1)
