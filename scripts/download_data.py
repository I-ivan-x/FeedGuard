from __future__ import annotations

import argparse
import hashlib
import urllib.request
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Source:
    name: str
    url: str
    sha256: str


SOURCES = (
    Source(
        "80pair.zip",
        "https://data.dws.informatik.uni-mannheim.de/largescaleproductcorpus/data/"
        "wdc-products/80pair.zip",
        "b2044939cee5ea6f12148a2f3551508de3cb77660dfc91767c44daaf9d8a9c4a",
    ),
    Source(
        "80multi.zip",
        "https://data.dws.informatik.uni-mannheim.de/largescaleproductcorpus/data/"
        "wdc-products/80multi.zip",
        "5385e2491e82c7f6c208d8eac7ec777a4a44180769f3a339c99803ff2b068981",
    ),
    Source(
        "val_pair.zip",
        "https://data.dws.informatik.uni-mannheim.de/largescaleproductcorpus/data/"
        "wdc-products/val_pair.zip",
        "15bb323e9aff4771be1baaeb048c9b6ef7459446ccbadca61cc9cb1272cb4143",
    ),
    Source(
        "val_multi.zip",
        "https://data.dws.informatik.uni-mannheim.de/largescaleproductcorpus/data/"
        "wdc-products/val_multi.zip",
        "e8be513aa680101951eed0507cfaee6b1c2c92d10ec10170bb39aeac61e92377",
    ),
)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download(source: Source, destination: Path) -> None:
    if destination.exists() and sha256(destination) == source.sha256:
        print(f"{source.name}: already verified")
        return
    partial = destination.with_suffix(destination.suffix + ".part")
    request = urllib.request.Request(source.url, headers={"User-Agent": "FeedGuard-v1/0.1"})
    with urllib.request.urlopen(request, timeout=120) as response, partial.open("wb") as output:
        while chunk := response.read(1024 * 1024):
            output.write(chunk)
    actual = sha256(partial)
    if actual != source.sha256:
        partial.unlink(missing_ok=True)
        raise RuntimeError(f"{source.name}: expected {source.sha256}, got {actual}")
    partial.replace(destination)
    print(f"{source.name}: downloaded and verified")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path("data/raw"))
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    for source in SOURCES:
        download(source, args.output / source.name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
