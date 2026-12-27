"""PIN lock: the other way to open the athlete's page (owner 2026-12-25: athletes consent to the face scan "purely as an
authentication process and can ask for different alternative forms of verification if they dont want it").

The athlete picks a face scan or a PIN of 6 digits when they join. Both open the same page with everything in it, so nobody
has to give a face scan. The PIN is kept as a salted scrypt hash, sealed with the server's key (vault.py), because 6 digits
alone are quickly guessed from a bare hash. Wrong PINs make the page wait.

Limits, said plainly: like the face scan, the PIN adds a check to the secret link; it is not bank-grade authentication.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets

DIGITS = 6
TRIES_SHORT = 5                      # wrong PINs per 15 minutes
TRIES_DAY = 20                       # and per 24 hours: guessing all 1,000,000 PINs would take over 100 years


def clean(pin: str, again: str) -> str:
    pin, again = str(pin or '').strip(), str(again or '').strip()
    if not re.fullmatch(rf'[0-9]{{{DIGITS}}}', pin):
        raise ValueError(f'The PIN needs exactly {DIGITS} digits.')
    if len({(int(b) - int(a)) % 10 for a, b in zip(pin, pin[1:])}) == 1:        # 111111, 123456, 654321, 789012
        raise ValueError('That PIN is too easy to guess. Pick another one.')
    if pin != again:
        raise ValueError('The two PINs are not the same. Type them again.')
    return pin


def _digest(pin: str, salt: bytes) -> str:
    return hashlib.scrypt(pin.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32).hex()


def make(pin: str) -> dict:
    salt = secrets.token_bytes(16)
    return {'salt': salt.hex(), 'hash': _digest(pin, salt)}


def matches(kept: dict, pin: str) -> bool:
    pin = str(pin or '').strip()
    return bool(re.fullmatch(rf'[0-9]{{{DIGITS}}}', pin)) and hmac.compare_digest(_digest(pin, bytes.fromhex(kept['salt'])), kept['hash'])
