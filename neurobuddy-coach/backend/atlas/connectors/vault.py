"""Encryption of connector tokens at rest (AES-256-GCM, pyca/cryptography).

Key: ATLAS_CONNECTOR_KEY, 32 random bytes in URL-safe base64 (python -c "import secrets,base64;
print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"). Set it as a Railway variable so the key does
not live on the data volume. Without it the Atlas creates a key file next to the database and says so in the UI:
that still keeps tokens out of the SQLite file and its copies, but a stolen volume holds both.

Each value is bound to its account id (associated data), so a token copied into another athlete's row does not
decrypt. Format: "v1:<base64(nonce || ciphertext)>".
"""
from __future__ import annotations

import base64
import json
import os
import secrets
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_KEY: bytes | None = None
_SOURCE = ''


def _load(key_dir: Path) -> tuple[bytes, str]:
    env = os.environ.get('ATLAS_CONNECTOR_KEY', '').strip()
    if env:
        try:
            raw = base64.urlsafe_b64decode(env + '=' * (-len(env) % 4))
        except ValueError as exc:
            raise RuntimeError('ATLAS_CONNECTOR_KEY is not valid base64.') from exc
        if len(raw) != 32:
            raise RuntimeError('ATLAS_CONNECTOR_KEY must decode to 32 bytes.')
        return raw, 'environment'
    path = key_dir / 'connector.key'
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'wb') as f:
            f.write(secrets.token_bytes(32))
    raw = path.read_bytes()
    if len(raw) != 32:
        raise RuntimeError(f'{path} is not a 32-byte key.')
    return raw, 'key file on the data volume'


def init(key_dir: Path) -> None:
    global _KEY, _SOURCE
    _KEY, _SOURCE = _load(key_dir)


def source() -> str:
    return _SOURCE


def seal(obj: dict, aad: str) -> str:
    if _KEY is None:
        raise RuntimeError('Connector vault not initialised.')
    nonce = secrets.token_bytes(12)
    ct = AESGCM(_KEY).encrypt(nonce, json.dumps(obj, separators=(',', ':')).encode(), aad.encode())
    return 'v1:' + base64.b64encode(nonce + ct).decode()


def open_(blob: str, aad: str) -> dict:
    if _KEY is None:
        raise RuntimeError('Connector vault not initialised.')
    if not blob.startswith('v1:'):
        raise ValueError('Unknown token format.')
    raw = base64.b64decode(blob[3:])
    return json.loads(AESGCM(_KEY).decrypt(raw[:12], raw[12:], aad.encode()))
