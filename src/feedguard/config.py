from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _resolve_config_dir() -> Path:
    configured = os.getenv("FEEDGUARD_CONFIG_DIR")
    candidates = [
        Path(configured) if configured else None,
        Path.cwd() / "configs",
        PROJECT_ROOT / "configs",
    ]
    for candidate in candidates:
        if candidate is not None and candidate.is_dir():
            return candidate.resolve()
    checked = ", ".join(str(candidate) for candidate in candidates if candidate is not None)
    raise FileNotFoundError(f"FeedGuard config directory was not found; checked: {checked}")


CONFIG_DIR = _resolve_config_dir()


def load_yaml(name: str) -> dict[str, Any]:
    path = CONFIG_DIR / name
    with path.open("r", encoding="utf-8") as handle:
        data = yaml.safe_load(handle)
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a mapping")
    return data


POLICY = load_yaml("policy.yaml")
RULESET = load_yaml("ruleset.yaml")
MODEL_CONFIG = load_yaml("model.yaml")
V2_POLICY = load_yaml("policy_v2.yaml")
CASCADE_CONFIG = load_yaml("cascade_v2.yaml")
MONITORING_CONFIG = load_yaml("monitoring_v2.yaml")
