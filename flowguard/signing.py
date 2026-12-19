"""Ed25519 envelopes with context separation and independently pinned trust."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey


def canonical(value: object) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    ).encode()


def digest(value: object) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def keypair(private_path: Path) -> Ed25519PrivateKey:
    """Publish a complete key with create-if-absent semantics even across processes."""
    if not private_path.exists():
        private_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd, temp = tempfile.mkstemp(dir=private_path.parent)
        try:
            with os.fdopen(fd, "wb") as out:
                out.write(Ed25519PrivateKey.generate().private_bytes_raw())
                out.flush()
                os.fsync(out.fileno())
            try:
                os.link(temp, private_path)
            except FileExistsError:
                pass
        finally:
            os.unlink(temp)
    return Ed25519PrivateKey.from_private_bytes(private_path.read_bytes())


def publish(key: Ed25519PrivateKey, path: Path) -> None:
    public = key.public_key().public_bytes_raw().hex()
    if not path.exists():
        fd, temp = tempfile.mkstemp(dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="ascii") as out:
                out.write(public + "\n")
            try:
                os.link(temp, path)
            except FileExistsError:
                pass
        finally:
            os.unlink(temp)
    if path.read_text(encoding="ascii").strip() != public:
        raise ValueError("Pinned public key differs from private key")


def public_key(path: Path) -> Ed25519PublicKey:
    return Ed25519PublicKey.from_public_bytes(
        bytes.fromhex(path.read_text(encoding="ascii").strip())
    )


def sign(key: Ed25519PrivateKey, purpose: str, body: dict) -> dict:
    payload = {"schema": f"flowguard.{purpose}/v1", "body": body}
    return {**payload, "signature": key.sign(canonical(payload)).hex()}


def verify(key: Ed25519PublicKey, purpose: str, envelope: dict) -> dict:
    if (
        not isinstance(envelope, dict)
        or set(envelope) != {"body", "schema", "signature"}
        or not isinstance(envelope["body"], dict)
        or not isinstance(envelope["signature"], str)
        or envelope["schema"] != f"flowguard.{purpose}/v1"
    ):
        raise ValueError("Unexpected signed message format")
    payload = {"schema": envelope["schema"], "body": envelope["body"]}
    key.verify(bytes.fromhex(envelope["signature"]), canonical(payload))
    return payload["body"]


def issue_approval(key: Ed25519PrivateKey, fingerprint: str, ttl: int = 300) -> dict:
    if not 1 <= ttl <= 3600:
        raise ValueError("Approval lifetime must be 1–3600 seconds")
    return sign(key, "approval", {"request": fingerprint, "expires": int(time.time()) + ttl})


def approved_by(key: Ed25519PublicKey, envelope: dict):
    def authorize(fingerprint: str) -> bool:
        body = verify(key, "approval", envelope)
        return body["request"] == fingerprint and time.time() < body["expires"]

    return authorize
