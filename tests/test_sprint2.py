"""Tests d'acceptation Sprint 2 : surveillance, sync, tâches, notifications."""
from __future__ import annotations

import json

import httpx
import pytest

from app import db, monitoring, notifications, sync, tasks


@pytest.fixture(scope="module", autouse=True)
def _schema():
    db.init_db()


@pytest.fixture(autouse=True)
def _clean_tasks():
    db.execute("DELETE FROM task_runs")
    db.execute("DELETE FROM tasks")
    yield
    db.execute("DELETE FROM task_runs")
    db.execute("DELETE FROM tasks")


# --------------------------------------------------------------------------
# Aides de création
# --------------------------------------------------------------------------
_counter = {"n": 0}


def _unique(prefix: str) -> str:
    _counter["n"] += 1
    return f"{prefix}-{_counter['n']}"


def _supplier() -> int:
    return db.execute(
        "INSERT INTO suppliers(slug, name, connector_type) VALUES (?,?, 'csv')",
        (_unique("sup"), "Fournisseur test"),
    )


def _supplier_product(supplier_id: int, cost: float, shipping: float,
                      stock: int | None, external_id: str | None = None) -> int:
    return db.execute(
        """INSERT INTO supplier_products(supplier_id, external_id, title, cost,
                                         shipping_cost, stock)
           VALUES (?,?,?,?,?,?)""",
        (supplier_id, external_id or _unique("ext"), "Produit fournisseur",
         cost, shipping, stock),
    )


def _product(supplier_id: int, sp_id: int, cost: float, price: float,
             stock: int) -> tuple[int, int]:
    product_id = db.execute(
        """INSERT INTO products(title, primary_supplier_id, source_product_id,
                                cost_snapshot, target_price)
           VALUES ('Produit local', ?, ?, ?, ?)""",
        (supplier_id, sp_id, cost, price),
    )
    variant_id = db.execute(
        """INSERT INTO product_variants(product_id, cost, price, stock)
           VALUES (?,?,?,?)""",
        (product_id, cost, price, stock),
    )
    return product_id, variant_id


# ============================================================ SURVEILLANCE
def test_prix_en_hausse_met_a_jour_et_notifie():
    supplier_id = _supplier()
    sp_id = _supplier_product(supplier_id, 10.0, 0.0, 50)
    product_id, variant_id = _product(supplier_id, sp_id, 10.0, 20.0, 50)

    report = monitoring.check_supplier(
        supplier_id, [{"external_id": _ext(sp_id), "cost": 12.0, "stock": 50}]
    )
    assert report.price_changes == 1
    sp = db.one("SELECT * FROM supplier_products WHERE id = ?", (sp_id,))
    assert sp["cost"] == 12.0
    variant = db.one("SELECT * FROM product_variants WHERE id = ?", (variant_id,))
    assert variant["price"] != 20.0
    product = db.one("SELECT * FROM products WHERE id = ?", (product_id,))
    assert product["cost_snapshot"] == 12.0
    assert db.one(
        "SELECT COUNT(*) AS n FROM price_history WHERE product_id=? AND source='supplier'",
        (product_id,),
    )["n"] >= 1
    assert db.one(
        "SELECT COUNT(*) AS n FROM notifications WHERE kind='price_up' AND entity_id=?",
        (product_id,),
    )["n"] == 1


def test_prix_en_baisse_recalcule():
    supplier_id = _supplier()
    sp_id = _supplier_product(supplier_id, 12.0, 0.0, 10)
    product_id, variant_id = _product(supplier_id, sp_id, 12.0, 30.0, 10)
    report = monitoring.check_supplier(
        supplier_id, [{"external_id": _ext(sp_id), "cost": 9.0, "stock": 10}]
    )
    assert report.price_changes == 1
    variant = db.one("SELECT * FROM product_variants WHERE id=?", (variant_id,))
    assert variant["price"] < 30.0


def test_rupture_de_stock_detectee():
    supplier_id = _supplier()
    sp_id = _supplier_product(supplier_id, 10.0, 0.0, 20)
    product_id, variant_id = _product(supplier_id, sp_id, 10.0, 22.0, 20)
    report = monitoring.check_supplier(
        supplier_id, [{"external_id": _ext(sp_id), "cost": 10.0, "stock": 0}]
    )
    assert report.stock_changes == 1
    sp = db.one("SELECT * FROM supplier_products WHERE id=?", (sp_id,))
    assert sp["stock"] == 0
    assert db.one(
        "SELECT COUNT(*) AS n FROM notifications WHERE kind='out_of_stock' AND entity_id=?",
        (product_id,),
    )["n"] == 1
    assert db.one(
        "SELECT COUNT(*) AS n FROM stock_history WHERE product_id=? AND state='out_of_stock'",
        (product_id,),
    )["n"] == 1


def test_retour_en_stock_detecte():
    supplier_id = _supplier()
    sp_id = _supplier_product(supplier_id, 10.0, 0.0, 0)
    product_id, variant_id = _product(supplier_id, sp_id, 10.0, 22.0, 0)
    report = monitoring.check_supplier(
        supplier_id, [{"external_id": _ext(sp_id), "cost": 10.0, "stock": 15}]
    )
    assert report.stock_changes == 1
    assert db.one(
        "SELECT COUNT(*) AS n FROM notifications WHERE kind='back_in_stock' AND entity_id=?",
        (product_id,),
    )["n"] == 1


def test_erreur_de_lecture_ne_declenche_pas_de_rupture():
    """Une lecture en erreur ne doit jamais écraser un prix/stock valide."""
    supplier_id = _supplier()
    sp_id = _supplier_product(supplier_id, 10.0, 2.0, 30)
    product_id, variant_id = _product(supplier_id, sp_id, 12.0, 25.0, 30)
    report = monitoring.check_supplier(
        supplier_id, [{"external_id": _ext(sp_id), "error": "timeout"}]
    )
    assert report.failed_rows == 1
    assert report.stock_changes == 0 and report.price_changes == 0
    sp = db.one("SELECT * FROM supplier_products WHERE id=?", (sp_id,))
    assert sp["cost"] == 10.0 and sp["stock"] == 30
    variant = db.one("SELECT * FROM product_variants WHERE id=?", (variant_id,))
    assert variant["price"] == 25.0


def test_valeur_non_lue_ne_modifie_rien():
    supplier_id = _supplier()
    sp_id = _supplier_product(supplier_id, 10.0, 0.0, 30)
    _product(supplier_id, sp_id, 10.0, 22.0, 30)
    report = monitoring.check_supplier(
        supplier_id, [{"external_id": _ext(sp_id), "cost": None, "stock": None}]
    )
    assert report.checked == 0
    sp = db.one("SELECT * FROM supplier_products WHERE id=?", (sp_id,))
    assert sp["cost"] == 10.0 and sp["stock"] == 30


def test_aucune_historique_si_prix_inchange():
    supplier_id = _supplier()
    sp_id = _supplier_product(supplier_id, 10.0, 0.0, 30)
    product_id, _ = _product(supplier_id, sp_id, 10.0, 22.0, 30)
    monitoring.check_supplier(
        supplier_id, [{"external_id": _ext(sp_id), "cost": 10.0, "stock": 30}]
    )
    assert db.one(
        "SELECT COUNT(*) AS n FROM price_history WHERE product_id=? AND source='supplier'",
        (product_id,),
    )["n"] == 0


# ============================================================ NOTIFICATIONS
def test_notifications_dedup_sur_fenetre():
    key = _unique("alert") + ":1"
    first = notifications.notify("low_stock", "warning", "Test", "corps",
                                 dedup_key=key, group_key="stock")
    second = notifications.notify("low_stock", "warning", "Test", "corps",
                                  dedup_key=key, group_key="stock")
    assert first is not None
    assert second is None


def test_notifications_groupement_et_lecture():
    for i in range(3):
        notifications.notify("out_of_stock", "critical", f"Rupture {i}", "",
                             dedup_key=_unique("grp"), group_key="stock-test")
    row = notifications.unread_count()
    assert row >= 3
    groups = notifications.grouped_counts()
    assert any(g["group"] == "stock-test" for g in groups)
    before = notifications.unread_count()
    notifications.mark_all_read()
    assert notifications.unread_count() == 0
    assert before >= 3


# ============================================================ SYNCHRONISATION
def _store_with_credentials() -> int:
    store_id = db.execute(
        """INSERT INTO stores(name, channel, domain, currency, status)
           VALUES (?, 'shopify', 'test.myshopify.com', 'EUR', 'connected')""",
        (_unique("Boutique"),),
    )
    return store_id


def _listing(product_id: int, store_id: int, external_product_id: str,
             external_variant_id: str, published: float,
             local_variant_id: int) -> int:
    return db.execute(
        """INSERT INTO listings(product_id, store_id, external_listing_id,
                                external_variant_map, published_price,
                                published_stock, drift)
           VALUES (?,?,?,?,?,?, '{}')""",
        (product_id, store_id, external_product_id,
         json.dumps({str(local_variant_id): external_variant_id}),
         published, 0),
    )


def _transport(products, record=None):
    """Transport GraphQL simulé : un seul endpoint /graphql.json."""
    def handler(request: httpx.Request) -> httpx.Response:
        body = request.content.decode() if request.content else ""
        if record is not None:
            record.append((request.method, request.url.path, body))
        try:
            payload = json.loads(body or "{}")
        except ValueError:
            payload = {}
        query = payload.get("query") or ""
        if "products(" in query:
            nodes = [{
                "id": f"gid://shopify/Product/{p['id']}",
                "title": p.get("title") or "",
                "updatedAt": p.get("updated_at"),
                "variants": {"nodes": [{
                    "id": f"gid://shopify/ProductVariant/{v['id']}",
                    "sku": v.get("sku") or "",
                    "price": str(v.get("price") or 0),
                    "inventoryQuantity": int(v.get("inventory_quantity") or 0),
                    "inventoryItem": {
                        "id": f"gid://shopify/InventoryItem/{v.get('inventory_item_id') or 9}"
                    },
                } for v in (p.get("variants") or [])]},
            } for p in products]
            return httpx.Response(200, json={"data": {"products": {
                "nodes": nodes,
                "pageInfo": {"hasNextPage": False, "endCursor": None}}}})
        if "productVariantsBulkUpdate" in query:
            return httpx.Response(200, json={"data": {"productVariantsBulkUpdate": {
                "productVariants": [], "userErrors": []}}})
        if "productVariant(id:" in query and "product { id }" in query:
            return httpx.Response(200, json={"data": {"productVariant": {
                "id": "v", "product": {"id": "gid://shopify/Product/111"}}}})
        if "productVariant(id:" in query and "inventoryItem" in query:
            return httpx.Response(200, json={"data": {"productVariant": {
                "inventoryItem": {"id": "gid://shopify/InventoryItem/9"}}}})
        if "locations(" in query:
            return httpx.Response(200, json={"data": {"shop": {"locations": {
                "nodes": [{"id": "gid://shopify/Location/1", "isActive": True}]}}}})
        if "inventoryItem(id:" in query:
            return httpx.Response(200, json={"data": {"inventoryItem": {
                "id": "i", "inventoryLevel": {"quantities": [
                    {"name": "available", "quantity": 10}]}}}})
        if "inventorySetQuantities" in query:
            return httpx.Response(200, json={"data": {"inventorySetQuantities": {
                "inventoryAdjustmentGroup": None, "userErrors": []}}})
        if "shop {" in query and "currentAppInstallation" not in query:
            return httpx.Response(200, json={"data": {"shop": {
                "name": "Test", "currencyCode": "EUR"}}})
        return httpx.Response(404, json={})
    return httpx.MockTransport(handler)


def test_pull_detecte_ecart_de_prix_et_stock():
    supplier_id = _supplier()
    sp_id = _supplier_product(supplier_id, 10.0, 0.0, 10)
    product_id, variant_id = _product(supplier_id, sp_id, 10.0, 20.0, 10)
    store_id = _store_with_credentials()
    listing_id = _listing(product_id, store_id, "111", "222", 20.0, variant_id)

    remote = [{"id": "111", "title": "Produit local", "variants": [
        {"id": "222", "price": "25.00", "inventory_quantity": 4, "inventory_item_id": "9"}
    ]}]
    report = sync.pull_store(store_id, transport=_transport(remote))
    assert report.pulled == 1
    assert report.drifted == 1
    listing = db.one("SELECT * FROM listings WHERE id=?", (listing_id,))
    assert listing["remote_price"] == 25.0
    assert listing["remote_stock"] == 4
    drift = json.loads(listing["drift"])
    assert "price" in drift and "stock" in drift


def test_pull_signale_annonce_absente():
    supplier_id = _supplier()
    sp_id = _supplier_product(supplier_id, 10.0, 0.0, 10)
    product_id, variant_id = _product(supplier_id, sp_id, 10.0, 20.0, 10)
    store_id = _store_with_credentials()
    listing_id = _listing(product_id, store_id, "999", "222", 20.0, variant_id)

    report = sync.pull_store(store_id, transport=_transport([]))
    assert report.missing == 1
    listing = db.one("SELECT * FROM listings WHERE id=?", (listing_id,))
    assert json.loads(listing["drift"]).get("missing") is True


def test_push_refuse_ecrasement_manuel():
    supplier_id = _supplier()
    sp_id = _supplier_product(supplier_id, 10.0, 0.0, 10)
    product_id, variant_id = _product(supplier_id, sp_id, 10.0, 20.0, 10)
    store_id = _store_with_credentials()
    listing_id = _listing(product_id, store_id, "111", "222", 20.0, variant_id)

    remote = [{"id": "111", "title": "Produit local", "variants": [
        {"id": "222", "price": "25.00", "inventory_quantity": 4, "inventory_item_id": "9"}
    ]}]
    sync.pull_store(store_id, transport=_transport(remote))
    db.execute("UPDATE listings SET manual_override=1 WHERE id=?", (listing_id,))

    record: list = []
    report = sync.push_store(store_id, dry_run=False, transport=_transport(remote, record))
    assert report.pushed == 0
    assert not any("productVariantsBulkUpdate" in body for _, _, body in record)
    assert db.one(
        "SELECT COUNT(*) AS n FROM notifications WHERE kind='sync_skipped_manual' "
        "AND entity_id=?", (listing_id,),
    )["n"] == 1


def test_push_bloque_sous_marge_minimale():
    supplier_id = _supplier()
    sp_id = _supplier_product(supplier_id, 10.0, 0.0, 10)
    # prix local 10 € < coût 12 € × 1,15 : publication interdite
    product_id, variant_id = _product(supplier_id, sp_id, 12.0, 10.0, 10)
    store_id = _store_with_credentials()
    _listing(product_id, store_id, "111", "222", 10.0, variant_id)

    remote = [{"id": "111", "title": "Produit local", "variants": [
        {"id": "222", "price": "20.00", "inventory_quantity": 10, "inventory_item_id": "9"}
    ]}]
    sync.pull_store(store_id, transport=_transport(remote))
    db.execute("UPDATE listings SET manual_override=0 WHERE store_id=?", (store_id,))
    record: list = []
    report = sync.push_store(store_id, dry_run=False, transport=_transport(remote, record))
    assert report.blocked == 1
    assert not any("productVariantsBulkUpdate" in body for _, _, body in record)


def test_simulation_n_ecrit_jamais():
    supplier_id = _supplier()
    sp_id = _supplier_product(supplier_id, 10.0, 0.0, 10)
    product_id, variant_id = _product(supplier_id, sp_id, 10.0, 20.0, 10)
    store_id = _store_with_credentials()
    _listing(product_id, store_id, "111", "222", 20.0, variant_id)

    remote = [{"id": "111", "title": "Produit local", "variants": [
        {"id": "222", "price": "25.00", "inventory_quantity": 4, "inventory_item_id": "9"}
    ]}]
    sync.pull_store(store_id, transport=_transport(remote))
    db.execute("UPDATE listings SET manual_override=0 WHERE store_id=?", (store_id,))
    record: list = []
    report = sync.push_store(store_id, dry_run=True, transport=_transport(remote, record))
    assert report.simulation is True
    assert report.pushed >= 1
    assert not any("productVariantsBulkUpdate" in body for _, _, body in record)


# ============================================================ TÂCHES
def test_enqueue_dedup_et_priorite():
    first = tasks.enqueue("supplier_check", "supplier", 1, priority=20)
    second = tasks.enqueue("supplier_check", "supplier", 1, priority=20)
    assert first is not None and second is None
    task = tasks.claim_next()
    assert task is not None and task["state"] == "running"
    assert db.one("SELECT state FROM tasks WHERE id=?", (first,))["state"] == "running"


def test_echec_definitif_apres_tentatives():
    task_id = tasks.enqueue("inconnu", None, None, priority=1,
                            payload={"max_attempts": 1, "dry_run": True})
    result = tasks.run_task(task_id)
    assert result["state"] == "failed"
    task = db.one("SELECT * FROM tasks WHERE id=?", (task_id,))
    assert task["state"] == "failed"
    assert db.one(
        "SELECT COUNT(*) AS n FROM notifications WHERE kind='task_failed' AND entity_id=?",
        (task_id,),
    )["n"] == 1


def test_reprise_apres_bail_expire():
    task_id = db.execute(
        """INSERT INTO tasks(kind, state, attempts, lease_until, payload)
           VALUES ('supplier_check', 'running', 0,
                   datetime('now','-1 hour'), '{"max_attempts": 3}')"""
    )
    recovered = tasks.recover_expired()
    assert recovered >= 1
    task = db.one("SELECT * FROM tasks WHERE id=?", (task_id,))
    assert task["state"] == "queued"
    assert task["attempts"] == 1


def test_reprise_des_taches_interrompues_au_demarrage():
    task_id = db.execute(
        """INSERT INTO tasks(kind, state, attempts, payload)
           VALUES ('store_sync', 'running', 0, '{"max_attempts": 3}')"""
    )
    tasks.recover_interrupted()
    task = db.one("SELECT * FROM tasks WHERE id=?", (task_id,))
    assert task["state"] == "queued"


def test_pas_deux_executions_simultanees():
    tasks.enqueue("supplier_check", "supplier", 2, priority=5)
    assert tasks._lock.acquire(blocking=False)
    try:
        result = tasks.execute_pending(limit=1)
        assert result and "skipped" in result[0]
    finally:
        tasks._lock.release()


# --------------------------------------------------------------------------
def _ext(sp_id: int) -> str:
    return db.one("SELECT external_id FROM supplier_products WHERE id=?", (sp_id,))[
        "external_id"
    ]

