"""Comptes locaux optionnels. Sans mot de passe configuré, l'app reste ouverte
sur 127.0.0.1 comme aujourd'hui.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from datetime import datetime, timedelta, timezone

from . import db
from .security import _load_key


def password_hash(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 120_000)
    return salt.hex() + ":" + digest.hex()


def verify_password(password: str, stored: str) -> bool:
    if not stored or ":" not in stored:
        return False
    salt_hex, digest_hex = stored.split(":", 1)
    expected = password_hash(password, bytes.fromhex(salt_hex))
    return hmac.compare_digest(expected, stored)


def users_configured() -> bool:
    row = db.one("SELECT COUNT(*) n FROM users WHERE password_hash IS NOT NULL AND password_hash != ''")
    return bool(row and row["n"])


def create_user(email: str, display_name: str, password: str, role: str = "owner") -> int:
    if role not in {"owner", "member", "viewer"}:
        raise ValueError("rôle inconnu")
    return db.execute(
        """INSERT INTO users(email, display_name, password_hash, role)
           VALUES (?,?,?,?)""",
        (email.strip().lower(), display_name.strip(), password_hash(password), role),
    )


def authenticate(email: str, password: str) -> dict | None:
    row = db.one("SELECT * FROM users WHERE email = ?", (email.strip().lower(),))
    if row is None or not verify_password(password, row["password_hash"] or ""):
        return None
    db.execute("UPDATE users SET last_login_at = datetime('now') WHERE id = ?",
               (row["id"],))
    return dict(row)


def _sign(value: str) -> str:
    key = _load_key()
    mac = hmac.new(key, value.encode("utf-8"), hashlib.sha256).hexdigest()
    return value + "." + mac


def issue_session(user_id: int, hours: int = 12) -> str:
    raw = secrets.token_hex(24)
    token_hash = hashlib.sha256(raw.encode()).hexdigest()
    expires = (datetime.now(timezone.utc) + timedelta(hours=hours)).replace(microsecond=0)
    db.execute(
        """INSERT INTO user_sessions(user_id, token_hash, expires_at)
           VALUES (?,?,?)""",
        (user_id, token_hash, expires.isoformat(sep=" ")),
    )
    return _sign(raw)


def session_user(token: str | None) -> dict | None:
    if not token or "." not in token:
        return None
    raw, mac = token.rsplit(".", 1)
    expected = hmac.new(_load_key(), raw.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, mac):
        return None
    token_hash = hashlib.sha256(raw.encode()).hexdigest()
    row = db.one(
        """SELECT u.* FROM user_sessions s
           JOIN users u ON u.id = s.user_id
           WHERE s.token_hash = ? AND s.expires_at > datetime('now')""",
        (token_hash,),
    )
    return dict(row) if row else None


def list_users() -> list:
    return db.query("SELECT id, email, display_name, role, last_login_at, created_at FROM users ORDER BY id")


def audit(action: str, *, actor: str = "local", entity_type: str | None = None,
          entity_id: int | None = None, detail: str = "") -> None:
    db.execute(
        """INSERT INTO audit_log(actor, action, entity_type, entity_id, detail)
           VALUES (?,?,?,?,?)""",
        (actor, action, entity_type, entity_id, (detail or "")[:800]),
    )


def auth_required() -> bool:
    if os.environ.get("DROPMASTER_REQUIRE_LOGIN") == "1":
        return True
    return users_configured()
