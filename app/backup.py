"""Sauvegarde / restauration locale.

Une sauvegarde contient :
  - la base SQLite (copie cohérente via l'API backup)
  - la clé de chiffrement (sinon les identifiants restaurés seraient illisibles)
  - un manifeste JSON

La présence de la clé dans l'archive est un choix assumé : sans elle, une
restauration perdrait tous les jetons. L'archive doit donc être protégée
comme un secret (dossier chiffré, disque externe, etc.).
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from .db import DATA_DIR, DB_PATH, connect
from .errors import log_error

BACKUP_DIR = DATA_DIR / "backups"
KEY_PATH = DATA_DIR / "secret.key"


def create_backup() -> Path:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    target = BACKUP_DIR / f"dropmaster-{stamp}.zip"

    with tempfile.TemporaryDirectory() as tmp:
        snapshot = Path(tmp) / "dropmaster.db"
        src = connect()
        dst = sqlite3.connect(snapshot)
        with dst:
            src.backup(dst)
        dst.close()
        src.close()

        manifest = {
            "app": "DROPMASTER",
            "version": 1,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "db_bytes": snapshot.stat().st_size,
        }
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(snapshot, "dropmaster.db")
            zf.writestr("manifest.json", json.dumps(manifest, indent=2))
            if KEY_PATH.exists():
                zf.write(KEY_PATH, "secret.key")

    log_error("backup", f"sauvegarde créée: {target.name}", severity="info", code="BACKUP_OK")
    return target


def list_backups() -> list[dict]:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    out = []
    for p in sorted(BACKUP_DIR.glob("*.zip"), reverse=True):
        st = p.stat()
        out.append({
            "name": p.name,
            "size": st.st_size,
            "created_at": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
        })
    return out


def restore_backup(data: bytes) -> None:
    """Restaure une archive. Une sauvegarde de sécurité est faite avant écrasement."""
    with tempfile.TemporaryDirectory() as tmp:
        zp = Path(tmp) / "upload.zip"
        zp.write_bytes(data)
        if not zipfile.is_zipfile(zp):
            raise ValueError("fichier ZIP invalide")
        with zipfile.ZipFile(zp) as zf:
            names = set(zf.namelist())
            if "dropmaster.db" not in names:
                raise ValueError("archive sans dropmaster.db")
            create_backup()  # filet de sécurité avant écrasement
            db_tmp = Path(tmp) / "dropmaster.db"
            with zf.open("dropmaster.db") as fh, open(db_tmp, "wb") as out:
                shutil.copyfileobj(fh, out)
            # vérifie que le fichier est bien une base lisible
            check = sqlite3.connect(db_tmp)
            check.execute("SELECT count(*) FROM sqlite_master")
            check.close()

            if KEY_PATH.exists():
                KEY_PATH.rename(KEY_PATH.with_suffix(".key.bak"))
            for suffix in ("-wal", "-shm"):
                p = Path(str(DB_PATH) + suffix)
                if p.exists():
                    p.unlink()
            shutil.copyfile(db_tmp, DB_PATH)
            if "secret.key" in names:
                with zf.open("secret.key") as fh:
                    KEY_PATH.write_bytes(fh.read())
                try:
                    os.chmod(KEY_PATH, 0o600)
                except OSError:
                    pass
    log_error("backup", "restauration effectuée", severity="warning", code="RESTORE_OK")
