"""Registre d'idempotence locale pour les opérations Shopify.

Objectif : ne jamais rejouer aveuglément une mutation dont le résultat est
inconnu (timeout, coupure réseau). Chaque opération est enregistrée avant
l'envoi, avec une empreinte des paramètres et un bail court.

États :
  pending   : enregistrée, pas encore envoyée (bail actif = verrou)
  sent      : requête partie, réponse non confirmée
  confirmed : succès confirmé (ou récupéré par vérification distante)
  failed    : échec définitif (userErrors)
  uncertain : résultat ambigu (timeout) — vérification distante obligatoire
"""
from __future__ import annotations

import hashlib
import json

from . import db

LEASE_SECONDS = 120


class OperationInProgress(Exception):
    """Une autre exécution détient le bail de cette opération."""


class IdempotencyMismatch(Exception):
    """Même clé réutilisée avec des paramètres différents."""


def fingerprint(params: dict) -> str:
    payload = json.dumps(params, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _row(key: str) -> dict | None:
    row = db.one(
        """SELECT *, (lease_until IS NOT NULL AND lease_until > datetime('now'))
                  AS lease_active
           FROM external_operations WHERE idempotency_key = ?""",
        (key,),
    )
    return dict(row) if row else None


def begin(key: str, operation: str, params: dict, *,
          store_id: int | None = None, provider: str = "shopify") -> dict:
    """Réserve l'opération. Lève si un bail actif existe."""
    fp = fingerprint(params)
    row = _row(key)
    if row is not None:
        if row["fingerprint"] != fp:
            raise IdempotencyMismatch(
                f"clé {key} déjà utilisée avec des paramètres différents")
        if row["state"] == "pending" and row["lease_active"]:
            raise OperationInProgress(
                f"opération {key} déjà en cours d'exécution")
        if row["state"] in ("pending", "sent", "uncertain"):
            db.execute(
                """UPDATE external_operations
                   SET lease_until = datetime('now', ?), attempts = attempts + 1,
                       updated_at = datetime('now') WHERE id = ?""",
                (f"+{LEASE_SECONDS} seconds", row["id"]),
            )
            return _row(key) or row
        return row

    db.execute(
        """INSERT INTO external_operations(
               store_id, provider, operation, idempotency_key, fingerprint,
               state, attempts, lease_until)
           VALUES (?,?,?,?,?, 'pending', 1, datetime('now', ?))""",
        (store_id, provider, operation, key, fp,
         f"+{LEASE_SECONDS} seconds"),
    )
    return _row(key) or {"idempotency_key": key, "state": "pending"}


def mark_sent(key: str) -> None:
    db.execute(
        """UPDATE external_operations
           SET state = 'sent', updated_at = datetime('now') WHERE idempotency_key = ?""",
        (key,),
    )


def confirm(key: str, *, external_id: str | None = None,
            response: dict | None = None) -> None:
    db.execute(
        """UPDATE external_operations
           SET state = 'confirmed', external_id = COALESCE(?, external_id),
               response = ?, last_error = NULL, lease_until = NULL,
               updated_at = datetime('now') WHERE idempotency_key = ?""",
        (external_id, json.dumps(response or {}, ensure_ascii=False, default=str), key),
    )


def fail(key: str, error: str) -> None:
    db.execute(
        """UPDATE external_operations
           SET state = 'failed', last_error = ?, lease_until = NULL,
               updated_at = datetime('now') WHERE idempotency_key = ?""",
        ((error or "")[:500], key),
    )


def uncertain(key: str, error: str) -> None:
    db.execute(
        """UPDATE external_operations
           SET state = 'uncertain', last_error = ?, lease_until = NULL,
               updated_at = datetime('now') WHERE idempotency_key = ?""",
        ((error or "")[:500], key),
    )


def cached_response(row: dict) -> dict:
    try:
        return json.loads(row.get("response") or "{}")
    except ValueError:
        return {}


def last_error(row: dict) -> str:
    return row.get("last_error") or "opération en échec"
