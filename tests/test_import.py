"""Tests d'import CSV : traçabilité, déduplication, brouillons, historique."""
from __future__ import annotations

from app import db
from app.importer import auto_map, import_csv, parse_csv

CSV = (
    "ID;Nom;Prix;Port;Ventes\n"
    "AE-1;Manchons guidon;7,59;2,50;317\n"
    "AE-2;Rétroviseur 360;10,79;0;110\n"
    "AE-1;Doublon interne;7,59;2,50;317\n"
    "AE-3;Produit sans prix;;0;5\n"
)


def setup_module():
    db.init_db()
    db.execute(
        "INSERT OR IGNORE INTO suppliers(slug, name, connector_type) VALUES ('csvtest','Test','csv')"
    )


def _supplier_id() -> int:
    return db.one("SELECT id FROM suppliers WHERE slug='csvtest'")["id"]


def test_analyse_et_mapping_auto():
    headers, rows, delimiter = parse_csv(CSV.encode("utf-8"))
    assert headers == ["ID", "Nom", "Prix", "Port", "Ventes"]
    assert delimiter == ";"
    assert len(rows) == 4
    mapping = auto_map(headers)
    assert mapping["external_id"] == "ID"
    assert mapping["title"] == "Nom"
    assert mapping["cost"] == "Prix"
    assert mapping["shipping"] == "Port"


def test_import_creation_et_doublons():
    supplier_id = _supplier_id()
    summary = import_csv(supplier_id, "test.csv", CSV.encode("utf-8"))
    assert summary.total == 4
    assert summary.created == 2          # AE-1 et AE-2
    assert summary.skipped == 1          # doublon interne
    assert summary.errors == 1           # AE-3 sans prix

    job = db.one("SELECT * FROM import_jobs WHERE id=?", (summary.job_id,))
    assert job["state"] == "partial"
    assert job["created_rows"] == 2
    assert job["skipped_rows"] == 1
    assert job["error_rows"] == 1
    assert job["finished_at"] is not None

    # chaque ligne source est tracée
    rows = db.query("SELECT * FROM import_rows WHERE job_id=?", (summary.job_id,))
    assert len(rows) == 4
    actions = {r["action"] for r in rows}
    assert actions == {"created", "skipped_duplicate", "error"}

    # un produit + un brouillon par création
    products = db.query("SELECT * FROM products WHERE primary_supplier_id=?", (supplier_id,))
    assert len(products) == 2
    for p in products:
        draft = db.one("SELECT * FROM drafts WHERE product_id=?", (p["id"],))
        assert draft is not None
        assert draft["state"] in {"draft", "failed"}
        variant = db.one("SELECT * FROM product_variants WHERE product_id=?", (p["id"],))
        assert variant is not None
        assert variant["price"] is not None

    # le coût livré inclut le port
    ae1 = db.one("SELECT * FROM products WHERE source_product_id IN "
                 "(SELECT id FROM supplier_products WHERE external_id='AE-1')")
    assert ae1["cost_snapshot"] == 10.09


def test_reimport_met_a_jour_sans_dupliquer():
    supplier_id = _supplier_id()
    before = db.one("SELECT COUNT(*) FROM products WHERE primary_supplier_id=?", (supplier_id,))[0]

    csv2 = (
        "ID;Nom;Prix;Port\n"
        "AE-1;Manchons guidon;9,00;2,50\n"
        "AE-2;Rétroviseur 360;10,79;0\n"
    )
    summary = import_csv(supplier_id, "test2.csv", csv2.encode("utf-8"))
    assert summary.created == 0
    assert summary.updated == 2
    assert summary.errors == 0

    after = db.one("SELECT COUNT(*) FROM products WHERE primary_supplier_id=?", (supplier_id,))[0]
    assert after == before

    ae1 = db.one(
        "SELECT p.* FROM products p JOIN supplier_products sp ON p.source_product_id = sp.id "
        "WHERE sp.external_id='AE-1'"
    )
    assert ae1["cost_snapshot"] == 11.50

    hist = db.query("SELECT * FROM price_history WHERE product_id=?", (ae1["id"],))
    assert any(h["source"] == "supplier" and h["new_cost"] == 11.50 for h in hist)


def test_mapping_manuel():
    supplier_id = _supplier_id()
    csv3 = "Ref;Libellé;Prix_achat\nAE-9;Produit mappé;3,50\n"
    summary = import_csv(
        supplier_id, "test3.csv", csv3.encode("utf-8"),
        {"external_id": "Ref", "title": "Libellé", "cost": "Prix_achat"},
    )
    assert summary.created == 1
    assert summary.errors == 0
