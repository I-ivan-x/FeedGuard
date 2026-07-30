from __future__ import annotations

import json
import platform
import shutil
import sqlite3
import sys
from pathlib import Path

import torch


def main() -> int:
    report = {
        "python": sys.version.split()[0],
        "python_executable": sys.executable,
        "platform": platform.platform(),
        "torch": torch.__version__,
        "torch_cuda_runtime": torch.version.cuda,
        "cuda_available": torch.cuda.is_available(),
        "gpu": torch.cuda.get_device_name(0) if torch.cuda.is_available() else None,
        "sqlite": sqlite3.sqlite_version,
        "docker_cli": shutil.which("docker"),
    }
    if torch.cuda.is_available():
        left = torch.rand((256, 256), device="cuda")
        right = torch.rand((256, 256), device="cuda")
        report["gpu_matmul_checksum"] = float((left @ right).sum().cpu())
    output = Path("environment_runtime_check.json")
    output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
