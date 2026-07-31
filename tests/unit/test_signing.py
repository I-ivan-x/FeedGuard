from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest

from feedguard.security.signing import (
    SignatureVerificationError,
    generate_keypair,
    load_trusted_public_keys,
    sign_manifest,
    verify_manifest_signature,
    write_manifest_signature,
)


def _signed_manifest(tmp_path: Path):
    private = tmp_path / "private" / "release.pem"
    registry = tmp_path / "trusted.json"
    key_id = generate_keypair(private, registry)
    manifest_path = tmp_path / "bundle" / "manifest.json"
    manifest_path.parent.mkdir()
    manifest = {"bundle_schema_version": 2, "manifest_checksum": "fixture"}
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    signature_path = write_manifest_signature(manifest_path, private)
    return manifest, signature_path, registry, private, key_id


def test_ed25519_signature_round_trip_and_private_key_separation(tmp_path: Path) -> None:
    manifest, signature_path, registry, private, key_id = _signed_manifest(tmp_path)
    assert (
        verify_manifest_signature(
            manifest,
            signature_path,
            load_trusted_public_keys(registry),
        )
        == key_id
    )
    envelope = json.loads(signature_path.read_text(encoding="utf-8"))
    assert envelope["algorithm"] == "Ed25519"
    assert private.parent != signature_path.parent
    assert private.read_text(encoding="utf-8").startswith("-----BEGIN PRIVATE KEY-----")
    assert "PRIVATE KEY" not in registry.read_text(encoding="utf-8")


def test_signature_missing_unknown_and_corrupt_fail_closed(tmp_path: Path) -> None:
    manifest, signature_path, registry, _private, _key_id = _signed_manifest(tmp_path)
    trusted = load_trusted_public_keys(registry)
    with pytest.raises(SignatureVerificationError, match="manifest_signature_missing"):
        verify_manifest_signature(manifest, tmp_path / "missing.json", trusted)

    unknown_private = tmp_path / "unknown.pem"
    unknown_registry = tmp_path / "unknown.json"
    generate_keypair(unknown_private, unknown_registry)
    with pytest.raises(SignatureVerificationError, match="manifest_signature_key_unknown"):
        verify_manifest_signature(
            manifest,
            signature_path,
            load_trusted_public_keys(unknown_registry),
        )

    envelope = json.loads(signature_path.read_text(encoding="utf-8"))
    envelope["signature"] = base64.b64encode(b"x" * 64).decode("ascii")
    signature_path.write_text(json.dumps(envelope), encoding="utf-8")
    with pytest.raises(SignatureVerificationError, match="manifest_signature_verification_failed"):
        verify_manifest_signature(manifest, signature_path, trusted)


def test_signature_does_not_survive_manifest_tampering(tmp_path: Path) -> None:
    manifest, signature_path, registry, _private, _key_id = _signed_manifest(tmp_path)
    tampered = {**manifest, "release": "tampered"}
    with pytest.raises(SignatureVerificationError, match="manifest_signature_checksum_mismatch"):
        verify_manifest_signature(
            tampered,
            signature_path,
            load_trusted_public_keys(registry),
        )


def test_sign_manifest_envelope_has_no_private_material(tmp_path: Path) -> None:
    private = tmp_path / "private.pem"
    registry = tmp_path / "public.json"
    generate_keypair(private, registry)
    from feedguard.security.signing import load_private_key

    envelope = sign_manifest({"release": "v2"}, load_private_key(private))
    serialized = json.dumps(envelope)
    assert "PRIVATE KEY" not in serialized
    assert set(envelope) == {
        "schema_version",
        "algorithm",
        "key_id",
        "manifest_sha256",
        "signature",
    }
