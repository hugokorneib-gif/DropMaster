"""Protection des données personnelles des commandes.

Les coordonnées de livraison (nom, adresse, téléphone, e-mail) sont chiffrées
en AES-256-GCM avant stockage. Aucune de ces valeurs ne doit être écrite dans
les logs : `log_error` ne reçoit que des identifiants internes.
"""
from __future__ import annotations

import json

from .security import decrypt, encrypt

PII_FIELDS = (
    "name", "first_name", "last_name", "company", "address1", "address2",
    "city", "zip", "province", "country", "country_code", "phone", "email",
)


def encrypt_address(address: dict | None) -> str:
    """Sérialise puis chiffre l'adresse. Renvoie '' si aucune adresse."""
    data = {k: (address or {}).get(k) for k in PII_FIELDS if (address or {}).get(k)}
    if not data:
        return ""
    return encrypt(json.dumps(data, ensure_ascii=False))


def decrypt_address(token: str | None) -> dict:
    if not token:
        return {}
    try:
        return json.loads(decrypt(token))
    except Exception:
        return {}


def shipping_summary(address: dict) -> str:
    """Résumé lisible, sans données sensibles superflues."""
    parts = [
        address.get("name") or " ".join(
            filter(None, [address.get("first_name"), address.get("last_name")])
        ),
        address.get("address1"),
        address.get("address2"),
        " ".join(
            filter(None, [address.get("zip"), address.get("city")])
        ),
        address.get("country"),
    ]
    return ", ".join(p for p in parts if p)


def missing_address_fields(address: dict) -> list[str]:
    missing = []
    for field, label in (
        ("name", "nom"),
        ("address1", "adresse"),
        ("city", "ville"),
        ("zip", "code postal"),
        ("country", "pays"),
    ):
        if field == "name":
            has = address.get("name") or (
                address.get("first_name") or address.get("last_name")
            )
        else:
            has = address.get(field)
        if not has:
            missing.append(label)
    return missing


def mask_email(email: str | None) -> str:
    if not email:
        return "—"
    local, _, domain = str(email).partition("@")
    if not domain:
        return "•••"
    return f"{local[:1]}…@{domain}"
