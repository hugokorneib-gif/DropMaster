"""Centre de support local : tickets, notes, réponses enregistrées."""
from __future__ import annotations

from . import db


def list_tickets(status: str | None = None) -> list:
    if status:
        return db.query(
            "SELECT * FROM support_tickets WHERE status = ? ORDER BY id DESC",
            (status,),
        )
    return db.query("SELECT * FROM support_tickets ORDER BY id DESC LIMIT 200")


def create_ticket(subject: str, *, store_id=None, order_id=None, channel="",
                  customer_name="", priority="normal", notes="") -> int:
    return db.execute(
        """INSERT INTO support_tickets(store_id, order_id, channel, subject,
                                       customer_name, priority, notes)
           VALUES (?,?,?,?,?,?,?)""",
        (store_id or None, order_id or None, channel or None, subject.strip(),
         customer_name.strip() or None, priority, notes.strip() or None),
    )


def get_ticket(ticket_id: int) -> dict | None:
    row = db.one("SELECT * FROM support_tickets WHERE id = ?", (ticket_id,))
    if row is None:
        return None
    data = dict(row)
    data["messages"] = [dict(m) for m in db.query(
        "SELECT * FROM support_messages WHERE ticket_id = ? ORDER BY id",
        (ticket_id,),
    )]
    return data


def add_message(ticket_id: int, body: str, direction: str = "out") -> int:
    if direction not in {"in", "out", "note"}:
        raise ValueError("direction inconnue")
    msg_id = db.execute(
        """INSERT INTO support_messages(ticket_id, direction, body)
           VALUES (?,?,?)""",
        (ticket_id, direction, body.strip()),
    )
    db.execute(
        "UPDATE support_tickets SET updated_at = datetime('now') WHERE id = ?",
        (ticket_id,),
    )
    return msg_id


def set_status(ticket_id: int, status: str) -> None:
    if status not in {"open", "pending", "waiting", "resolved", "closed"}:
        raise ValueError("statut inconnu")
    db.execute(
        "UPDATE support_tickets SET status = ?, updated_at = datetime('now') WHERE id = ?",
        (status, ticket_id),
    )


def canned() -> list:
    return db.query("SELECT * FROM canned_replies ORDER BY id")


def add_canned(title: str, body: str, language: str = "fr") -> int:
    return db.execute(
        "INSERT INTO canned_replies(title, body, language) VALUES (?,?,?)",
        (title.strip(), body.strip(), language),
    )


def stats() -> dict:
    row = db.one(
        "SELECT COUNT(*) total, SUM(CASE WHEN status IN ('open','pending') THEN 1 ELSE 0 END) open "
        "FROM support_tickets"
    )
    return {"total": int(row["total"] or 0) if row else 0,
            "open": int(row["open"] or 0) if row else 0}
