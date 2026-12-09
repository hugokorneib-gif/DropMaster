"""Journalisation applicative (fichier rotatif) + erreurs en base."""
from __future__ import annotations

import json
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .db import DATA_DIR, execute
from .security import redact

LOG_DIR = DATA_DIR / "logs"
_configured = False


def get_logger(name: str = "dropmaster") -> logging.Logger:
    global _configured
    logger = logging.getLogger(name)
    if not _configured:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            LOG_DIR / "app.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8"
        )
        handler.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)s [%(name)s] %(message)s"))
        root = logging.getLogger("dropmaster")
        root.setLevel(logging.INFO)
        root.addHandler(handler)
        _configured = True
    return logger


def log_error(
    scope: str,
    message: str,
    *,
    code: str | None = None,
    severity: str = "error",
    context: dict | None = None,
) -> None:
    """Enregistre l'erreur en base (exploitable) et dans le fichier de log."""
    safe = redact(message)
    logger = get_logger(scope)
    log_fn = {
        "info": logger.info, "warning": logger.warning,
        "critical": logger.critical,
    }.get(severity, logger.error)
    log_fn("%s %s", code or "-", safe)
    try:
        execute(
            "INSERT INTO error_logs(scope, severity, code, message, context_json) "
            "VALUES (?,?,?,?,?)",
            (scope, severity, code, safe,
             json.dumps(context or {}, ensure_ascii=False, default=str)),
        )
    except Exception:  # la base peut être indisponible : ne pas masquer l'erreur d'origine
        logger.exception("impossible d'écrire error_logs")
