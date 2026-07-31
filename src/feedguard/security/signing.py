from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

SIGNATURE_FILE = "manifest.sig.json"
SIGNATURE_SCHEMA = "feedguard-ed25519-signature-v1"


class SignatureVerificationError(RuntimeError):
    pass


def canonical_manifest_bytes(manifest: dict[str, Any]) -> bytes:
    return json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("utf-8")


def public_key_id(public_key: Ed25519PublicKey) -> str:
    raw = public_key.public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    return hashlib.sha256(raw).hexdigest()[:16]


def generate_keypair(private_path: Path, public_registry_path: Path) -> str:
    if private_path.exists():
        raise FileExistsError(f"private_key_already_exists:{private_path}")
    private_path.parent.mkdir(parents=True, exist_ok=True)
    key = Ed25519PrivateKey.generate()
    private_path.write_bytes(
        key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    public = key.public_key()
    key_id = public_key_id(public)
    raw_public = public.public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    registry: dict[str, str] = {}
    if public_registry_path.exists():
        loaded = json.loads(public_registry_path.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise ValueError("trusted_public_key_registry_not_object")
        registry = {str(name): str(value) for name, value in loaded.items()}
    registry[key_id] = base64.b64encode(raw_public).decode("ascii")
    public_registry_path.parent.mkdir(parents=True, exist_ok=True)
    public_registry_path.write_text(
        json.dumps(registry, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    return key_id


def load_private_key(path: Path) -> Ed25519PrivateKey:
    loaded = serialization.load_pem_private_key(path.read_bytes(), password=None)
    if not isinstance(loaded, Ed25519PrivateKey):
        raise ValueError("signing_key_is_not_ed25519")
    return loaded


def sign_manifest(
    manifest: dict[str, Any],
    private_key: Ed25519PrivateKey,
) -> dict[str, str]:
    body = canonical_manifest_bytes(manifest)
    signature = private_key.sign(body)
    return {
        "schema_version": SIGNATURE_SCHEMA,
        "algorithm": "Ed25519",
        "key_id": public_key_id(private_key.public_key()),
        "manifest_sha256": hashlib.sha256(body).hexdigest(),
        "signature": base64.b64encode(signature).decode("ascii"),
    }


def write_manifest_signature(
    manifest_path: Path,
    private_key_path: Path,
) -> Path:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError("manifest_not_object")
    envelope = sign_manifest(manifest, load_private_key(private_key_path))
    target = manifest_path.parent / SIGNATURE_FILE
    target.write_text(json.dumps(envelope, indent=2, sort_keys=True), encoding="utf-8")
    return target


def load_trusted_public_keys(path: Path) -> dict[str, Ed25519PublicKey]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SignatureVerificationError("trusted_public_keys_invalid") from exc
    if not isinstance(payload, dict):
        raise SignatureVerificationError("trusted_public_keys_not_object")
    keys: dict[str, Ed25519PublicKey] = {}
    for key_id, encoded in payload.items():
        if not isinstance(key_id, str) or not isinstance(encoded, str):
            raise SignatureVerificationError("trusted_public_key_entry_invalid")
        try:
            keys[key_id] = Ed25519PublicKey.from_public_bytes(base64.b64decode(encoded))
        except (ValueError, TypeError) as exc:
            raise SignatureVerificationError("trusted_public_key_entry_invalid") from exc
    return keys


def verify_manifest_signature(
    manifest: dict[str, Any],
    envelope_path: Path,
    trusted_keys: dict[str, Ed25519PublicKey],
) -> str:
    if not envelope_path.is_file():
        raise SignatureVerificationError("manifest_signature_missing")
    try:
        envelope = json.loads(envelope_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SignatureVerificationError("manifest_signature_invalid") from exc
    if (
        not isinstance(envelope, dict)
        or envelope.get("schema_version") != SIGNATURE_SCHEMA
        or envelope.get("algorithm") != "Ed25519"
    ):
        raise SignatureVerificationError("manifest_signature_schema_invalid")
    key_id = envelope.get("key_id")
    if not isinstance(key_id, str) or key_id not in trusted_keys:
        raise SignatureVerificationError("manifest_signature_key_unknown")
    body = canonical_manifest_bytes(manifest)
    if envelope.get("manifest_sha256") != hashlib.sha256(body).hexdigest():
        raise SignatureVerificationError("manifest_signature_checksum_mismatch")
    encoded = envelope.get("signature")
    if not isinstance(encoded, str):
        raise SignatureVerificationError("manifest_signature_invalid")
    try:
        signature = base64.b64decode(encoded, validate=True)
        trusted_keys[key_id].verify(signature, body)
    except (ValueError, InvalidSignature) as exc:
        raise SignatureVerificationError("manifest_signature_verification_failed") from exc
    return key_id
