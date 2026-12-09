"""Tests sauvegarde / restauration."""
from __future__ import annotations

import io
import zipfile

from app import backup, db


def setup_module():
    db.init_db()


def test_creation_sauvegarde():
    path = backup.create_backup()
    assert path.exists()
    with zipfile.ZipFile(path) as zf:
        names = set(zf.namelist())
    assert "dropmaster.db" in names
    assert "manifest.json" in names
    assert "secret.key" in names
    assert any(b["name"] == path.name for b in backup.list_backups())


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
