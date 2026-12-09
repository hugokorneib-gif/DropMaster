"""Ordonnanceur local : planifie les trois boucles, exécute une tâche à la fois.

Aucune dépendance externe. Le thread est démarré avec l'application et arrêté
proprement. `DROPMASTER_SCHEDULER=0` le désactive (tests).
"""
from __future__ import annotations

import os
import threading

from . import db, tasks
from .errors import get_logger

DEFAULT_TICK_SECONDS = 20
_thread: threading.Thread | None = None
_stop = threading.Event()
_state = {"tick": 0, "last_tick": None, "last_plan": None, "last_error": None}


def start(interval_seconds: int | None = None) -> bool:
    global _thread
    if os.environ.get("DROPMASTER_SCHEDULER", "1") == "0":
        return False
    if _thread and _thread.is_alive():
        return False
    tick = int(interval_seconds or os.environ.get("DROPMASTER_TICK",
                                                  DEFAULT_TICK_SECONDS))
    _stop.clear()
    _thread = threading.Thread(target=_loop, args=(max(2, tick),),
                               name="dropmaster-scheduler", daemon=True)
    _thread.start()
    return True


def stop() -> None:
    _stop.set()
    if _thread:
        _thread.join(timeout=5)


def is_running() -> bool:
    return bool(_thread and _thread.is_alive())


def status() -> dict:
    return {"running": is_running(), "tick_seconds": _state["tick"],
            "last_tick": _state["last_tick"], "last_plan": _state["last_plan"],
            "last_error": _state["last_error"]}


def _loop(interval: int) -> None:
    logger = get_logger("scheduler")
    _state["tick"] = interval
    while not _stop.is_set():
        try:
            tasks.recover_expired()
            _state["last_plan"] = tasks.plan_due_tasks()
            tasks.execute_pending(limit=3)
            row = db.one("SELECT datetime('now') AS t")
            _state["last_tick"] = row["t"] if row else None
            _state["last_error"] = None
        except Exception as exc:  # le scheduler ne doit jamais mourir
            _state["last_error"] = f"{type(exc).__name__}: {exc}"
            logger.exception("tick scheduler")
        _stop.wait(interval)
