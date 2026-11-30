"""Encryption at rest for secrets the app stores (AI and Immich API keys).

AES-256-GCM with a master key that lives only in the environment
(`TBR_MASTER_KEYS`), never in the database. A copy of the SQLite file alone
therefore yields no usable keys.

    TBR_MASTER_KEYS="1:<base64 32 bytes>,2:<base64 32 bytes>"

The highest-numbered key encrypts; any listed key decrypts. To rotate: add a
new key with a higher number, deploy, run `python -m app.cli reencrypt`, then
drop the old key. Generate one with `python -m app.cli new-master-key`.

Every ciphertext is bound to what it protects through GCM's associated data
(e.g. "ai_provider:3:api_key"). Copying provider 3's encrypted key onto
provider 4's row in the database makes it fail to decrypt rather than
silently working for the wrong provider.

Stored form: "v<key number>.<base64(12-byte nonce || ciphertext+tag)>".
"""

from __future__ import annotations

import base64
import os
import secrets
from functools import lru_cache

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ENV_VAR = "TBR_MASTER_KEYS"


class CryptoUnavailable(RuntimeError):
    """No master key is configured, so secrets cannot be stored or read."""


class DecryptionFailed(RuntimeError):
    """Wrong key, tampered ciphertext, or ciphertext moved to another row."""


@lru_cache
def _keyring() -> dict[int, AESGCM]:
    raw = os.environ.get(ENV_VAR, "").strip()
    keys: dict[int, AESGCM] = {}
    for part in filter(None, (p.strip() for p in raw.split(","))):
        number, _, b64 = part.partition(":")
        try:
            key = base64.b64decode(b64, validate=True)
            version = int(number)
        except ValueError as exc:
            raise CryptoUnavailable(f"{ENV_VAR} entry {number!r} is malformed") from exc
        if len(key) != 32:
            raise CryptoUnavailable(f"{ENV_VAR} key {version} must be 32 bytes")
        keys[version] = AESGCM(key)
    return keys


def reset_cache() -> None:
    """For tests and key rotation in-process."""
    _keyring.cache_clear()


def available() -> bool:
    try:
        return bool(_keyring())
    except CryptoUnavailable:
        return False


def current_version() -> int:
    keys = _keyring()
    if not keys:
        raise CryptoUnavailable(
            f"{ENV_VAR} is not set; secrets cannot be stored. "
            "Generate one with: python -m app.cli new-master-key"
        )
    return max(keys)


def encrypt(plaintext: str, *, context: str) -> str:
    version = current_version()
    nonce = secrets.token_bytes(12)
    sealed = _keyring()[version].encrypt(nonce, plaintext.encode(), context.encode())
    return f"v{version}." + base64.b64encode(nonce + sealed).decode()


def decrypt(token: str, *, context: str) -> str:
    keys = _keyring()
    if not keys:
        raise CryptoUnavailable(f"{ENV_VAR} is not set")
    try:
        prefix, _, body = token.partition(".")
        version = int(prefix.removeprefix("v"))
        blob = base64.b64decode(body, validate=True)
    except ValueError as exc:
        raise DecryptionFailed("malformed ciphertext") from exc
    key = keys.get(version)
    if key is None:
        raise DecryptionFailed(f"master key {version} is no longer configured")
    try:
        return key.decrypt(blob[:12], blob[12:], context.encode()).decode()
    except InvalidTag as exc:
        raise DecryptionFailed("ciphertext does not match its key or context") from exc


def version_of(token: str) -> int:
    return int(token.partition(".")[0].removeprefix("v"))


def last4(secret: str) -> str:
    """What the UI may show of a key: enough to recognize it, not to use it."""
    return secret[-4:] if len(secret) >= 12 else ""


def new_key_b64() -> str:
    return base64.b64encode(secrets.token_bytes(32)).decode()
