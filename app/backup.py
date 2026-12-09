"""Sauvegarde / restauration locale.

Une sauvegarde contient :
  - la base SQLite (copie cohérente via l'API backup)
  - la clé de chiffrement (sinon les identifiants restaurés seraient illisibles)
  - un manifeste JSON

L'archive ZIP est ensuite chiffrée en AES-256-GCM (fichier ``.enc``).
Les anciennes archives ``.zip`` en clair restent restaurables.
Une copie optionnelle est écrite dans ``DROPMASTER_BACKUP_COPY`` s'il est défini.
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
from .security import decrypt_bytes, encrypt_bytes, is_encrypted_blob

BACKUP_DIR = DATA_DIR / "backups"
KEY_PATH = DATA_DIR / "secret.key"


def _offsite_dir() -> Path | None:
    raw = (os.environ.get("DROPMASTER_BACKUP_COPY") or "").strip()
    if not raw:
        return None
    path = Path(raw)
    path.mkdir(parents=True, exist_ok=True)
    return path


def create_backup(*, encrypted: bool = True) -> Path:
    if os.environ.get("DROPMASTER_BACKUP_COPY") and not encrypted:
        raise ValueError("une copie externe doit rester chiffrée")
    if (os.environ.get("DROPMASTER_BACKUP_COPY", "").strip()
            and not os.environ.get("DROPMASTER_BACKUP_PASSPHRASE")):
        raise ValueError(
            "DROPMASTER_BACKUP_PASSPHRASE est requise pour une copie externe portable"
        )
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    offsite = _offsite_dir()
    base_stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    stamp = base_stamp
    collision = 0
    while ((BACKUP_DIR / f"dropmaster-{stamp}.{'enc' if encrypted else 'zip'}").exists()
           or (offsite is not None
               and (offsite / f"dropmaster-{stamp}.{'enc' if encrypted else 'zip'}").exists())):
        collision += 1
        stamp = f"{base_stamp}-{collision:02d}"
    zip_name = f"dropmaster-{stamp}.zip"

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
            "version": 2,
            "encrypted": bool(encrypted),
            "created_at": datetime.now(timezone.utc).isoformat(),
            "db_bytes": snapshot.stat().st_size,
        }
        zip_path = Path(tmp) / zip_name
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(snapshot, "dropmaster.db")
            zf.writestr("manifest.json", json.dumps(manifest, indent=2))
            if KEY_PATH.exists():
                zf.write(KEY_PATH, "secret.key")

        payload = zip_path.read_bytes()
        if encrypted:
            target = BACKUP_DIR / f"dropmaster-{stamp}.enc"
            stored = encrypt_bytes(payload)
        else:
            target = BACKUP_DIR / zip_name
            stored = payload
        with target.open("xb") as fh:
            fh.write(stored)

    if offsite is not None:
        offsite_target = offsite / target.name
        with target.open("rb") as source, offsite_target.open("xb") as destination:
            shutil.copyfileobj(source, destination)
        shutil.copystat(target, offsite_target)
        log_error("backup", f"copie externe: {offsite / target.name}",
                  severity="info", code="BACKUP_COPY")

    log_error("backup", f"sauvegarde créée: {target.name}",
              severity="info", code="BACKUP_OK")
    return target


def list_backups() -> list[dict]:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    out = []
    for p in sorted(BACKUP_DIR.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
        if p.suffix.lower() not in {".zip", ".enc"} or not p.is_file():
            continue
        st = p.stat()
        out.append({
            "name": p.name,
            "size": st.st_size,
            "encrypted": p.suffix.lower() == ".enc",
            "created_at": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
        })
    return out


def _extract_zip_bytes(data: bytes) -> bytes:
    if is_encrypted_blob(data):
        return decrypt_bytes(data)
    return data


def restore_backup(data: bytes) -> None:
    """Restaure une archive. Une sauvegarde de sécurité est faite avant écrasement."""
    zip_bytes = _extract_zip_bytes(data)
    with tempfile.TemporaryDirectory() as tmp:
        zp = Path(tmp) / "upload.zip"
        zp.write_bytes(zip_bytes)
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
