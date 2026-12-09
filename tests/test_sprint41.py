"""Tests d'acceptation Sprint 4.1 — Product Finder / import / provenance."""
from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

from app import db, research, url_safety
from app.main import app

_counter = {"n": 0}


def unique(prefix: str) -> str:
    _counter["n"] += 1
    return f"{prefix} {_counter['n']:03d}"


@pytest.fixture(scope="module", autouse=True)
def _schema():
    db.init_db()


@pytest.fixture(autouse=True)
def _clean_research():
    ids = [r["draft_product_id"] for r in db.query(
        "SELECT draft_product_id FROM research_products "
        "WHERE draft_product_id IS NOT NULL")]
    db.execute("UPDATE research_products SET draft_product_id = NULL "
               "WHERE draft_product_id IS NOT NULL")
    for pid in ids:
        db.execute("DELETE FROM drafts WHERE product_id = ?", (pid,))
        db.execute("DELETE FROM listings WHERE product_id = ?", (pid,))
        db.execute("DELETE FROM price_history WHERE product_id = ?", (pid,))
        db.execute("DELETE FROM product_images WHERE product_id = ?", (pid,))
        db.execute("DELETE FROM product_variants WHERE product_id = ?", (pid,))
        db.execute("DELETE FROM products WHERE id = ?", (pid,))
    db.execute("DELETE FROM research_import_rows")
    db.execute("DELETE FROM research_imports")
    db.execute("DELETE FROM research_observations")
    db.execute("DELETE FROM research_products")
    yield


# --------------------------------------------------------------------------
# Sources et provenance
# --------------------------------------------------------------------------
def test_registre_sources_seedee_et_etats():
    keys = {s["key"]: s for s in research.sources()}
    for key in ("manual", "csv", "url", "supplier", "trending", "ads"):
        assert key in keys
    assert keys["trending"]["status"] == "not_connected"
    assert int(keys["trending"]["is_simulated"]) == 1
    assert int(keys["url"]["is_simulated"]) == 0


def test_import_manuel_trace_provenance_complete():
    title = unique("Produit manuel")
    report = research.import_manual({
        "title": title, "url": "https://example.com/p/1", "external_id": "SKU-1",
        "cost": "7.59", "price": "19.99", "currency": "EUR",
        "category": "Accessoires", "niche": "Hiver", "stock": "500",
        "sold": "317", "rating": "4.7",
    })
    assert report.created == 1
    item = research.get(report.research_ids[0])
    assert item["title"] == title
    assert abs(item["cost"] - 7.59) < 1e-9
    assert abs(item["suggested_price"] - 19.99) < 1e-9
    obs = research.observations(item["id"])
    fields = {o["field"] for o in obs}
    assert {"title", "cost", "suggested_price", "currency", "stock", "sold"} <= fields
    for row in obs:
        assert row["source_id"] is not None
        assert row["observed_at"]
        assert row["confidence"] is not None
        assert row["raw_json"]
        assert int(row["is_simulated"]) == 0


def test_donnees_manquantes_non_inventees():
    title = unique("Produit incomplet")
    research.import_manual({"title": title})
    item = db.one("SELECT * FROM research_products WHERE title = ?", (title,))
    assert item["cost"] is None
    assert item["suggested_price"] is None
    assert item["stock"] is None
    assert item["currency"] is None
    latest = research.latest_values(item["id"])
    assert "cost" not in latest
    detail = TestClient(app, base_url="http://127.0.0.1:8010").get(
        f"/research/{item['id']}")
    assert detail.status_code == 200
    assert "Non vérifié" in detail.text


def test_source_simulee_marquee_simulee():
    title = unique("Produit simulé")
    research.create_research_product(title=title, cost="5",
                                     source_key="simulated")
    item = db.one("SELECT * FROM research_products WHERE title = ?", (title,))
    obs = research.observations(item["id"])
    assert obs and all(int(o["is_simulated"]) == 1 for o in obs)


# --------------------------------------------------------------------------
# CSV
# --------------------------------------------------------------------------
def _csv(rows: list[list[str]], headers: list[str] | None = None) -> bytes:
    headers = headers or ["title", "url", "cost", "price", "currency"]
    lines = [";".join(headers)] + [";".join(r) for r in rows]
    return ("\n".join(lines) + "\n").encode("utf-8")


def test_csv_valide_et_erreurs_par_ligne():
    good = unique("CSV bon")
    data = _csv([
        [good, "https://example.com/a", "8.00", "20.00", "EUR"],
        ["", "https://example.com/b", "8.00", "20.00", "EUR"],
        [unique("CSV mauvais"), "https://example.com/c", "pas un prix", "20", "EUR"],
    ])
    report = research.import_csv("produits.csv", data)
    assert report.total == 3
    assert report.created == 1
    assert report.errors == 2
    assert report.state == "partial"
    rows = db.query("SELECT * FROM research_import_rows WHERE import_id=? ORDER BY id",
                    (report.import_id,))
    actions = [r["action"] for r in rows]
    assert actions.count("created") == 1
    assert actions.count("error") == 2
    assert db.one("SELECT COUNT(*) n FROM research_products WHERE title=?",
                  (good,))["n"] == 1


def test_csv_doublons_fichier_et_fiche_existante():
    title = unique("CSV doublon")
    first = research.import_csv("a.csv", _csv([
        [title, "https://example.com/a", "8", "20", "EUR"],
        [title, "https://example.com/b", "8", "20", "EUR"],
    ]))
    assert first.created == 1
    assert first.skipped == 1
    before = db.one("SELECT COUNT(*) n FROM research_products")["n"]
    second = research.import_csv("b.csv", _csv([
        [title, "https://autre.example.com/x", "9", "21", "EUR"],
    ]))
    after = db.one("SELECT COUNT(*) n FROM research_products")["n"]
    assert second.updated == 1
    assert after == before
    row = db.one("SELECT * FROM research_products WHERE title=?", (title,))
    # la nouvelle observation met à jour le coût, sans créer de fiche
    assert abs(row["cost"] - 9) < 1e-9


def test_csv_mapping_manuel_et_colonne_obligatoire():
    headers = ["nom", "prix", "lien"]
    data = _csv([[unique("Mapping manuel"), "12.50", "https://example.com/m"]],
                headers=headers)
    report = research.import_csv(
        "m.csv", data, mapping={"title": "nom", "cost": "prix", "url": "lien"})
    assert report.created == 1
    bad = _csv([["x"]], headers=["prix"])
    with pytest.raises(research.ResearchError):
        research.import_csv("bad.csv", bad)


# --------------------------------------------------------------------------
# Déduplication
# --------------------------------------------------------------------------
def test_deux_urls_meme_produit_ne_creent_pas_deux_fiches():
    title = unique("Même produit")
    first = research.create_research_product(
        title=title, url="https://a.example.com/p", cost="10")
    second = research.create_research_product(
        title=title, url="https://b.example.com/autre-chemin", cost="11")
    assert first["created"] is True
    assert second["created"] is False and second["duplicate"] is True
    assert first["id"] == second["id"]
    assert db.one("SELECT COUNT(*) n FROM research_products WHERE title_key=?",
                  (research.title_key(title),))["n"] == 1


def test_url_normalisee_ignore_tracking():
    a = research.url_key("https://www.Example.com/p/1/?utm_source=x&a=1")
    b = research.url_key("https://example.com/p/1?a=1")
    assert a == b


# --------------------------------------------------------------------------
# Sécurité SSRF
# --------------------------------------------------------------------------
@pytest.mark.parametrize("url", [
    "file:///etc/passwd",
    "ftp://example.com/file",
    "javascript:alert(1)",
    "http://localhost/",
    "http://127.0.0.1/",
    "http://10.0.0.5/",
    "http://192.168.1.1/",
    "http://169.254.169.254/latest/meta-data",
    "http://[::1]/",
    "http://user:pass@example.com/",
    "http://example.com:8080/",
])
def test_validation_url_refuse_les_cibles_dangereuses(url):
    with pytest.raises(url_safety.UnsafeURLError):
        url_safety.validate_url(url)


def _resolver(*addresses):
    def resolve(host, port, type=None, **kwargs):
        return [(2, 1, 6, "", (a, port)) for a in addresses]
    return resolve


def test_resolution_refuse_ip_privee_et_mixte():
    with pytest.raises(url_safety.UnsafeURLError):
        url_safety.resolve_public_host(
            "evil.example", 80, resolver=_resolver("10.0.0.7"))
    with pytest.raises(url_safety.UnsafeURLError):
        url_safety.resolve_public_host(
            "evil.example", 80, resolver=_resolver("93.184.216.34", "127.0.0.1"))


def test_fetch_revalide_chaque_redirection():
    calls = {"n": 0}

    def opener(url, ip, timeout, max_bytes):
        calls["n"] += 1
        return 302, {"location": "http://127.0.0.1/secret"}, b""

    with pytest.raises(url_safety.UnsafeURLError):
        url_safety.fetch_url(
            "https://example.com/start", resolver=_resolver("93.184.216.34"),
            opener=opener)
    assert calls["n"] == 1


def test_fetch_limite_la_taille():
    def opener(url, ip, timeout, max_bytes):
        return 200, {}, b"x" * (max_bytes + 1)

    with pytest.raises(url_safety.FetchError):
        url_safety.fetch_url(
            "https://example.com/", resolver=_resolver("93.184.216.34"),
            opener=opener, max_bytes=128)


def test_fetch_bloque_trop_de_redirections():
    def opener(url, ip, timeout, max_bytes):
        return 302, {"location": "https://example.com/next"}, b""

    with pytest.raises(url_safety.FetchError):
        url_safety.fetch_url(
            "https://example.com/start", resolver=_resolver("93.184.216.34"),
            opener=opener, max_redirects=2)


# --------------------------------------------------------------------------
# Import URL
# --------------------------------------------------------------------------
class _FakeFetch:
    def __init__(self, text: str, final_url="https://example.com/p"):
        self.text = text
        self.final_url = final_url
        self.status = 200
        self.headers = {"content-type": "text/html; charset=utf-8"}
        self.redirects = []


HTML_PRODUCT = """<!doctype html><html><head>
<title>Titre HTML de secours</title>
<meta property="og:title" content="Lampe de bureau LED">
<meta property="og:description" content="Une lampe pratique">
<meta property="og:image" content="https://example.com/img.jpg">
<meta property="product:price:amount" content="24.90">
<meta property="product:price:currency" content="EUR">
</head><body>produit</body></html>"""


def test_import_url_extrait_uniquement_les_champs_presents():
    report = research.import_url(
        "https://example.com/p", fetcher=lambda url: _FakeFetch(HTML_PRODUCT))
    assert report.created == 1
    item = research.get(report.research_ids[0])
    assert item["title"] == "Lampe de bureau LED"
    assert abs(item["suggested_price"] - 24.90) < 1e-9
    assert item["currency"] == "EUR"
    assert item["stock"] is None
    assert item["source_key"] == "url"
    obs = research.observations(item["id"])
    assert {"title", "suggested_price", "currency", "image_url", "fetch"} <= {
        o["field"] for o in obs}
    assert all(o["source_id"] is not None for o in obs)
    assert all(int(o["is_simulated"]) == 0 for o in obs)


def test_import_url_sans_titre_echoue_sans_creer_de_fiche():
    before = db.one("SELECT COUNT(*) n FROM research_products")["n"]
    with pytest.raises(research.ResearchError):
        research.import_url(
            "https://example.com/vide",
            fetcher=lambda url: _FakeFetch("<html><body>rien</body></html>"))
    after = db.one("SELECT COUNT(*) n FROM research_products")["n"]
    assert after == before
    meta = db.one("SELECT * FROM research_imports ORDER BY id DESC LIMIT 1")
    assert meta["state"] == "failed"
    assert meta["errors"] == 1


def test_import_url_refuse_adresse_privee_avant_reseau():
    calls = {"n": 0}

    def fetcher(url):
        calls["n"] += 1
        return _FakeFetch(HTML_PRODUCT)

    with pytest.raises(url_safety.UnsafeURLError):
        research.import_url("http://127.0.0.1/", fetcher=fetcher)
    assert calls["n"] == 0


# --------------------------------------------------------------------------
# Brouillon
# --------------------------------------------------------------------------
def test_creation_brouillon_reutilise_tarification_sans_publication():
    title = unique("Brouillon")
    created = research.create_research_product(
        title=title, cost="10.00", price="19.99", currency="EUR",
        image_url="https://example.com/img.jpg", source_key="manual")
    result = research.create_draft(created["id"])
    assert result["already"] is False
    assert result["blocked"] is False
    product = db.one("SELECT * FROM products WHERE id=?", (result["product_id"],))
    assert product["status"] == "paused"
    assert product["target_price"] is not None
    assert product["target_price"] > 10
    draft = db.one("SELECT * FROM drafts WHERE id=?", (result["draft_id"],))
    assert draft["state"] == "draft"
    payload = __import__("json").loads(draft["payload"])
    assert payload["auto_publish"] is False
    assert payload["price_breakdown"] is not None
    item = research.get(created["id"])
    assert item["status"] == "imported"
    assert item["draft_product_id"] == result["product_id"]
    assert db.one("SELECT COUNT(*) n FROM listings WHERE product_id=?",
                  (result["product_id"],))["n"] == 0


def test_creation_brouillon_refusee_sans_cout_verifie():
    title = unique("Sans coût")
    created = research.create_research_product(title=title)
    before = db.one("SELECT COUNT(*) n FROM products")["n"]
    with pytest.raises(research.ResearchError):
        research.create_draft(created["id"])
    after = db.one("SELECT COUNT(*) n FROM products")["n"]
    assert after == before


def test_creation_brouillon_idempotente():
    title = unique("Brouillon unique")
    created = research.create_research_product(title=title, cost="12")
    first = research.create_draft(created["id"])
    second = research.create_draft(created["id"])
    assert second["already"] is True
    assert second["product_id"] == first["product_id"]
    assert db.one("SELECT COUNT(*) n FROM products WHERE title=?", (title,))["n"] == 1


# --------------------------------------------------------------------------
# Interface HTTP
# --------------------------------------------------------------------------
def test_pages_recherche_http():
    client = TestClient(app, base_url="http://127.0.0.1:8010")
    for path in ("/research", "/research/finder", "/research/import",
                 "/research/template.csv"):
        response = client.get(path)
        assert response.status_code == 200, path
    template = client.get("/research/template.csv")
    assert "title" in template.text and "cost" in template.text

    title = unique("Via HTTP")
    response = client.post("/research/manual", data={
        "title": title, "cost": "5.00", "price": "15.00", "currency": "EUR",
    }, follow_redirects=False)
    assert response.status_code == 303
    assert "/research/" in response.headers["location"]
    from urllib.parse import urlsplit
    item_id = int(urlsplit(response.headers["location"]).path.rsplit("/", 1)[-1])
    detail = client.get(f"/research/{item_id}")
    assert detail.status_code == 200
    assert title in detail.text
    assert "Non vérifié" in detail.text  # stock absent


def test_finder_filtre_donnees_manquantes():
    research.create_research_product(title=unique("Sans prix"))
    research.create_research_product(title=unique("Avec prix"), cost="5",
                                     price="12")
    missing = research.list_products(missing=True)
    assert all(r["cost"] is None or r["suggested_price"] is None for r in missing)
    assert missing


# --------------------------------------------------------------------------
# Migration additive sur une copie de base ancienne
# --------------------------------------------------------------------------
def test_migration_ajoute_les_colonnes_sur_une_base_existante(tmp_path, monkeypatch):
    legacy = tmp_path / "legacy.db"
    conn = sqlite3.connect(legacy)
    conn.execute(
        "CREATE TABLE research_products ("
        " id INTEGER PRIMARY KEY,"
        " supplier_id INTEGER REFERENCES suppliers(id),"
        " supplier_product_id INTEGER REFERENCES supplier_products(id),"
        " title TEXT NOT NULL, category TEXT, niche TEXT, cost REAL,"
        " suggested_price REAL, margin_ratio REAL, score REAL,"
        " score_breakdown TEXT, ads_signal TEXT, trend_signal TEXT,"
        " competition TEXT,"
        " status TEXT NOT NULL DEFAULT 'new'"
        "   CHECK (status IN ('new','shortlisted','imported','rejected')),"
        " created_at TEXT NOT NULL DEFAULT (datetime('now')))")
    conn.execute("INSERT INTO research_products(title) VALUES ('Produit Sprint 3')")
    conn.commit()
    conn.close()

    monkeypatch.setattr(db, "DATA_DIR", tmp_path)
    monkeypatch.setattr(db, "DB_PATH", legacy)
    db.init_db()

    columns = {row[1] for row in db.query("PRAGMA table_info(research_products)")}
    assert {"url", "url_key", "title_key", "source_id", "draft_product_id",
            "confidence", "last_observed_at"} <= columns
    preserved = db.one("SELECT title FROM research_products WHERE id = 1")
    assert preserved["title"] == "Produit Sprint 3"
    assert db.one("SELECT COUNT(*) n FROM data_sources")["n"] >= 5
