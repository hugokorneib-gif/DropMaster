"""Moteur de tâches : file, priorités, tentatives, reprise, anti-concurrence.

Le scheduler ne fait que planifier : il empile des tâches et un seul worker les
exécute. Une tâche interrompue (crash, extinction) est remise en file au
démarrage, avec un compteur de tentatives pour éviter les boucles infinies.
"""
from __future__ import annotations

import json
import threading
import time
import traceback
from contextlib import closing
from datetime import datetime, timezone

from . import db, monitoring, notifications, orders, sync
from .errors import log_error

MAX_ATTEMPTS = 3
LEASE_MINUTES = 15
_lock = threading.Lock()


class TaskFailed(Exception):
    pass


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat(sep=" ")


# --------------------------------------------------------------------------
# File
# --------------------------------------------------------------------------

def enqueue(
    kind: str,
    target_type: str | None = None,
    target_id: int | None = None,
    *,
    priority: int = 100,
    payload: dict | None = None,
    run_after: str | None = None,
    dedup: bool = True,
) -> int | None:
    """Ajoute une tâche. Une tâche identique déjà en file n'est pas dupliquée."""
    if dedup:
        existing = db.one(
            """SELECT id FROM tasks
               WHERE kind = ? AND COALESCE(target_type,'') = COALESCE(?,'')
                 AND COALESCE(target_id,0) = COALESCE(?,0)
                 AND state IN ('queued','running') LIMIT 1""",
            (kind, target_type, target_id),
        )
        if existing:
            return None
    data = dict(payload or {})
    data.setdefault("max_attempts", MAX_ATTEMPTS)
    return db.execute(
        """INSERT INTO tasks(kind, target_type, target_id, priority, state,
                             attempts, run_after, payload)
           VALUES (?,?,?,?, 'queued', 0, COALESCE(?, datetime('now')), ?)""",
        (kind, target_type, target_id, priority, run_after,
         json.dumps(data, ensure_ascii=False)),
    )


def claim_next():
    """Réserve atomiquement la tâche la plus prioritaire."""
    with closing(db.connect()) as conn, conn:
        row = conn.execute(
            """SELECT * FROM tasks
               WHERE state = 'queued'
                 AND (run_after IS NULL OR run_after <= datetime('now'))
               ORDER BY priority ASC, id ASC LIMIT 1"""
        ).fetchone()
        if row is None:
            return None
        updated = conn.execute(
            """UPDATE tasks SET state = 'running', started_at = datetime('now'),
                      lease_until = datetime('now', '+%d minutes')
               WHERE id = ? AND state = 'queued'""" % LEASE_MINUTES,
            (row["id"],),
        ).rowcount
        conn.commit()
        if not updated:
            return None
        claimed = dict(row)
        claimed["state"] = "running"
        return claimed


def recover_interrupted() -> int:
    """Remet en file les tâches restées 'running' après un arrêt brutal."""
    rows = db.query("SELECT * FROM tasks WHERE state = 'running'")
    recovered = 0
    for row in rows:
        row = dict(row)
        attempts = int(row["attempts"] or 0) + 1
        payload = _payload(row)
        max_attempts = int(payload.get("max_attempts") or MAX_ATTEMPTS)
        state = "queued" if attempts < max_attempts else "failed"
        db.execute(
            """UPDATE tasks SET state = ?, attempts = ?, started_at = NULL,
                      lease_until = NULL, run_after = datetime('now'),
                      last_error = ? WHERE id = ?""",
            (state, attempts, "tâche interrompue, reprise au démarrage", row["id"]),
        )
        _log_run(row, "failed" if state == "failed" else "done",
                 "reprise après interruption", 0)
        recovered += 1
    return recovered


def recover_expired() -> int:
    """Reprend les tâches 'running' dont le bail a expiré (crash pendant l'exécution)."""
    rows = db.query(
        """SELECT * FROM tasks
           WHERE state = 'running'
             AND (lease_until IS NULL OR lease_until < datetime('now'))"""
    )
    recovered = 0
    for row in rows:
        row = dict(row)
        attempts = int(row["attempts"] or 0) + 1
        payload = _payload(row)
        max_attempts = int(payload.get("max_attempts") or MAX_ATTEMPTS)
        state = "queued" if attempts < max_attempts else "failed"
        db.execute(
            """UPDATE tasks SET state = ?, attempts = ?, started_at = NULL,
                      lease_until = NULL, run_after = datetime('now'),
                      last_error = ? WHERE id = ?""",
            (state, attempts, "bail expiré, tâche reprise", row["id"]),
        )
        _log_run(row, "failed" if state == "failed" else "done",
                 "bail expiré", 0)
        recovered += 1
    return recovered


def plan_due_tasks() -> dict:
    suppliers = 0
    for supplier in monitoring.suppliers_due():
        if enqueue("supplier_check", "supplier", supplier["id"], priority=20):
            suppliers += 1
    stores = 0
    for store in sync.stores_due():
        if enqueue("store_sync", "store", store["id"], priority=30):
            stores += 1
    order_stores = 0
    for store in orders.stores_due_orders():
        if enqueue("order_sync", "store", store["id"], priority=25):
            order_stores += 1
    trend_refresh = 1 if enqueue("trend_refresh", priority=60) else 0
    watchlist_scan = 1 if enqueue("trend_watchlist_scan", priority=65) else 0
    return {"suppliers": suppliers, "stores": stores, "orders": order_stores,
            "trends": trend_refresh, "trend_watchlists": watchlist_scan}


# --------------------------------------------------------------------------
# Exécution
# --------------------------------------------------------------------------

def execute_pending(limit: int = 5) -> list[dict]:
    """Exécute les tâches dues, une seule à la fois (verrou global)."""
    results = []
    if not _lock.acquire(blocking=False):
        return [{"skipped": "exécution déjà en cours"}]
    try:
        for _ in range(max(1, limit)):
            task = claim_next()
            if task is None:
                break
            results.append(_execute(task))
    finally:
        _lock.release()
    return results


def run_task(task_id: int, *, reset_attempts: bool = True) -> dict:
    """Exécution manuelle (bouton). Remet la tâche en file si besoin."""
    task = db.one("SELECT * FROM tasks WHERE id = ?", (task_id,))
    if task is None:
        raise ValueError("tâche inconnue")
    db.execute(
        """UPDATE tasks SET state = 'queued', run_after = datetime('now'),
                  last_error = NULL, attempts = ?, finished_at = NULL
           WHERE id = ?""",
        (0 if reset_attempts else task["attempts"], task_id),
    )
    with _lock:
        claimed = claim_next()
    if claimed is None:
        return {"skipped": "aucune tâche exécutable"}
    return _execute(claimed)


def _execute(task: dict) -> dict:
    started = time.monotonic()
    payload = _payload(task)
    kind = task["kind"]
    try:
        report = _dispatch(kind, task)
        ok = getattr(report, "ok", True)
        message = _message(report)
        if not ok:
            raise TaskFailed(message or "opération en échec")
        state = "simulated" if getattr(report, "simulation", False) else "done"
        db.execute(
            """UPDATE tasks SET state = 'done', finished_at = datetime('now'),
                      lease_until = NULL, last_error = NULL WHERE id = ?""",
            (task["id"],),
        )
        _log_run(task, state, message, int((time.monotonic() - started) * 1000))
        return {"task_id": task["id"], "state": "done", "message": message}
    except Exception as exc:
        duration = int((time.monotonic() - started) * 1000)
        attempts = int(task["attempts"] or 0) + 1
        max_attempts = int(payload.get("max_attempts") or MAX_ATTEMPTS)
        error = f"{type(exc).__name__}: {exc}"[:800]
        if attempts >= max_attempts:
            db.execute(
                """UPDATE tasks SET state = 'failed', attempts = ?, finished_at = datetime('now'),
                          lease_until = NULL, last_error = ? WHERE id = ?""",
                (attempts, error, task["id"]),
            )
            notifications.notify(
                "task_failed", "warning", "Tâche en échec définitif",
                f"{kind} #{task.get('target_id') or ''} : {error}. "
                f"{attempts} tentative(s).",
                entity_type="task", entity_id=task["id"],
                dedup_key=f"task_failed:{task['id']}",
                group_key="tasks",
            )
        else:
            backoff = attempts * attempts
            db.execute(
                """UPDATE tasks SET state = 'queued', attempts = ?,
                          run_after = datetime('now', ?), last_error = ?,
                          started_at = NULL, lease_until = NULL WHERE id = ?""",
                (attempts, f"+{backoff} minutes", error, task["id"]),
            )
        log_error("task", f"{kind} #{task['id']}: {exc}", code="TASK_FAIL",
                  context={"task_id": task["id"], "attempts": attempts,
                           "trace": traceback.format_exc(limit=3)})
        _log_run(task, "failed", error, duration)
        return {"task_id": task["id"], "state": "failed", "message": error,
                "attempts": attempts}


def _dispatch(kind: str, task: dict):
    target_id = task.get("target_id")
    payload = _payload(task)
    if kind == "supplier_check":
        return monitoring.check_supplier(int(target_id), dry_run=bool(payload.get("dry_run")))
    if kind == "store_pull":
        return sync.pull_store(int(target_id), dry_run=bool(payload.get("dry_run")))
    if kind == "store_push":
        return sync.push_store(int(target_id), dry_run=payload.get("dry_run"))
    if kind == "store_sync":
        pull = sync.pull_store(int(target_id), dry_run=bool(payload.get("dry_run")))
        if not pull.ok:
            return pull
        settings = sync.get_settings(int(target_id))
        if not settings["auto_apply"]:
            return pull
        push = sync.push_store(int(target_id), dry_run=payload.get("dry_run"))
        push.pulled = pull.pulled
        push.drifted = pull.drifted
        push.manual = pull.manual
        push.missing = pull.missing
        push.errors += pull.errors
        push.ok = push.ok and pull.ok
        return push
    if kind == "connection_repair":
        return sync.repair_connection(int(target_id))
    if kind == "order_sync":
        return orders.import_orders(int(target_id),
                                    full=bool(payload.get("full")))
    if kind == "trend_refresh":
        from .research import trend_service
        return trend_service.run_all()
    if kind == "trend_watchlist_scan":
        from .research import trend_service
        trend_service.scan_watchlists()
        return {"ok": True, "message": "Analyse des watchlists terminée."}
    raise TaskFailed(f"type de tâche inconnu: {kind}")


def _payload(task) -> dict:
    try:
        raw = task["payload"] if not isinstance(task, dict) else task.get("payload")
    except (KeyError, IndexError, TypeError):
        raw = None
    try:
        data = json.loads(raw or "{}")
        return data if isinstance(data, dict) else {}
    except (ValueError, TypeError):
        return {}


def _message(report) -> str:
    if report is None:
        return ""
    if hasattr(report, "messages"):
        messages = list(getattr(report, "messages") or [])
        return "; ".join(messages[:5])[:900]
    if hasattr(report, "message"):
        return str(report.message)[:900]
    if isinstance(report, dict):
        if report.get("message"):
            return str(report["message"])[:900]
        if "analysed" in report:
            return (f"{report.get('analysed', 0)} produit(s) analysé(s), "
                    f"{report.get('created', 0)} snapshot(s), "
                    f"{report.get('errors', 0)} erreur(s)")
    return ""


def _log_run(task: dict, state: str, message: str, duration_ms: int) -> None:
    db.execute(
        """INSERT INTO task_runs(task_id, kind, target_type, target_id, state,
                                 message, duration_ms)
           VALUES (?,?,?,?,?,?,?)""",
        (task["id"], task["kind"], task.get("target_type"), task.get("target_id"),
         state, (message or "")[:900], duration_ms),
    )


# --------------------------------------------------------------------------
# Statistiques / UI
# --------------------------------------------------------------------------

def stats() -> dict:
    rows = db.query("SELECT state, COUNT(*) AS n FROM tasks GROUP BY state")
    counts = {row["state"]: row["n"] for row in rows}
    row = db.one(
        """SELECT COUNT(*) AS n FROM task_runs
           WHERE state = 'failed' AND created_at >= datetime('now','-1 day')"""
    )
    return {
        "queued": counts.get("queued", 0),
        "running": counts.get("running", 0),
        "done": counts.get("done", 0),
        "failed": counts.get("failed", 0),
        "cancelled": counts.get("cancelled", 0),
        "failed_24h": row["n"] if row else 0,
    }


def list_tasks(limit: int = 100) -> list:
    return db.query(
        """SELECT * FROM tasks
           ORDER BY CASE state WHEN 'running' THEN 0 WHEN 'queued' THEN 1 ELSE 2 END,
                    priority, id DESC LIMIT ?""",
        (limit,),
    )


def list_runs(limit: int = 100) -> list:
    return db.query(
        "SELECT * FROM task_runs ORDER BY id DESC LIMIT ?", (limit,)
    )
