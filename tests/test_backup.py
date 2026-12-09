"""Tests sauvegarde / restauration."""
from __future__ import annotations

import io
import sqlite3
import zipfile
from contextlib import closing

from app import backup, db, security


def setup_module():
    db.init_db()


def test_creation_sauvegarde():
    security.encrypt("backup-test")
    path = backup.create_backup()
    assert path.exists()
    with zipfile.ZipFile(path) as zf:
        names = set(zf.namelist())
    assert "dropmaster.db" in names
    assert "manifest.json" in names
    assert "secret.key" in names
    assert any(b["name"] == path.name for b in backup.list_backups())


def test_restauration_reussit_et_preserve_la_cle():
    security.encrypt("restore-test")
    key = security.KEY_PATH.read_bytes()
    path = backup.create_backup()

    backup.restore_backup(path.read_bytes())

    assert security.KEY_PATH.read_bytes() == key
    with closing(sqlite3.connect(db.DB_PATH)) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_restauration_refuse_zip_invalide():
    try:
        backup.restore_backup(b"pas un zip")
    except ValueError as exc:
        assert "ZIP" in str(exc)
    else:
        raise AssertionError("un fichier non ZIP aurait dû être refusé")


def test_restauration_zip_sans_base():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("autre.txt", "x")
    try:
        backup.restore_backup(buf.getvalue())
    except ValueError as exc:
        assert "dropmaster.db" in str(exc)
    else:
        raise AssertionError("une archive sans base aurait dû être refusée")
