"""Tests d'intégration HTTP (TestClient)."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import __version__, db
from app.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app, base_url="http://127.0.0.1:8010") as c:
        yield c


def test_dashboard(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "DROPMASTER" in r.text
    assert "Produits actifs" in r.text


def test_health(client):
    data = client.get("/api/health").json()
    assert data["ok"] is True
    assert data["version"] == __version__


def test_mutation_refusee_pour_une_origine_externe(client):
    response = client.post(
        "/backup/create",
        headers={"Origin": "http://attacker.example",
                 "Sec-Fetch-Site": "cross-site"},
    )
    assert response.status_code == 403


def test_creation_fournisseur(client):
    r = client.post("/suppliers", data={
        "name": "AliExpress", "slug": "aliexpress", "connector_type": "csv",
        "country": "CN", "api_key": "cle-secrete-123456", "notes": "",
    }, follow_redirects=False)
    assert r.status_code == 303
    supplier = db.one("SELECT * FROM suppliers WHERE slug='aliexpress'")
    assert supplier is not None
    cred = db.one("SELECT * FROM supplier_credentials WHERE supplier_id=?", (supplier["id"],))
    assert cred is not None and "cle-secrete-123456" not in cred["secret_enc"]


def test_creation_boutique_jeton_chiffre(client):
    r = client.post("/stores", data={
        "name": "WattUrban", "channel": "shopify",
        "domain": "watturban.myshopify.com", "currency": "EUR",
        "token": "shpat_testtoken_abcdef123456", "kind": "api_token",
    }, follow_redirects=False)
    assert r.status_code == 303
    store = db.one("SELECT * FROM stores WHERE name='WattUrban'")
    cred = db.one("SELECT * FROM store_credentials WHERE store_id=?", (store["id"],))
    assert cred["secret_enc"] != "shpat_testtoken_abcdef123456"
    assert "shpat_testtoken_abcdef123456" not in cred["secret_enc"]


def test_page_boutiques_ne_divulgue_pas_le_jeton(client):
    r = client.get("/stores")
    assert r.status_code == 200
    assert "shpat_testtoken_abcdef123456" not in r.text


def test_import_csv_http(client):
    supplier = db.one("SELECT * FROM suppliers WHERE slug='aliexpress'")
    csv_data = (
        "external_id;title;cost;shipping;sold\n"
        "AE-HTTP-1;Manchons guidon;7.59;2.50;317\n"
        "AE-HTTP-2;Rétroviseur 360;10.79;0;110\n"
    )
    r = client.post(
        "/import",
        data={"supplier_id": str(supplier["id"]), "mapping": ""},
        files={"file": ("produits.csv", csv_data.encode("utf-8"), "text/csv")},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert "/import/" in r.headers["location"]

    job = db.one("SELECT * FROM import_jobs ORDER BY id DESC LIMIT 1")
    assert job["created_rows"] == 2
    assert job["state"] == "done"

    detail = client.get(f"/import/{job['id']}")
    assert detail.status_code == 200
    assert "Manchons guidon" in detail.text


def test_page_produits_et_export(client):
    r = client.get("/products")
    assert r.status_code == 200
    assert "Manchons guidon" in r.text

    exp = client.get("/export/shopify.csv")
    assert exp.status_code == 200
    assert "Handle,Title" in exp.text
    assert "manchons-guidon" in exp.text


def test_simulateur_autods(client):
    r = client.post("/pricing/simulate", data={
        "cost": "20", "margin_pct": "10", "profit_fixed": "5",
        "fee_pct": "15", "fee_fixed": "0", "min_margin_pct": "0",
        "round_mode": "none",
    })
    assert r.status_code == 200
    assert "31,76" in r.text


def test_mapping_json_invalide(client):
    supplier = db.one("SELECT * FROM suppliers WHERE slug='aliexpress'")
    r = client.post(
        "/import",
        data={"supplier_id": str(supplier["id"]), "mapping": "{pas du json"},
        files={"file": ("x.csv", b"a;b\n1;2\n", "text/csv")},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert "err=" in r.headers["location"]


def test_csv_template(client):
    r = client.get("/import/template.csv")
    assert r.status_code == 200
    assert "external_id" in r.text


def test_logs_erreurs_exploitables(client):
    db.execute(
        "INSERT INTO error_logs(scope, severity, code, message) "
        "VALUES ('test','error','T1','erreur de test')"
    )
    r = client.get("/errors")
    assert r.status_code == 200
    assert "erreur de test" in r.text


@pytest.mark.parametrize("path,title", [
    ("/finance", "Finance"),
    ("/ads", "Ads Intelligence"),
    ("/assistant", "Assistant IA"),
    ("/studio", "AI Studio"),
    ("/support", "Support"),
    ("/automation", "Automatisations"),
    ("/accounts", "Comptes"),
])
def test_pages_1_0_locales(client, path, title):
    response = client.get(path)
    assert response.status_code == 200
    assert title in response.text


def test_optional_local_login_protects_mutations(monkeypatch):
    from app import accounts
    from app import db

    accounts.create_user(
        "owner@example.test",
        "Local Owner",
        "long-password-123",
        "owner",
    )
    monkeypatch.setenv("DROPMASTER_REQUIRE_LOGIN", "1")
    with TestClient(app, base_url="http://127.0.0.1:8010") as local_client:
        blocked = local_client.post(
            "/stores",
            data={
                "name": "Blocked",
                "channel": "woocommerce",
                "domain": "test.example",
            },
            follow_redirects=False,
        )
        assert blocked.status_code == 401

        login = local_client.post(
            "/login",
            data={
                "email": "owner@example.test",
                "password": "long-password-123",
            },
            follow_redirects=False,
        )
        assert login.status_code == 303
        assert "dropmaster_session" in local_client.cookies

        allowed = local_client.post(
            "/stores",
            data={
                "name": "Allowed",
                "channel": "woocommerce",
                "domain": "test.example",
            },
            follow_redirects=False,
        )
        assert allowed.status_code == 303

    db.execute("DELETE FROM user_sessions")
    db.execute("DELETE FROM users")
