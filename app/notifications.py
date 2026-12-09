"""Centre de notifications : déduplication, groupement, lecture.

Une alerte identique (même `dedup_key`) n'est pas réinsérée pendant une fenêtre
de refroidissement (24 h par défaut). Cela évite le spam quand une passe de
surveillance retrouve le même état toutes les 4 heures.
"""
from __future__ import annotations

from . import db

DEFAULT_COOLDOWN_HOURS = 24

SEVERITY_ORDER = {"critical": 0, "warning": 1, "info": 2}
SEVERITY_LABEL = {"critical": "Urgent", "warning": "Attention", "info": "Info"}


def notify(
    kind: str,
    severity: str,
    title: str,
    body: str = "",
    *,
    entity_type: str | None = None,
    entity_id: int | None = None,
    dedup_key: str | None = None,
    group_key: str | None = None,
    cooldown_hours: int = DEFAULT_COOLDOWN_HOURS,
) -> int | None:
    """Insère une notification, sauf doublon récent. Renvoie l'id ou None."""
    if severity not in SEVERITY_LABEL:
        severity = "info"
    if dedup_key:
        existing = db.one(
            """SELECT id FROM notifications
               WHERE dedup_key = ? AND created_at >= datetime('now', ?)
               LIMIT 1""",
            (dedup_key, f"-{int(cooldown_hours)} hours"),
        )
        if existing:
            return None
    return db.execute(
        """INSERT INTO notifications
           (kind, severity, title, body, entity_type, entity_id, dedup_key, group_key)
           VALUES (?,?,?,?,?,?,?,?)""",
        (kind, severity, title, body, entity_type, entity_id, dedup_key, group_key),
    )


def mark_read(notification_id: int) -> None:
    db.execute("UPDATE notifications SET is_read = 1 WHERE id = ?", (notification_id,))


def mark_all_read() -> int:
    row = db.one("SELECT COUNT(*) FROM notifications WHERE is_read = 0")
    db.execute("UPDATE notifications SET is_read = 1 WHERE is_read = 0")
    return int(row[0]) if row else 0


def unread_count() -> int:
    row = db.one("SELECT COUNT(*) FROM notifications WHERE is_read = 0")
    return int(row[0]) if row else 0


def list_notifications(
    *,
    unread_only: bool = False,
    severity: str | None = None,
    kind: str | None = None,
    limit: int = 200,
) -> list:
    where = []
    params: list = []
    if unread_only:
        where.append("is_read = 0")
    if severity:
        where.append("severity = ?")
        params.append(severity)
    if kind:
        where.append("kind = ?")
        params.append(kind)
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    params.append(limit)
    return db.query(
        f"SELECT * FROM notifications{clause} ORDER BY created_at DESC, id DESC LIMIT ?",
        tuple(params),
    )


def grouped_counts() -> list[dict]:
    """Alertes groupées : combien d'alertes non lues par groupe et gravité."""
    rows = db.query(
        """SELECT COALESCE(group_key, kind) AS grp, severity, COUNT(*) AS n
           FROM notifications WHERE is_read = 0
           GROUP BY grp, severity ORDER BY n DESC"""
    )
    groups: dict[str, dict] = {}
    for row in rows:
        bucket = groups.setdefault(row["grp"], {"group": row["grp"], "total": 0,
                                                "severities": {}})
        bucket["total"] += row["n"]
        bucket["severities"][row["severity"]] = row["n"]
    return sorted(groups.values(), key=lambda g: g["total"], reverse=True)
