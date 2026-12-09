"""Tests d'acceptation Sprint 3 : commandes et fulfillment semi-automatique."""
from __future__ import annotations

import json

import httpx
import pytest

from app import db, fulfillment, orders
from app.privacy import decrypt_address


@pytest.fixture(scope="module", autouse=True)
def _schema():
    db.init_db()


@pytest.fixture(autouse=True)
def _clean_orders():
    for table in ("order_status_history", "tracking_events", "fulfillment_items",
                  "supplier_order_events", "supplier_orders", "fulfillments",
                  "order_items", "variant_mappings", "orders", "order_sync_cursors",
                  "external_operations"):
        db.execute(f"DELETE FROM {table}")
    yield


_counter = {"n": 0}
SKU_MAP: dict[str, str] = {}


def _unique(prefix: str) -> str:
    _counter["n"] += 1
    return f"s3-{prefix}-{_counter['n']}"


# --------------------------------------------------------------------------
# Jeu de données local
# --------------------------------------------------------------------------
def _store() -> int:
    return db.execute(
        """INSERT INTO stores(name, channel, domain, currency, status)
           VALUES (?, 'shopify', 'test.myshopify.com', 'EUR', 'connected')""",
        (_unique("Boutique"),),
    )


def _supplier(status: str = "available") -> int:
    return db.execute(
        "INSERT INTO suppliers(slug, name, connector_type, status) VALUES (?,?, 'csv', ?)",
        (_unique("sup"), "Fournisseur", status),
    )


def _product_with_variant(supplier_id: int, sku: str, cost: float = 8.0,
                          price: float = 20.0, stock: int = 50,
                          supplier_cost: float | None = None) -> tuple[int, int]:
    external = _unique("AE")
    real_sku = _unique(sku)
    SKU_MAP[sku] = real_sku
    sp_id = db.execute(
        """INSERT INTO supplier_products(supplier_id, external_id, title, cost,
                                         shipping_cost, stock)
           VALUES (?,?,?,?,0,?)""",
        (supplier_id, external, "Produit fournisseur",
         supplier_cost if supplier_cost is not None else cost, stock),
    )
    product_id = db.execute(
        """INSERT INTO products(title, primary_supplier_id, source_product_id,
                                cost_snapshot, target_price)
           VALUES (?,?,?,?,?)""",
        (f"Produit {sku}", supplier_id, sp_id, cost, price),
    )
    variant_id = db.execute(
        """INSERT INTO product_variants(product_id, sku, cost, price, stock)
           VALUES (?,?,?,?,?)""",
        (product_id, real_sku, cost, price, stock),
    )
    return product_id, variant_id


def _line(item_id: int, sku: str, quantity: int = 2, price: float = 20.0,
          variant_id: int = 7001) -> dict:
    return {
        "id": item_id, "title": f"Article {sku}", "variant_title": "Noir",
        "sku": SKU_MAP.get(sku, sku), "quantity": quantity, "price": f"{price:.2f}",
        "variant_id": variant_id, "product_id": 6001,
    }


def _order_payload(oid: str = "8001", number: str = "#DM-1042",
                   lines: list[dict] | None = None, **overrides) -> dict:
    lines = lines or [_line(9001, "SKU-1")]
    total = sum(float(l["price"]) * int(l["quantity"]) for l in lines)
    data = {
        "id": int(oid), "name": number, "email": "client@example.com",
        "created_at": "2026-12-01T10:00:00Z", "currency": "EUR",
        "total_price": f"{total:.2f}", "subtotal_price": f"{total:.2f}",
        "total_tax": "0.00", "total_discounts": "0.00",
        "financial_status": "paid", "fulfillment_status": None,
        "cancelled_at": None, "cancel_reason": None,
        "customer": {"first_name": "Jean", "last_name": "Dupont",
                     "email": "client@example.com", "phone": "0600000000"},
        "shipping_address": {
            "name": "Jean Dupont", "address1": "12 rue Secrète", "address2": "",
            "city": "Lyon", "zip": "69000", "country": "France",
            "country_code": "FR", "phone": "0600000000",
        },
        "line_items": lines,
    }
    data.update(overrides)
    return data


def _graphql_order(order: dict) -> dict:
    """Convertit le jeu de test « REST-like » en nœud GraphQL Shopify."""
    financial = {
        "paid": "PAID", "refunded": "REFUNDED", "pending": "PENDING",
        "voided": "VOIDED", "partially_refunded": "PARTIALLY_REFUNDED",
        "authorized": "AUTHORIZED",
    }.get(order.get("financial_status") or "", None)
    fulfillment = {
        "fulfilled": "FULFILLED", "partial": "PARTIALLY_FULFILLED",
        None: "UNFULFILLED", "": "UNFULFILLED",
    }.get(order.get("fulfillment_status"), "UNFULFILLED")
    lines = []
    for line in order.get("line_items") or []:
        qty = int(line.get("quantity") or 1)
        price = f"{float(line.get('price') or 0):.2f}"
        total = f"{float(line.get('price') or 0) * qty:.2f}"
        lines.append({
            "id": f"gid://shopify/LineItem/{line.get('id')}",
            "title": line.get("title") or "Article",
            "variantTitle": line.get("variant_title") or "",
            "sku": line.get("sku") or "",
            "quantity": qty,
            "variant": {
                "id": f"gid://shopify/ProductVariant/{line.get('variant_id')}",
                "product": {"id": f"gid://shopify/Product/{line.get('product_id')}"},
            },
            "originalUnitPriceSet": {"shopMoney": {"amount": price}},
            "discountedTotalSet": {"shopMoney": {"amount": total}},
            "taxLines": [],
        })
    address = order.get("shipping_address") or {}
    customer = order.get("customer") or {}
    return {
        "id": f"gid://shopify/Order/{order.get('id')}",
        "name": order.get("name"),
        "email": order.get("email") or customer.get("email"),
        "createdAt": order.get("created_at"),
        "currencyCode": order.get("currency") or "EUR",
        "totalPriceSet": {"shopMoney": {"amount": str(order.get("total_price") or "0")}},
        "subtotalPriceSet": {"shopMoney": {"amount": str(order.get("subtotal_price") or "0")}},
        "totalTaxSet": {"shopMoney": {"amount": str(order.get("total_tax") or "0")}},
        "totalDiscountsSet": {"shopMoney": {
            "amount": str(order.get("total_discounts") or "0")}},
        "displayFinancialStatus": financial,
        "displayFulfillmentStatus": fulfillment,
        "cancelledAt": order.get("cancelled_at"),
        "cancelReason": order.get("cancel_reason"),
        "note": order.get("note"),
        "tags": order.get("tags") or [],
        "customer": {
            "firstName": customer.get("first_name"),
            "lastName": customer.get("last_name"),
            "email": customer.get("email"),
            "phone": customer.get("phone"),
        },
        "shippingAddress": {
            "name": address.get("name"),
            "firstName": address.get("first_name"),
            "lastName": address.get("last_name"),
            "company": address.get("company"),
            "address1": address.get("address1"),
            "address2": address.get("address2"),
            "city": address.get("city"),
            "zip": address.get("zip"),
            "province": address.get("province"),
            "country": address.get("country"),
            "countryCodeV2": address.get("country_code"),
            "phone": address.get("phone"),
        },
        "lineItems": {"nodes": lines},
    }


def _graphql_transport(order_list: list[dict], record: list | None = None,
                       fulfillment_id: int = 555,
                       scopes: list[str] | None = None) -> httpx.MockTransport:
    granted = scopes or []
    def handler(request: httpx.Request) -> httpx.Response:
        body = request.content.decode() if request.content else ""
        if record is not None:
            record.append((request.method, request.url.path, body))
        try:
            payload = json.loads(body or "{}")
        except ValueError:
            payload = {}
        query = payload.get("query") or ""
        if "currentAppInstallation" in query:
            return httpx.Response(200, json={"data": {"currentAppInstallation": {
                "accessScopes": [{"handle": handle} for handle in granted]}}})
        if "orders(" in query:
            nodes = [_graphql_order(o) for o in order_list]
            return httpx.Response(200, json={"data": {"orders": {
                "nodes": nodes,
                "pageInfo": {"hasNextPage": False, "endCursor": None}}}})
        if "fulfillmentOrders" in query:
            return httpx.Response(200, json={"data": {"order": {
                "fulfillmentOrders": {"nodes": [{
                    "id": "gid://shopify/FulfillmentOrder/444",
                    "status": "OPEN",
                    "lineItems": {"nodes": [
                        {"id": "gid://shopify/FulfillmentOrderLineItem/333",
                         "remainingQuantity": 2}]},
                }]}}}})
        if "fulfillmentCreate" in query:
            return httpx.Response(200, json={"data": {"fulfillmentCreate": {
                "fulfillment": {"id": f"gid://shopify/Fulfillment/{fulfillment_id}",
                                "status": "SUCCESS",
                                "trackingInfo": {"number": "TRK", "company": "DHL"}},
                "userErrors": []}}})
        if "fulfillments(" in query:
            return httpx.Response(200, json={"data": {"order": {"fulfillments": {
                "nodes": [{"id": "gid://shopify/Fulfillment/555", "status": "SUCCESS",
                           "trackingInfo": {"number": "TRK1", "company": "DHL"}}]}}}})
        if "fulfillmentTrackingInfoUpdate" in query:
            return httpx.Response(200, json={"data": {
                "fulfillmentTrackingInfoUpdate": {
                    "fulfillment": {"id": "gid://shopify/Fulfillment/555"},
                    "userErrors": []}}})
        if "shop {" in query and "currentAppInstallation" not in query:
            return httpx.Response(200, json={"data": {"shop": {
                "name": "Test", "currencyCode": "EUR"}}})
        return httpx.Response(404, json={})
    return httpx.MockTransport(handler)


_transport = _graphql_transport


def _import(store_id: int, payloads: list[dict], **kwargs):
    return orders.import_orders(store_id, transport=_transport(payloads), **kwargs)


# ============================================================ IMPORT
def test_import_commande_simple_et_pii_chiffrees():
    store_id = _store()
    supplier_id = _supplier()
    _product_with_variant(supplier_id, "SKU-1")

    report = _import(store_id, [_order_payload()])
    assert report.ok and report.created == 1
    order = db.one("SELECT * FROM orders WHERE store_id=? AND external_order_id='8001'",
                   (store_id,))
    assert order is not None
    assert order["status"] == "pending"
    blob = order["shipping_address_enc"]
    assert blob and "rue Secrète" not in blob and "Jean Dupont" not in blob
    address = decrypt_address(blob)
    assert address["city"] == "Lyon" and address["phone"] == "0600000000"
    assert not any("rue Secrète" in (r["message"] or "")
                   for r in db.query("SELECT message FROM error_logs"))


def test_import_commande_multi_produits():
    store_id = _store()
    supplier_id = _supplier()
    _product_with_variant(supplier_id, "SKU-1")
    _product_with_variant(supplier_id, "SKU-2")
    payload = _order_payload(lines=[_line(9001, "SKU-1", 1, 20.0),
                                    _line(9002, "SKU-2", 3, 10.0, 7002)])
    _import(store_id, [payload])
    order = db.one("SELECT * FROM orders WHERE store_id=? AND external_order_id='8001'",
                   (store_id,))
    items = db.query("SELECT * FROM order_items WHERE order_id=?", (order["id"],))
    assert len(items) == 2
    assert sum(i["quantity"] for i in items) == 4
    assert float(order["total_sale"]) == 50.0


def test_association_variante_par_sku_et_cout_benefice():
    store_id = _store()
    supplier_id = _supplier()
    _product_with_variant(supplier_id, "SKU-1", cost=8.0, price=20.0)
    _import(store_id, [_order_payload()])
    order = db.one("SELECT * FROM orders WHERE store_id=?", (store_id,))
    item = db.one("SELECT * FROM order_items WHERE order_id=?", (order["id"],))
    assert item["item_state"] == "ready"
    assert item["product_id"] and item["variant_id"] and item["supplier_id"]
    # 2 × 8 € de coût, frais 2,9 % + 0,25 €
    assert float(order["total_cost"]) == 16.0
    expected_profit = round(40.0 - 16.0 - (40.0 * 0.029 + 0.25), 2)
    assert float(order["profit_estimated"]) == expected_profit


def test_commande_deja_importee_non_dupliquee():
    store_id = _store()
    supplier_id = _supplier()
    _product_with_variant(supplier_id, "SKU-1")
    _import(store_id, [_order_payload()])
    second = _import(store_id, [_order_payload()])
    assert second.created == 0
    assert db.one("SELECT COUNT(*) AS n FROM orders WHERE store_id=?", (store_id,))["n"] == 1
    assert db.one("SELECT COUNT(*) AS n FROM order_items")["n"] == 1


def test_variante_non_associee_mise_en_attente():
    store_id = _store()
    _supplier()
    _import(store_id, [_order_payload(lines=[_line(9100, "INCONNU", 1)])])
    order = db.one("SELECT * FROM orders WHERE store_id=?", (store_id,))
    item = db.one("SELECT * FROM order_items WHERE order_id=?", (order["id"],))
    assert item["item_state"] == "unmapped"
    assert order["review_required"] == 1


def test_adresse_incomplete_signalee():
    store_id = _store()
    supplier_id = _supplier()
    _product_with_variant(supplier_id, "SKU-1")
    payload = _order_payload()
    payload["shipping_address"] = {"name": "Jean", "address1": "",
                                   "city": "", "zip": "", "country": "France"}
    _import(store_id, [payload])
    order = db.one("SELECT * FROM orders WHERE store_id=?", (store_id,))
    assert order["review_required"] == 1
    assert "adresse incomplète" in (order["review_reason"] or "")


def test_import_detecte_annulation_distante():
    store_id = _store()
    supplier_id = _supplier()
    _product_with_variant(supplier_id, "SKU-1")
    _import(store_id, [_order_payload()])
    _import(store_id, [_order_payload(cancelled_at="2026-12-02T10:00:00Z",
                                      cancel_reason="customer")])
    order = db.one("SELECT * FROM orders WHERE store_id=?", (store_id,))
    assert order["status"] == "cancelled"
    assert db.one("SELECT COUNT(*) AS n FROM order_status_history "
                  "WHERE order_id=? AND new_value='cancelled'", (order["id"],))["n"] == 1


def test_import_detecte_remboursement():
    store_id = _store()
    supplier_id = _supplier()
    _product_with_variant(supplier_id, "SKU-1")
    _import(store_id, [_order_payload()])
    _import(store_id, [_order_payload(financial_status="refunded")])
    order = db.one("SELECT * FROM orders WHERE store_id=?", (store_id,))
    assert order["status"] == "refunded"


# ============================================================ FULFILLMENT
def _prepared_order(supplier_status: str = "available", **variant_kwargs):
    store_id = _store()
    supplier_id = _supplier(supplier_status)
    _product_with_variant(supplier_id, "SKU-1", **variant_kwargs)
    _import(store_id, [_order_payload()])
    order = db.one("SELECT * FROM orders WHERE store_id=?", (store_id,))
    return store_id, supplier_id, order


def test_preparation_commande_fournisseur():
    _, _, order = _prepared_order()
    report = fulfillment.prepare_supplier_orders(order["id"])
    assert not report.issues and report.prepared == 1
    so = db.one("SELECT * FROM supplier_orders WHERE order_id=?", (order["id"],))
    assert so["state"] == "awaiting_validation"
    assert so["reference"] is None
    assert db.one("SELECT COUNT(*) AS n FROM fulfillment_items fi "
                  "JOIN fulfillments f ON f.id=fi.fulfillment_id "
                  "WHERE f.order_id=?", (order["id"],))["n"] == 1
    assert db.one("SELECT COUNT(*) AS n FROM fulfillments WHERE order_id=?",
                  (order["id"],))["n"] == 1


def test_preparation_idempotente_pas_de_doublon_fournisseur():
    _, _, order = _prepared_order()
    fulfillment.prepare_supplier_orders(order["id"])
    fulfillment.prepare_supplier_orders(order["id"])
    assert db.one("SELECT COUNT(*) AS n FROM supplier_orders WHERE order_id=?",
                  (order["id"],))["n"] == 1
    assert db.one("SELECT COUNT(*) AS n FROM fulfillments WHERE order_id=?",
                  (order["id"],))["n"] == 1


def test_validation_humaine_obligatoire():
    _, _, order = _prepared_order()
    fulfillment.prepare_supplier_orders(order["id"])
    so = db.one("SELECT * FROM supplier_orders WHERE order_id=?", (order["id"],))
    # enregistrement refusé avant validation
    with pytest.raises(ValueError):
        fulfillment.record_supplier_order(so["id"], "REF-1", simulate=False)
    approved = fulfillment.validate_supplier_order(so["id"])
    assert approved["state"] == "approved"


def test_erreur_stock_insuffisant_mise_en_attente():
    _, _, order = _prepared_order(stock=1)
    report = fulfillment.prepare_supplier_orders(order["id"])
    assert report.issues and "stock insuffisant" in report.issues[0]
    refreshed = db.one("SELECT * FROM orders WHERE id=?", (order["id"],))
    assert refreshed["review_required"] == 1
    so = db.one("SELECT * FROM supplier_orders WHERE order_id=?", (order["id"],))
    assert so["state"] == "draft" and so["error"]


def test_erreur_prix_fournisseur_modifie():
    _, _, order = _prepared_order(supplier_cost=11.0)
    report = fulfillment.prepare_supplier_orders(order["id"])
    assert report.issues and "prix fournisseur modifié" in report.issues[0]


def test_fournisseur_indisponible():
    _, _, order = _prepared_order(supplier_status="error")
    report = fulfillment.prepare_supplier_orders(order["id"])
    assert report.issues and "indisponible" in report.issues[0]


def test_enregistrement_reference_fournisseur():
    _, _, order = _prepared_order()
    fulfillment.prepare_supplier_orders(order["id"])
    so = db.one("SELECT * FROM supplier_orders WHERE order_id=?", (order["id"],))
    fulfillment.validate_supplier_order(so["id"])
    result = fulfillment.record_supplier_order(so["id"], "ALI-12345", 16.0, simulate=False)
    assert result["state"] == "submitted" and result["reference"] == "ALI-12345"
    order2 = db.one("SELECT * FROM orders WHERE id=?", (order["id"],))
    assert order2["status"] == "ordered"
    item = db.one("SELECT * FROM order_items WHERE order_id=?", (order["id"],))
    assert item["supplier_order_ref"] == "ALI-12345"


def test_enregistrement_idempotent():
    _, _, order = _prepared_order()
    fulfillment.prepare_supplier_orders(order["id"])
    so = db.one("SELECT * FROM supplier_orders WHERE order_id=?", (order["id"],))
    fulfillment.validate_supplier_order(so["id"])
    fulfillment.record_supplier_order(so["id"], "REF-1", simulate=False)
    fulfillment.record_supplier_order(so["id"], "REF-2", simulate=False)
    refreshed = db.one("SELECT * FROM supplier_orders WHERE id=?", (so["id"],))
    assert refreshed["reference"] == "REF-1"
    assert db.one("SELECT COUNT(*) AS n FROM supplier_orders WHERE order_id=?",
                  (order["id"],))["n"] == 1


def test_simulation_n_enregistre_pas_la_commande():
    _, _, order = _prepared_order()
    fulfillment.prepare_supplier_orders(order["id"])
    so = db.one("SELECT * FROM supplier_orders WHERE order_id=?", (order["id"],))
    fulfillment.validate_supplier_order(so["id"])
    result = fulfillment.record_supplier_order(so["id"], "REF-SIM", simulate=True)
    assert result["simulated"] is True
    refreshed = db.one("SELECT * FROM supplier_orders WHERE id=?", (so["id"],))
    assert refreshed["state"] == "approved" and refreshed["reference"] is None


# ============================================================ TRACKING
def test_import_tracking_et_sync_shopify():
    _, _, order = _prepared_order()
    fulfillment.prepare_supplier_orders(order["id"])
    so = db.one("SELECT * FROM supplier_orders WHERE order_id=?", (order["id"],))
    fulfillment.validate_supplier_order(so["id"])
    fulfillment.record_supplier_order(so["id"], "REF-TRACK", simulate=False)
    ful = db.one("SELECT * FROM fulfillments WHERE order_id=?", (order["id"],))

    orders.record_tracking(order["id"], "TRK123456", "La Poste")
    refreshed = db.one("SELECT * FROM fulfillments WHERE id=?", (ful["id"],))
    assert refreshed["tracking_no"] == "TRK123456"
    assert db.one("SELECT COUNT(*) AS n FROM tracking_events WHERE order_id=?",
                  (order["id"],))["n"] == 1

    record: list = []
    report = fulfillment.sync_tracking_to_shopify(
        ful["id"], transport=_transport([], record, fulfillment_id=777))
    assert report.ok and not report.skipped
    assert any(method == "POST" and "fulfillmentCreate" in body
               for method, path, body in record)
    synced = db.one("SELECT * FROM fulfillments WHERE id=?", (ful["id"],))
    assert synced["shopify_fulfillment_id"].endswith("/777")
    order2 = db.one("SELECT * FROM orders WHERE id=?", (order["id"],))
    assert order2["status"] == "shipped"


def test_sync_tracking_idempotente():
    _, _, order = _prepared_order()
    fulfillment.prepare_supplier_orders(order["id"])
    so = db.one("SELECT * FROM supplier_orders WHERE order_id=?", (order["id"],))
    fulfillment.validate_supplier_order(so["id"])
    fulfillment.record_supplier_order(so["id"], "REF", simulate=False)
    orders.record_tracking(order["id"], "TRK1", "DHL")
    ful = db.one("SELECT * FROM fulfillments WHERE order_id=?", (order["id"],))
    fulfillment.sync_tracking_to_shopify(ful["id"], transport=_transport([]))
    record: list = []
    second = fulfillment.sync_tracking_to_shopify(ful["id"], transport=_transport([], record))
    assert second.skipped is True
    assert not record  # aucun appel réseau supplémentaire


def test_tracking_vide_refuse():
    _, _, order = _prepared_order()
    with pytest.raises(ValueError):
        orders.record_tracking(order["id"], "   ")


# ============================================================ ANNULATION / REMBOURSEMENT
def test_annulation_annule_commande_fournisseur_en_attente():
    _, _, order = _prepared_order()
    fulfillment.prepare_supplier_orders(order["id"])
    so = db.one("SELECT * FROM supplier_orders WHERE order_id=?", (order["id"],))
    orders.mark_cancelled(order["id"], "client a annulé")
    refreshed = db.one("SELECT * FROM orders WHERE id=?", (order["id"],))
    assert refreshed["status"] == "cancelled"
    assert db.one("SELECT state FROM supplier_orders WHERE id=?", (so["id"],))["state"] == "cancelled"
    assert db.one("SELECT COUNT(*) AS n FROM notifications WHERE kind='order_cancelled' "
                  "AND entity_id=?", (order["id"],))["n"] == 1


def test_remboursement_partiel_puis_total():
    _, _, order = _prepared_order()
    orders.mark_refunded(order["id"], 10.0)
    partial = db.one("SELECT * FROM orders WHERE id=?", (order["id"],))
    assert partial["status"] == "pending" and partial["refunded_total"] == 10.0
    orders.mark_refunded(order["id"], 40.0)
    total = db.one("SELECT * FROM orders WHERE id=?", (order["id"],))
    assert total["status"] == "refunded"


# ============================================================ REPRISE
def test_reprise_apres_redemarrage_sans_doublon():
    store_id = _store()
    supplier_id = _supplier()
    _product_with_variant(supplier_id, "SKU-1")
    _import(store_id, [_order_payload()])
    order = db.one("SELECT * FROM orders WHERE store_id=?", (store_id,))
    fulfillment.prepare_supplier_orders(order["id"])

    # redémarrage : ré-initialisation du schéma + ré-import complet
    db.init_db()
    report = _import(store_id, [_order_payload()], full=True)
    assert report.created == 0
    assert db.one("SELECT COUNT(*) AS n FROM orders WHERE store_id=?", (store_id,))["n"] == 1
    assert db.one("SELECT COUNT(*) AS n FROM order_items WHERE order_id=?",
                  (order["id"],))["n"] == 1
    fulfillment.prepare_supplier_orders(order["id"])
    assert db.one("SELECT COUNT(*) AS n FROM supplier_orders WHERE order_id=?",
                  (order["id"],))["n"] == 1


def test_annulation_distante_apres_preparation_n_ecrase_pas_tout():
    store_id = _store()
    supplier_id = _supplier()
    _product_with_variant(supplier_id, "SKU-1")
    _import(store_id, [_order_payload()])
    order = db.one("SELECT * FROM orders WHERE store_id=?", (store_id,))
    fulfillment.prepare_supplier_orders(order["id"])
    _import(store_id, [_order_payload(cancelled_at="2026-12-03T10:00:00Z")])
    refreshed = db.one("SELECT * FROM orders WHERE id=?", (order["id"],))
    assert refreshed["status"] == "cancelled"
    # l'annulation distante ne supprime pas l'historique ni les articles
    assert db.one("SELECT COUNT(*) AS n FROM order_items WHERE order_id=?",
                  (order["id"],))["n"] == 1


# ============================================================ HISTORIQUE SHOPIFY
def test_import_historique_partiel_signale_sans_read_all_orders():
    store_id = _store()
    supplier_id = _supplier()
    _product_with_variant(supplier_id, "SKU-1")
    transport = _graphql_transport([_order_payload()], scopes=["read_orders"])
    report = orders.import_orders(store_id, transport=transport, full=True)
    assert report.ok
    assert report.history_mode == "last_60_days"
    assert any("partiel" in message for message in report.messages)
    assert report.fetched == 1


def test_import_historique_etendu_avec_read_all_orders():
    store_id = _store()
    supplier_id = _supplier()
    _product_with_variant(supplier_id, "SKU-1")
    transport = _graphql_transport(
        [_order_payload()], scopes=["read_orders", "read_all_orders"])
    report = orders.import_orders(store_id, transport=transport, full=True)
    assert report.ok
    assert report.history_mode == "all_orders"
    assert not any("partiel" in message for message in report.messages)
    assert report.fetched == 1


