"""Chiffrement des identifiants (AES-256-GCM) + masquage / redaction."""
from __future__ import annotations

import base64
import hashlib
import os
import re
import secrets
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .db import DATA_DIR

KEY_PATH = DATA_DIR / "secret.key"
_NONCE_BYTES = 12


def _load_key() -> bytes:
    env = os.environ.get("DROPMASTER_KEY")
    if env:
        key = base64.urlsafe_b64decode(env)
        if len(key) != 32:
            raise ValueError("DROPMASTER_KEY doit contenir 32 octets encodés en base64url")
        return key
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if KEY_PATH.exists():
        return KEY_PATH.read_bytes()
    key = secrets.token_bytes(32)
    KEY_PATH.write_bytes(key)
    try:  # restriction des droits sur les OS qui le supportent
        os.chmod(KEY_PATH, 0o600)
    except OSError:
        pass
    return key


LEGACY_BACKUP_MAGIC = b"DMENC1"
BACKUP_MAGIC = b"DMENC2"
BACKUP_AAD = b"dropmaster-backup-v1"
_BACKUP_SALT_BYTES = 16
_BACKUP_KDF_ITERATIONS = 600_000


def encrypt_bytes(data: bytes, aad: bytes = BACKUP_AAD) -> bytes:
    """Chiffre un blob; une phrase indépendante rend l'archive portable."""
    passphrase = os.environ.get("DROPMASTER_BACKUP_PASSPHRASE")
    if passphrase:
        salt = secrets.token_bytes(_BACKUP_SALT_BYTES)
        key = hashlib.pbkdf2_hmac(
            "sha256", passphrase.encode("utf-8"), salt,
            _BACKUP_KDF_ITERATIONS, dklen=32,
        )
        nonce = secrets.token_bytes(_NONCE_BYTES)
        ct = AESGCM(key).encrypt(nonce, data, aad)
        return BACKUP_MAGIC + salt + nonce + ct

    key = _load_key()
    nonce = secrets.token_bytes(_NONCE_BYTES)
    ct = AESGCM(key).encrypt(nonce, data, aad)
    return LEGACY_BACKUP_MAGIC + nonce + ct


def decrypt_bytes(data: bytes, aad: bytes = BACKUP_AAD) -> bytes:
    if data.startswith(BACKUP_MAGIC):
        passphrase = os.environ.get("DROPMASTER_BACKUP_PASSPHRASE")
        header_bytes = len(BACKUP_MAGIC) + _BACKUP_SALT_BYTES + _NONCE_BYTES
        if not passphrase:
            raise ValueError(
                "DROPMASTER_BACKUP_PASSPHRASE est requise pour cette sauvegarde"
            )
        if len(data) <= header_bytes:
            raise ValueError("archive chiffrée invalide")
        offset = len(BACKUP_MAGIC)
        salt = data[offset:offset + _BACKUP_SALT_BYTES]
        nonce_start = offset + _BACKUP_SALT_BYTES
        nonce = data[nonce_start:nonce_start + _NONCE_BYTES]
        key = hashlib.pbkdf2_hmac(
            "sha256", passphrase.encode("utf-8"), salt,
            _BACKUP_KDF_ITERATIONS, dklen=32,
        )
        return AESGCM(key).decrypt(nonce, data[header_bytes:], aad)
    if not data.startswith(LEGACY_BACKUP_MAGIC):
        raise ValueError("archive non chiffrée au format DropMaster")
    raw = data[len(LEGACY_BACKUP_MAGIC):]
    if len(raw) <= _NONCE_BYTES:
        raise ValueError("archive chiffrée invalide")
    nonce, ct = raw[:_NONCE_BYTES], raw[_NONCE_BYTES:]
    return AESGCM(_load_key()).decrypt(nonce, ct, aad)


def is_encrypted_blob(data: bytes) -> bool:
    return bool(data) and data.startswith((BACKUP_MAGIC, LEGACY_BACKUP_MAGIC))


def encrypt(plaintext: str) -> str:
    if plaintext is None:
        return ""
    key = _load_key()
    nonce = secrets.token_bytes(_NONCE_BYTES)
    ct = AESGCM(key).encrypt(nonce, plaintext.encode("utf-8"), None)
    return base64.urlsafe_b64encode(nonce + ct).decode("ascii")


def decrypt(token: str) -> str:
    if not token:
        return ""
    raw = base64.urlsafe_b64decode(token)
    nonce, ct = raw[:_NONCE_BYTES], raw[_NONCE_BYTES:]
    return AESGCM(_load_key()).decrypt(nonce, ct, None).decode("utf-8")


def mask(value: str, keep: int = 4) -> str:
    if not value:
        return "—"
    if len(value) <= keep * 2:
        return "•" * len(value)
    return f"{value[:keep]}…{value[-keep:]}"


_TOKEN_PATTERNS = [
    re.compile(r"(shpat_[A-Za-z0-9]{6})[A-Za-z0-9]+"),
    re.compile(r"(shpca_[A-Za-z0-9]{6})[A-Za-z0-9]+"),
    re.compile(r"(Bearer\s+[A-Za-z0-9._-]{6})[A-Za-z0-9._-]+"),
    re.compile(r"([A-Za-z0-9_-]{20,})\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),  # JWT
]


def redact(text: str) -> str:
    """Retire les secrets d'un message avant log."""
    if not text:
        return ""
    out = str(text)
    for pat in _TOKEN_PATTERNS:
        out = pat.sub(lambda m: m.group(1) + "…[redacted]", out)
    return out
