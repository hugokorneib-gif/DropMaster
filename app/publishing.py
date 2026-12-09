"""Publications programmées : file locale, envoi boutique encore non poussé."""
from __future__ import annotations

from . import db
from . import automation


def schedule(product_id: int, run_at: str, store_id: int | None = None) -> int:
    return db.execute(
        """INSERT INTO scheduled_publications(product_id, store_id, run_at)
           VALUES (?,?,?)""",
        (product_id, store_id, run_at),
    )


def list_jobs() -> list:
    return db.query(
        """SELECT sp.*, p.title
           FROM scheduled_publications sp
           JOIN products p ON p.id = sp.product_id
           ORDER BY sp.run_at"""
    )


def run_due() -> dict:
    return automation.run_due()
