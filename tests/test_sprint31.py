"""Tests Sprint 3.1 : connecteur Shopify 100 % GraphQL."""
from __future__ import annotations

import json

import httpx
import pytest

from app import db, idempotency
from app.connectors import shopify
from app.connectors.store_base import (
    ConnectorAuthError, ConnectorConflict, ConnectorError, ConnectorUncertain,
)

STORE = {"domain": "demo.myshopify.com"}
CREDS = {"api_token": "shpat_SECRET_TOKEN"}


@pytest.fixture(scope="module", autouse=True)
def _schema():
    db.init_db()


@pytest.fixture(autouse=True)
def _clean_operations():
    db.execute("DELETE FROM external_operations")
    yield
    db.execute("DELETE FROM external_operations")


def _connector(transport) -> shopify.ShopifyConnector:
    return shopify.ShopifyConnector(STORE, CREDS, transport=transport)


def _body(request: httpx.Request) -> dict:
    try:
        return json.loads(request.content.decode() or "{}")
    except ValueError:
        return {}


def test_version_par_defaut_et_configurable(monkeypatch):
    monkeypatch.delenv("SHOPIFY_API_VERSION", raising=False)
    assert shopify.api_version() == "2026-10"
    monkeypatch.setenv("SHOPIFY_API_VERSION", "2027-01")
    assert shopify.api_version() == "2027-01"
    assert "2026-10" in shopify.DEFAULT_API_VERSION


def test_endpoint_unique_graphql_et_version_dans_url():
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, json={"data": {"products": {
            "nodes": [], "pageInfo": {"hasNextPage": False, "endCursor": None}}}})

    connector = _connector(httpx.MockTransport(handler))
    connector.fetch_listings()
    assert seen == ["/admin/api/2026-10/graphql.json"]
    assert not any(path.endswith(".json") and "graphql" not in path for path in seen)


def test_aucune_fuite_de_jeton_dans_le_corps():
    captured: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request.content.decode())
        return httpx.Response(200, json={"data": {"products": {
            "nodes": [], "pageInfo": {"hasNextPage": False, "endCursor": None}}}})

    _connector(httpx.MockTransport(handler)).fetch_listings()
    assert all("shpat_SECRET_TOKEN" not in body for body in captured)


def test_erreur_graphql_levee_explicitement():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"errors": [
            {"message": "Field does not exist", "extensions": {"code": "BAD"}}]})

    with pytest.raises(ConnectorError) as exc:
        _connector(httpx.MockTransport(handler)).fetch_listings()
    assert "Field does not exist" in str(exc.value)


def test_throttling_signale():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"errors": [
            {"message": "Throttled", "extensions": {"code": "THROTTLED"}}]})

    with pytest.raises(ConnectorError) as exc:
        _connector(httpx.MockTransport(handler)).fetch_listings()
    assert "débit" in str(exc.value)


def test_jeton_refuse_declenche_auth():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"errors": "unauthorized"})

    with pytest.raises(ConnectorAuthError):
        _connector(httpx.MockTransport(handler)).fetch_listings()


def test_http_403_indique_un_probleme_d_acces_ou_de_portee():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403)

    with pytest.raises(ConnectorError, match="jeton Admin API actif"):
        _connector(httpx.MockTransport(handler)).fetch_listings()


def test_connection_utilise_currency_code_et_detecte_scopes():
    def handler(request: httpx.Request) -> httpx.Response:
        body = _body(request)
        if "currentAppInstallation" in body.get("query", ""):
            return httpx.Response(200, json={"data": {"currentAppInstallation": {
                "accessScopes": [{"handle": "read_products"}]}}})
        return httpx.Response(200, json={"data": {"shop": {
            "name": "Ma Boutique", "currencyCode": "CAD",
            "myshopifyDomain": "demo.myshopify.com"}}})

    result = _connector(httpx.MockTransport(handler)).test_connection()
    assert result.ok and result.status == "connected"
    assert result.details["currency"] == "CAD"
    assert result.details["api_version"] == "2026-10"
    assert "write_products" in result.details["missing_scopes"]
    assert "read_orders" in result.details["missing_scopes"]


def test_prix_via_mutation_bulk_sans_directive_non_documentee():
    bodies: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = _body(request)
        bodies.append(payload)
        if "productVariantsBulkUpdate" in payload.get("query", ""):
            return httpx.Response(200, json={"data": {"productVariantsBulkUpdate": {
                "productVariants": [{"id": "v", "price": "12.34"}],
                "userErrors": []}}})
        return httpx.Response(200, json={"data": {"productVariant": {
            "id": "v", "price": "10.00",
            "product": {"id": "gid://shopify/Product/111"}}}})

    result = _connector(httpx.MockTransport(handler)).update_price("222", 12.34)
    assert result["ok"] is True
    mutation = bodies[-1]
    assert "@idempotent" not in mutation["query"]
    assert "idempotencyKey" not in mutation["variables"]
    assert mutation["variables"]["productId"] == "gid://shopify/Product/111"
    assert mutation["variables"]["variants"][0]["price"] == "12.34"
    row = db.one("SELECT * FROM external_operations WHERE operation='update_price'")
    assert row["state"] == "confirmed"


def test_prix_idempotence_locale_evite_double_mutation():
    calls = {"mutation": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        payload = _body(request)
        if "productVariantsBulkUpdate" in payload.get("query", ""):
            calls["mutation"] += 1
            return httpx.Response(200, json={"data": {"productVariantsBulkUpdate": {
                "productVariants": [], "userErrors": []}}})
        return httpx.Response(200, json={"data": {"productVariant": {
            "id": "v", "price": "10.00",
            "product": {"id": "gid://shopify/Product/111"}}}})

    connector = _connector(httpx.MockTransport(handler))
    first = connector.update_price("222", 12.34)
    second = connector.update_price("222", 12.34)
    assert first["ok"] and second["ok"]
    assert calls["mutation"] == 1


def test_prix_timeout_verifie_avant_retry():
    state = {"timed_out": False, "mutation": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        payload = _body(request)
        query = payload.get("query", "")
        if "productVariantsBulkUpdate" in query:
            state["mutation"] += 1
            if not state["timed_out"]:
                state["timed_out"] = True
                raise httpx.ReadTimeout("timeout simulé", request=request)
            return httpx.Response(200, json={"data": {"productVariantsBulkUpdate": {
                "productVariants": [], "userErrors": []}}})
        # après le timeout, la boutique reflète le prix appliqué
        price = "12.34" if state["timed_out"] else "10.00"
        return httpx.Response(200, json={"data": {"productVariant": {
            "id": "v", "price": price,
            "product": {"id": "gid://shopify/Product/111"}}}})

    connector = _connector(httpx.MockTransport(handler))
    with pytest.raises(ConnectorUncertain):
        connector.update_price("222", 12.34)
    row = db.one("SELECT * FROM external_operations")
    assert row["state"] == "uncertain"

    # deuxième appel : vérification distante, aucun nouvel envoi
    result = connector.update_price("222", 12.34)
    assert result.get("recovered") is True
    assert state["mutation"] == 1
    assert db.one("SELECT state FROM external_operations")["state"] == "confirmed"


def test_stock_compare_and_swap_et_idempotent():
    bodies: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = _body(request)
        bodies.append(payload)
        query = payload.get("query", "")
        if "inventorySetQuantities" in query:
            return httpx.Response(200, json={"data": {"inventorySetQuantities": {
                "inventoryAdjustmentGroup": None, "userErrors": []}}})
        if "inventoryItem(id:" in query:
            return httpx.Response(200, json={"data": {"inventoryItem": {
                "id": "i", "inventoryLevel": {"quantities": [
                    {"name": "available", "quantity": 7}]}}}})
        if "locations(" in query:
            return httpx.Response(200, json={"data": {"shop": {"locations": {
                "nodes": [{"id": "gid://shopify/Location/1", "isActive": True}]}}}})
        return httpx.Response(200, json={"data": {}})

    result = _connector(httpx.MockTransport(handler)).update_stock(
        "222", 12, inventory_item_id="9")
    assert result == {"ok": True, "available": 12, "previous": 7}
    mutation = bodies[-1]
    assert "@idempotent" in mutation["query"]
    quantity = mutation["variables"]["input"]["quantities"][0]
    assert quantity["changeFromQuantity"] == 7
    assert quantity["quantity"] == 12
    assert "ignoreCompareQuantity" not in mutation["variables"]["input"]
    assert "ignoreCompareQuantity" not in mutation["query"]


def test_stock_conflit_change_from_quantity_stale():
    def handler(request: httpx.Request) -> httpx.Response:
        payload = _body(request)
        query = payload.get("query", "")
        if "inventorySetQuantities" in query:
            return httpx.Response(200, json={"data": {"inventorySetQuantities": {
                "inventoryAdjustmentGroup": None,
                "userErrors": [{
                    "field": ["input", "quantities"],
                    "code": "CHANGE_FROM_QUANTITY_STALE",
                    "message": "The changeFromQuantity is stale",
                }]}}})
        if "inventoryItem(id:" in query:
            return httpx.Response(200, json={"data": {"inventoryItem": {
                "id": "i", "inventoryLevel": {"quantities": [
                    {"name": "available", "quantity": 7}]}}}})
        if "locations(" in query:
            return httpx.Response(200, json={"data": {"shop": {"locations": {
                "nodes": [{"id": "gid://shopify/Location/1", "isActive": True}]}}}})
        return httpx.Response(200, json={"data": {}})

    with pytest.raises(ConnectorConflict) as exc:
        _connector(httpx.MockTransport(handler)).update_stock(
            "222", 12, inventory_item_id="9")
    assert "obsolète" in str(exc.value)


def test_fulfillment_create_graphql_et_user_errors():
    bodies: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = _body(request)
        bodies.append(payload)
        query = payload.get("query", "")
        if "fulfillmentCreate" in query:
            return httpx.Response(200, json={"data": {"fulfillmentCreate": {
                "fulfillment": {"id": "gid://shopify/Fulfillment/1"},
                "userErrors": []}}})
        return httpx.Response(200, json={"data": {"order": {
            "fulfillmentOrders": {"nodes": [{
                "id": "gid://shopify/FulfillmentOrder/4", "status": "OPEN",
                "lineItems": {"nodes": [{
                    "id": "gid://shopify/FulfillmentOrderLineItem/3",
                    "remainingQuantity": 2}]},
            }]}}}})

    connector = _connector(httpx.MockTransport(handler))
    result = connector.create_fulfillment("123", "TRK1", "DHL")
    assert result["id"].endswith("/1")
    variables = bodies[-1]["variables"]["fulfillment"]
    assert "@idempotent" not in bodies[-1]["query"]
    assert variables["lineItemsByFulfillmentOrder"][0]["fulfillmentOrderId"] \
        == "gid://shopify/FulfillmentOrder/4"
    assert variables["trackingInfo"] == {"number": "TRK1", "company": "DHL"}


def test_user_errors_remontes():
    def handler(request: httpx.Request) -> httpx.Response:
        if "fulfillmentCreate" in _body(request).get("query", ""):
            return httpx.Response(200, json={"data": {"fulfillmentCreate": {
                "fulfillment": None,
                "userErrors": [{"field": ["fulfillment"], "message": "Invalid"}]}}})
        return httpx.Response(200, json={"data": {"order": {
            "fulfillmentOrders": {"nodes": [{
                "id": "gid://shopify/FulfillmentOrder/4", "status": "OPEN",
                "lineItems": {"nodes": []}}]}}}})

    with pytest.raises(ConnectorError) as exc:
        _connector(httpx.MockTransport(handler)).create_fulfillment("1", "TRK")
    assert "Invalid" in str(exc.value)


def test_tracking_utilise_fulfillment_tracking_info_update():
    bodies: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = _body(request)
        bodies.append(payload)
        query = payload.get("query", "")
        if "fulfillmentTrackingInfoUpdate" in query:
            return httpx.Response(200, json={"data": {
                "fulfillmentTrackingInfoUpdate": {
                    "fulfillment": {"id": "gid://shopify/Fulfillment/5"},
                    "userErrors": []}}})
        return httpx.Response(200, json={"data": {"order": {"fulfillments": {
            "nodes": [{"id": "gid://shopify/Fulfillment/5",
                       "trackingInfo": {"number": "TRK1", "company": "DHL"}}]}}}})

    result = _connector(httpx.MockTransport(handler)).update_tracking(
        "1", "TRK1", "DHL")
    assert result["id"].endswith("/5")
    variables = bodies[-1]["variables"]
    assert variables["fulfillmentId"] == "gid://shopify/Fulfillment/5"
    assert variables["trackingInfoInput"]["number"] == "TRK1"


def test_fulfillment_timeout_puis_relecture_sans_double_envoi():
    state = {"create": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        payload = _body(request)
        query = payload.get("query", "")
        if "fulfillmentCreate" in query:
            state["create"] += 1
            if state["create"] == 1:
                raise httpx.ReadTimeout("timeout simulé", request=request)
            return httpx.Response(200, json={"data": {"fulfillmentCreate": {
                "fulfillment": {"id": "gid://shopify/Fulfillment/2"},
                "userErrors": []}}})
        if "fulfillments(" in query:
            nodes = [] if state["create"] == 0 else [{
                "id": "gid://shopify/Fulfillment/9", "status": "SUCCESS",
                "trackingInfo": {"number": "TRK1", "company": "DHL"}}]
            return httpx.Response(200, json={"data": {"order": {
                "fulfillments": {"nodes": nodes}}}})
        return httpx.Response(200, json={"data": {"order": {
            "fulfillmentOrders": {"nodes": [{
                "id": "gid://shopify/FulfillmentOrder/4", "status": "OPEN",
                "lineItems": {"nodes": [{
                    "id": "gid://shopify/FulfillmentOrderLineItem/3",
                    "remainingQuantity": 2}]}}]}}}})

    connector = _connector(httpx.MockTransport(handler))
    with pytest.raises(ConnectorUncertain):
        connector.create_fulfillment("123", "TRK1", "DHL")
    assert db.one("SELECT state FROM external_operations")["state"] == "uncertain"

    result = connector.create_fulfillment("123", "TRK1", "DHL")
    assert result["id"].endswith("/9")
    assert state["create"] == 1
    assert db.one("SELECT state FROM external_operations")["state"] == "confirmed"


def test_fulfillment_incertain_sans_trace_refuse_retry_aveugle():
    state = {"create": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        payload = _body(request)
        query = payload.get("query", "")
        if "fulfillmentCreate" in query:
            state["create"] += 1
            raise httpx.ReadTimeout("timeout simulé", request=request)
        if "fulfillments(" in query:
            return httpx.Response(200, json={"data": {"order": {
                "fulfillments": {"nodes": []}}}})
        return httpx.Response(200, json={"data": {"order": {
            "fulfillmentOrders": {"nodes": [{
                "id": "gid://shopify/FulfillmentOrder/4", "status": "OPEN",
                "lineItems": {"nodes": [{
                    "id": "gid://shopify/FulfillmentOrderLineItem/3",
                    "remainingQuantity": 2}]}}]}}}})

    connector = _connector(httpx.MockTransport(handler))
    with pytest.raises(ConnectorUncertain):
        connector.create_fulfillment("123", "TRK1", "DHL")
    with pytest.raises(ConnectorUncertain):
        connector.create_fulfillment("123", "TRK1", "DHL")
    assert state["create"] == 1


def test_historique_limite_sans_read_all_orders():
    def handler(request: httpx.Request) -> httpx.Response:
        body = _body(request)
        if "currentAppInstallation" in body.get("query", ""):
            return httpx.Response(200, json={"data": {"currentAppInstallation": {
                "accessScopes": [{"handle": "read_orders"}]}}})
        return httpx.Response(200, json={"data": {"shop": {
            "name": "B", "currencyCode": "EUR"}}})

    access = _connector(httpx.MockTransport(handler)).history_access()
    assert access["mode"] == "last_60_days"
    assert access["extended"] is False
    assert "read_all_orders" in access["message"]


def test_historique_etendu_avec_read_all_orders():
    def handler(request: httpx.Request) -> httpx.Response:
        body = _body(request)
        if "currentAppInstallation" in body.get("query", ""):
            return httpx.Response(200, json={"data": {"currentAppInstallation": {
                "accessScopes": [{"handle": "read_orders"},
                                 {"handle": "read_all_orders"}]}}})
        return httpx.Response(200, json={"data": {"shop": {
            "name": "B", "currencyCode": "EUR"}}})

    access = _connector(httpx.MockTransport(handler)).history_access()
    assert access["mode"] == "all_orders"
    assert access["extended"] is True


def test_permissions_fulfillment_alternatives():
    granted = ["read_orders", "write_merchant_managed_fulfillment_orders"]
    def handler(request: httpx.Request) -> httpx.Response:
        body = _body(request)
        if "currentAppInstallation" in body.get("query", ""):
            return httpx.Response(200, json={"data": {"currentAppInstallation": {
                "accessScopes": [{"handle": handle} for handle in granted]}}})
        return httpx.Response(200, json={"data": {"shop": {
            "name": "B", "currencyCode": "EUR"}}})

    result = _connector(httpx.MockTransport(handler)).test_connection()
    groups = result.details["scope_groups"]
    assert groups["fulfillment"]["ok"] is True
    assert groups["fulfillment"]["missing"] == []
    assert "write_fulfillments" not in result.details["missing_scopes"]
    # lecture d'historique encore absente
    assert "read_all_orders" in result.details["missing_scopes"]


def test_normalize_order_decimal_et_variante():
    raw = {
        "id": "gid://shopify/Order/8001",
        "name": "#DM-1",
        "currencyCode": "EUR",
        "createdAt": "2026-12-01T10:00:00Z",
        "totalPriceSet": {"shopMoney": {"amount": "55.00"}},
        "totalTaxSet": {"shopMoney": {"amount": "5.00"}},
        "totalDiscountsSet": {"shopMoney": {"amount": "4.97"}},
        "displayFinancialStatus": "PAID",
        "displayFulfillmentStatus": "UNFULFILLED",
        "lineItems": {"nodes": [{
            "id": "gid://shopify/LineItem/1",
            "title": "Article",
            "sku": "SKU-1",
            "quantity": 3,
            "variant": {"id": "gid://shopify/ProductVariant/222",
                        "product": {"id": "gid://shopify/Product/111"}},
            "originalUnitPriceSet": {"shopMoney": {"amount": "19.99"}},
            "discountedTotalSet": {"shopMoney": {"amount": "55.00"}},
            "taxLines": [],
        }]},
        "customer": {"firstName": "Jean", "lastName": "Dupont"},
        "shippingAddress": {"address1": "1 rue X", "city": "Lyon",
                            "zip": "69000", "countryCodeV2": "FR"},
    }
    order = shopify.normalize_order(raw)
    assert order["external_order_id"] == "8001"
    assert order["currency"] == "EUR"
    assert order["financial_status"] == "paid"
    assert order["fulfillment_status"] == ""
    assert order["items"][0]["external_variant_id"] == "222"
    assert order["items"][0]["sale_price"] == 55.0
    assert abs(order["items"][0]["discount_amount"] - 4.97) < 0.001
    assert order["shipping_address"]["city"] == "Lyon"
    assert "raw" in order and order["raw"]["id"].endswith("/8001")
