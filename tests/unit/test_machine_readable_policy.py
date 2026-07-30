from __future__ import annotations

from feedguard.config import POLICY


def test_only_brand_is_writable() -> None:
    assert POLICY["write_policy"]["allowed_fields"] == ["brand"]
    assert set(POLICY["write_policy"]["permanently_denied_fields"]) == {
        "gtin",
        "price",
        "availability",
    }


def test_destructive_operations_are_denied() -> None:
    denied = set(POLICY["write_policy"]["permanently_denied_operations"])
    assert {"merge", "delete", "catalog_update"} <= denied
