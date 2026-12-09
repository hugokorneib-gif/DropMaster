"""Tests chiffrement, masquage et rédaction des secrets."""
from __future__ import annotations

import base64

from app import db
from app.security import decrypt, encrypt, mask, redact


def setup_module():
    db.init_db()


def test_chiffrement_aller_retour():
    token = "shpat_abcdef1234567890SECRET"
    enc = encrypt(token)
    assert enc != token
    assert token not in enc
    assert decrypt(enc) == token


def test_chiffrement_aleatoire():
    assert encrypt("meme-valeur") != encrypt("meme-valeur")


def test_cle_32_octets():
    key = db.DATA_DIR / "secret.key"
    assert key.exists()
    assert len(key.read_bytes()) == 32


def test_masquage():
    assert mask("") == "—"
    assert mask("abc") == "•••"
    masked = mask("shpat_1234567890abcdef")
    assert "…" in masked
    assert "1234567890" not in masked


def test_redaction_jetons():
    msg = "erreur avec shpat_abcdef1234567890 et Bearer abcdef123456XYZ"
    out = redact(msg)
    assert "shpat_abcdef1234567890" not in out
    assert "abcdef123456XYZ" not in out
    assert "[redacted]" in out


def test_jeton_jamais_en_clair_dans_le_stockage():
    db.execute("INSERT OR IGNORE INTO stores(name, channel) VALUES ('T', 'shopify')")
    store = db.one("SELECT id FROM stores WHERE name='T'")
    secret = "shpat_supersecretvalue_0123456789"
    enc = encrypt(secret)
    db.execute(
        "INSERT OR REPLACE INTO store_credentials(store_id, kind, secret_enc) VALUES (?,?,?)",
        (store["id"], "api_token", enc),
    )
    row = db.one("SELECT secret_enc FROM store_credentials WHERE store_id=? AND kind='api_token'",
                 (store["id"],))
    assert secret not in row["secret_enc"]
    assert decrypt(row["secret_enc"]) == secret
