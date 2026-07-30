from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from typing import Any

NON_ALNUM = re.compile(r"[^a-z0-9]+")
MODEL_TOKEN = re.compile(r"(?=\S*[a-z])(?=\S*\d)[a-z0-9][a-z0-9._-]{2,}", re.IGNORECASE)


def normalize_text(value: Any) -> str:
    if value is None:
        return ""
    text = unicodedata.normalize("NFKC", str(value)).lower()
    return " ".join(NON_ALNUM.sub(" ", text).split())


def model_tokens(value: Any) -> tuple[str, ...]:
    normalized = normalize_text(value)
    return tuple(sorted(set(MODEL_TOKEN.findall(normalized))))


def blocking_text(record: Mapping[str, Any]) -> str:
    title = normalize_text(record.get("title"))
    brand = normalize_text(record.get("brand"))
    tokens = " ".join(model_tokens(record.get("title")))
    return " ".join(part for part in (title, brand, tokens) if part)
