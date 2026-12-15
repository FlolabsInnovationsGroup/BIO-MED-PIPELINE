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
_DIR: tuple | None = None
WRAP_AAD = b'atlas-data-key/1'


def _b64key(name: str) -> bytes | None:
    env = os.environ.get(name, '').strip()
    if not env:
        return None
    try:
        raw = base64.urlsafe_b64decode(env + '=' * (-len(env) % 4))
    except ValueError as exc:
        raise RuntimeError(f'{name} is not valid base64.') from exc
    if len(raw) != 32:
        raise RuntimeError(f'{name} must decode to 32 bytes.')
    return raw


def _write_atomic(path: Path, data: bytes) -> None:
    tmp = path.with_suffix(path.suffix + '.tmp')
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'wb') as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _load(key_dir: Path) -> tuple[bytes, str]:
    """The data key (AES-256) that seals tokens, links and face templates and, from it, the database key.

    1. ATLAS_CONNECTOR_KEY set: that is the data key (unchanged behaviour).
    2. ATLAS_MASTER_KEY set (security plan items 2 and 13, envelope encryption): the data key lives on the volume only
       WRAPPED (AES-256-GCM) by the master key, in connector.key.wrapped. A plain connector.key from before is wrapped
       with the SAME value and then deleted, so nothing sealed earlier is lost and the volume no longer holds a usable key.
    3. Neither: a plain key file next to the data (old behaviour, reported as such).
    """
    env = _b64key('ATLAS_CONNECTOR_KEY')
    if env:
        return env, 'environment'
    plain, wrapped = key_dir / 'connector.key', key_dir / 'connector.key.wrapped'
    master = _b64key('ATLAS_MASTER_KEY')
    if master:
        key_dir.mkdir(parents=True, exist_ok=True)
        if wrapped.exists():
            raw = wrapped.read_bytes()
            try:
                key = AESGCM(master).decrypt(raw[:12], raw[12:], WRAP_AAD)
            except Exception as exc:
                raise RuntimeError('ATLAS_MASTER_KEY does not open connector.key.wrapped (wrong master key?).') from exc
            if plain.exists() and plain.read_bytes() == key:
                plain.unlink()                    # an earlier move stopped before deleting the plain copy
            return key, 'wrapped by the master key'
        key = plain.read_bytes() if plain.exists() else secrets.token_bytes(32)
        if len(key) != 32:
            raise RuntimeError(f'{plain} is not a 32-byte key.')
        nonce = secrets.token_bytes(12)
        _write_atomic(wrapped, nonce + AESGCM(master).encrypt(nonce, key, WRAP_AAD))
        check = wrapped.read_bytes()
        if AESGCM(master).decrypt(check[:12], check[12:], WRAP_AAD) != key:
            raise RuntimeError('Could not verify connector.key.wrapped; the plain key was left in place.')
        if plain.exists():
            plain.unlink()
        return key, 'wrapped by the master key'
    if not plain.exists():
        plain.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(plain, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'wb') as f:
            f.write(secrets.token_bytes(32))
    raw = plain.read_bytes()
    if len(raw) != 32:
        raise RuntimeError(f'{plain} is not a 32-byte key.')
    return raw, 'key file on the data volume'


def init(key_dir: Path) -> None:
    global _KEY, _SOURCE, _DIR
    marker = (Path(key_dir), os.environ.get('ATLAS_CONNECTOR_KEY', ''), os.environ.get('ATLAS_MASTER_KEY', ''))
    if _KEY is not None and _DIR == marker:
        return
    _KEY, _SOURCE = _load(Path(key_dir))
    _DIR = marker


def key_off_volume() -> bool:
    """True when the volume alone cannot open sealed data (key in an env variable, or wrapped by one)."""
    return _SOURCE in ('environment', 'wrapped by the master key')


def derive(purpose: str) -> bytes:
    """A separate 32-byte key for one purpose (HKDF-SHA256 from the data key), e.g. 'atlas-db/1', 'pseudonyms/1'."""
    if _KEY is None:
        raise RuntimeError('Connector vault not initialised.')
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=b'atlas', info=purpose.encode()).derive(_KEY)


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
