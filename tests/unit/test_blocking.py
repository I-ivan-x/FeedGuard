from __future__ import annotations

from pathlib import Path

import pandas as pd

from feedguard.matching.blocking import B0Blocker


def test_b0_retrieval_excludes_self_and_round_trips(tmp_path: Path) -> None:
    catalog = pd.DataFrame(
        [
            {
                "id": "a",
                "cluster_id": "alpha",
                "title": "Sony WH-1000XM5 Headphones",
                "brand": "Sony",
            },
            {
                "id": "b",
                "cluster_id": "beta",
                "title": "Samsung 980 PRO 1TB SSD",
                "brand": "Samsung",
            },
        ]
    )
    blocker = B0Blocker().fit(catalog)
    results = blocker.retrieve(
        {"id": "a", "title": "Sony WH1000XM5 wireless headphones", "brand": "Sony"}
    )
    assert all(item["catalog_id"] != "a" for item in results)

    blocker.save(tmp_path)
    loaded = B0Blocker.load(tmp_path)
    best = loaded.retrieve(
        {"id": "query", "title": "Samsung 980 Pro NVMe SSD 1 TB", "brand": "Samsung"}
    )[0]
    assert best["catalog_id"] == "b"
