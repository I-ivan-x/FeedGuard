from __future__ import annotations

import argparse
import json
from pathlib import Path

from feedguard.security.signing import (
    generate_keypair,
    load_trusted_public_keys,
    verify_manifest_signature,
    write_manifest_signature,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Manage FeedGuard Ed25519 release signatures")
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate")
    generate.add_argument("--private-key", type=Path, required=True)
    generate.add_argument("--public-registry", type=Path, required=True)

    sign = subparsers.add_parser("sign")
    sign.add_argument("--manifest", type=Path, required=True)
    sign.add_argument("--private-key", type=Path, required=True)

    verify = subparsers.add_parser("verify")
    verify.add_argument("--manifest", type=Path, required=True)
    verify.add_argument("--public-registry", type=Path, required=True)

    args = parser.parse_args()
    if args.command == "generate":
        key_id = generate_keypair(args.private_key, args.public_registry)
        print(json.dumps({"key_id": key_id, "private_key": str(args.private_key)}))
    elif args.command == "sign":
        target = write_manifest_signature(args.manifest, args.private_key)
        print(json.dumps({"signature": str(target)}))
    else:
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        key_id = verify_manifest_signature(
            manifest,
            args.manifest.parent / "manifest.sig.json",
            load_trusted_public_keys(args.public_registry),
        )
        print(json.dumps({"verified": True, "key_id": key_id}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
