from __future__ import annotations

import pandas as pd
import pytest

from feedguard.data.wdc import (
    assert_offer_disjoint,
    make_catalog_and_queries,
    remove_pairs_with_offer_overlap,
)


def test_offer_leakage_is_detected() -> None:
    train = pd.DataFrame({"id_left": [1], "id_right": [2]})
    validation = pd.DataFrame({"id_left": [3], "id_right": [2]})
    with pytest.raises(ValueError, match="occurs in both"):
        assert_offer_disjoint({"train": train, "validation": validation})


def test_catalog_query_sampling_is_deterministic_and_cluster_isolated() -> None:
    train = pd.DataFrame(
        [
            {"id": "a1", "cluster_id": "a", "title": "Alpha One"},
            {"id": "a2", "cluster_id": "a", "title": "Alpha 1"},
            {"id": "b1", "cluster_id": "b", "title": "Beta Two"},
        ]
    )
    additional = pd.DataFrame(
        [
            {"id": "a3", "cluster_id": "a", "title": "Alpha model one"},
            {"id": "c1", "cluster_id": "c", "title": "Gamma"},
            {"id": "d1", "cluster_id": "d", "title": "Delta"},
            {"id": "e1", "cluster_id": "e", "title": "Epsilon"},
        ]
    )
    catalog_a, queries_a = make_catalog_and_queries(train, additional, seed=7)
    catalog_b, queries_b = make_catalog_and_queries(train, additional, seed=7)
    pd.testing.assert_frame_equal(catalog_a, catalog_b)
    pd.testing.assert_frame_equal(queries_a, queries_b)
    by_cluster = queries_a.groupby("cluster_id")["evaluation_slice"].nunique()
    assert by_cluster.max() == 1


def test_overlap_filter_drops_every_affected_pair() -> None:
    reference = pd.DataFrame({"id_left": [1], "id_right": [2]})
    target = pd.DataFrame(
        {
            "id_left": [2, 3, 4],
            "id_right": [8, 9, 10],
        }
    )
    clean, overlap = remove_pairs_with_offer_overlap([reference], target)
    assert overlap == {"2"}
    assert clean["id_left"].astype(str).tolist() == ["3", "4"]
