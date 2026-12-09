"""Règles d'automatisation locales. Aucune action d'achat n'est déclenchée."""
from __future__ import annotations

import json

from . import db, notifications


def list_rules() -> list:
    return db.query("SELECT * FROM automation_rules ORDER BY id DESC")


def create_rule(name: str, trigger_kind: str, conditions: dict, actions: list,
                *, scope_type=None, scope_id=None) -> int:
    return db.execute(
        """INSERT INTO automation_rules(name, is_active, trigger_type,
                                       trigger_kind, conditions, actions,
                                       scope_type, scope_id)
           VALUES (?, 1, ?, ?, ?, ?, ?, ?)""",
        (name.strip(), trigger_kind, trigger_kind,
         json.dumps(conditions or {}), json.dumps(actions or []),
         scope_type, scope_id),
    )


def toggle(rule_id: int, enabled: bool) -> None:
    value = 1 if enabled else 0
    db.execute(
        "UPDATE automation_rules SET enabled = ?, is_active = ? WHERE id = ?",
        (value, value, rule_id),
    )


def _match(rule: dict, event: dict) -> bool:
    if rule.get("scope_type") and rule.get("scope_id"):
        if event.get(rule["scope_type"] + "_id") not in {rule["scope_id"], str(rule["scope_id"])}:
            return False
    try:
        conditions = json.loads(rule["conditions"] or "{}")
    except ValueError:
        conditions = {}
    min_pct = conditions.get("min_price_increase_pct")
    if min_pct is not None:
        if float(event.get("delta_pct") or 0) < float(min_pct):
            return False
    if conditions.get("blocked_only") and not event.get("blocked"):
        return False
    return True


def _apply(rule: dict, event: dict) -> str:
    try:
        actions = json.loads(rule["actions"] or "[]")
    except ValueError:
        actions = []
    messages = []
    for action in actions:
        kind = action.get("kind")
        if kind == "notify":
            notifications.notify(
                "automation", action.get("severity") or "warning",
                action.get("title") or rule["name"],
                action.get("body") or json.dumps(event, ensure_ascii=False)[:400],
                entity_type=event.get("entity_type"),
                entity_id=event.get("entity_id"),
                dedup_key=f"auto:{rule['id']}:{event.get('dedup') or event.get('entity_id')}",
                group_key="automation",
            )
            messages.append("notification")
        elif kind == "watch_product" and event.get("product_id"):
            db.execute(
                """INSERT OR IGNORE INTO supplier_watchlist
                   (supplier_id, supplier_product_id, research_product_id, reason)
                   VALUES (?,?,?,?)""",
                (event.get("supplier_id") or 0, event.get("supplier_product_id") or 0,
                 None, rule["name"]),
            )
            messages.append("watchlist")
        else:
            messages.append(f"action ignorée: {kind}")
    return ", ".join(messages) or "aucune action"


def handle_event(trigger_kind: str, event: dict) -> int:
    applied = 0
    for rule in db.query(
        "SELECT * FROM automation_rules WHERE enabled = 1 AND trigger_kind = ?",
        (trigger_kind,),
    ):
        if not _match(dict(rule), event):
            continue
        message = _apply(dict(rule), event)
        db.execute(
            """INSERT INTO automation_runs(rule_id, state, message, payload)
               VALUES (?,?,?,?)""",
            (rule["id"], "done", message,
             json.dumps(event, ensure_ascii=False)[:1500]),
        )
        db.execute(
            "UPDATE automation_rules SET last_run_at = datetime('now') WHERE id = ?",
            (rule["id"],),
        )
        applied += 1
    return applied


def run_due() -> dict:
    due = db.query(
        """SELECT * FROM scheduled_publications
           WHERE state = 'queued' AND run_at <= datetime('now')"""
    )
    processed = 0
    for row in due:
        db.execute(
            """UPDATE scheduled_publications SET state = 'failed',
                      last_error = 'publication boutique non validée en production'
               WHERE id = ?""",
            (row["id"],),
        )
        processed += 1
    return {"ok": True, "processed": processed,
            "message": f"{processed} publication(s) arrivée(s) à échéance, non poussées."}


def runs(limit: int = 50) -> list:
    return db.query("SELECT * FROM automation_runs ORDER BY id DESC LIMIT ?", (limit,))
