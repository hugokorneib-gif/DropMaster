"""Tests sauvegarde / restauration."""
from __future__ import annotations

import io
import sqlite3
import zipfile
from contextlib import closing
from datetime import datetime, timezone

from cryptography.exceptions import InvalidTag
from fastapi.testclient import TestClient
import pytest

from app import backup, db, security
from app.main import app


def setup_module():
    db.init_db()


def test_creation_sauvegarde():
    security.encrypt("backup-test")
    path = backup.create_backup()
    assert path.exists()
    zip_bytes = backup._extract_zip_bytes(path.read_bytes())
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        names = set(zf.namelist())
    assert "dropmaster.db" in names
    assert "manifest.json" in names
    assert "secret.key" in names
    assert any(b["name"] == path.name for b in backup.list_backups())


def test_telechargement_accepte_les_archives_chiffrees():
    path = backup.create_backup()

    response = TestClient(app).get(f"/backup/download/{path.name}")

    assert response.status_code == 200
    assert response.content == path.read_bytes()


def test_creation_ne_remplace_jamais_une_sauvegarde_existante(monkeypatch):
    class FixedDateTime:
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 1, 1, tzinfo=timezone.utc)

    monkeypatch.setattr(backup, "datetime", FixedDateTime)
    first = backup.create_backup()
    original = first.read_bytes()
    second = backup.create_backup()

    assert second != first
    assert first.read_bytes() == original
    assert second.exists()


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


def test_sauvegarde_portable_avec_phrase_secrete_independante(tmp_path, monkeypatch):
    monkeypatch.setenv("DROPMASTER_BACKUP_PASSPHRASE", "restore-on-another-machine")
    blob = security.encrypt_bytes(b"portable backup")
    monkeypatch.setenv("DROPMASTER_BACKUP_PASSPHRASE", "wrong passphrase")
    with pytest.raises(InvalidTag):
        security.decrypt_bytes(blob)

    monkeypatch.setenv("DROPMASTER_BACKUP_PASSPHRASE", "restore-on-another-machine")
    monkeypatch.delenv("DROPMASTER_KEY", raising=False)
    monkeypatch.setattr(security, "KEY_PATH", tmp_path / "missing-secret.key")
    assert security.decrypt_bytes(blob) == b"portable backup"


def test_copie_externe_refuse_sans_cle_independante(monkeypatch, tmp_path):
    monkeypatch.setenv("DROPMASTER_BACKUP_COPY", str(tmp_path / "offsite"))
    monkeypatch.delenv("DROPMASTER_BACKUP_PASSPHRASE", raising=False)
    with pytest.raises(ValueError, match="PASSPHRASE"):
        backup.create_backup()


def test_copie_externe_refuse_une_archive_en_clair(monkeypatch, tmp_path):
    monkeypatch.setenv("DROPMASTER_BACKUP_COPY", str(tmp_path / "offsite"))
    monkeypatch.setenv("DROPMASTER_BACKUP_PASSPHRASE", "independent-key")
    with pytest.raises(ValueError, match="chiffrée"):
        backup.create_backup(encrypted=False)


def test_copie_externe_est_dechiffrable_avec_la_phrase_independante(
        monkeypatch, tmp_path):
    offsite = tmp_path / "external"
    monkeypatch.setenv("DROPMASTER_BACKUP_COPY", str(offsite))
    monkeypatch.setenv("DROPMASTER_BACKUP_PASSPHRASE", "portable-recovery-key")

    local_backup = backup.create_backup()
    copied_backup = offsite / local_backup.name
    restored_bytes = security.decrypt_bytes(copied_backup.read_bytes())

    assert copied_backup.read_bytes() == local_backup.read_bytes()
    assert zipfile.is_zipfile(io.BytesIO(restored_bytes))
