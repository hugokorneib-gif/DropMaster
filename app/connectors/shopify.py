"""Connecteur Shopify — API Admin GraphQL (Sprint 3.1).

REST Admin est legacy : ce connecteur n'utilise plus qu'un seul endpoint,
``POST /admin/api/{version}/graphql.json``.

Points de conception :
  - version API configurable (``SHOPIFY_API_VERSION``), défaut ``2026-10`` ;
  - erreurs GraphQL explicites (HTTP 200 + ``errors[]``) ;
  - détection des portées (scopes) réellement accordées ;
  - stock envoyé avec compare-and-swap (``changeFromQuantity``) et
    directive ``@idempotent`` ;
  - aucune donnée personnelle journalisée.
"""
from __future__ import annotations

import json
import os
import re
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from .store_base import (
    ConnectionResult, ConnectorAuthError, ConnectorConflict, ConnectorError,
    ConnectorUncertain, StoreConnector,
)
from .. import idempotency

DEFAULT_API_VERSION = "2026-10"

# Exigences de portées réellement documentées par Shopify (2026-10).
# Les trois portées d'expédition sont alternatives : une seule suffit.
SCOPE_REQUIREMENTS = {
    "products_read": {"all": ["read_products"]},
    "products_write": {"all": ["read_products", "write_products"]},
    "inventory": {"all": ["read_inventory", "write_inventory"]},
    "orders": {"all": ["read_orders"]},
    "orders_history": {"all": ["read_orders", "read_all_orders"]},
    "fulfillment": {
        "all": ["read_orders"],
        "any": [
            "write_assigned_fulfillment_orders",
            "write_merchant_managed_fulfillment_orders",
            "write_third_party_fulfillment_orders",
        ],
    },
}

ADVISORY_PERMISSIONS = ("fulfill_and_ship_orders",)

REQUIRED_SCOPES = sorted({
    scope
    for requirement in SCOPE_REQUIREMENTS.values()
    for scope in requirement.get("all", []) + requirement.get("any", [])
})


def api_version() -> str:
    """Version GraphQL active. Toujours lue à l'exécution, jamais figée."""
    value = (os.environ.get("SHOPIFY_API_VERSION") or "").strip()
    return value or DEFAULT_API_VERSION


def normalize_domain(raw: str) -> str:
    d = (raw or "").strip().lower()
    d = re.sub(r"^https?://", "", d)
    d = d.split("/")[0]
    return d


def gid(kind: str, value: Any) -> str:
    """Identifiant global Shopify. Accepte déjà un GID complet."""
    text = str(value or "").strip()
    if text.startswith("gid://"):
        return text
    return f"gid://shopify/{kind}/{text}"


def numeric_id(value: Any) -> str:
    """Extrait l'identifiant numérique d'un GID Shopify."""
    text = str(value or "")
    return text.rsplit("/", 1)[-1] if text else ""


def money(value: Any) -> Decimal:
    """Montant Shopify -> Decimal, sans passer par un flottant intermédiaire."""
    if isinstance(value, Decimal):
        return value
    if isinstance(value, dict):
        value = (value.get("shopMoney") or {}).get("amount")
    try:
        return Decimal(str(value or "0"))
    except (InvalidOperation, ValueError):
        return Decimal("0")


def _err_text(errors: list[dict]) -> str:
    parts = []
    for error in errors or []:
        message = (error or {}).get("message") or "erreur GraphQL"
        code = (error or {}).get("extensions", {}).get("code")
        parts.append(f"{code}: {message}" if code else message)
    return " | ".join(parts) or "erreur GraphQL inconnue"


class ShopifyConnector(StoreConnector):
    channel = "shopify"
    capabilities = {"products", "prices", "stock", "orders", "tracking"}
    requires = ("domain", "token")

    # --- contexte -------------------------------------------------------
    @property
    def domain(self) -> str:
        return normalize_domain(self.store.get("domain") or "")

    @property
    def token(self) -> str:
        return (self.credentials.get("api_token") or "").strip()

    def _client(self) -> httpx.Client:
        return httpx.Client(
            timeout=30,
            headers={"X-Shopify-Access-Token": self.token,
                     "Content-Type": "application/json"},
            transport=self.transport,
        )

    # --- transport GraphQL ---------------------------------------------
    def _graphql(self, query: str, variables: dict | None = None) -> dict:
        """Un seul endpoint. Lève explicitement sur erreur GraphQL."""
        url = f"https://{self.domain}/admin/api/{api_version()}/graphql.json"
        body = {"query": query, "variables": variables or {}}
        try:
            with self._client() as client:
                response = client.post(url, content=json.dumps(body))
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise ConnectorUncertain(
                f"réponse Shopify incertaine ({type(exc).__name__}) : "
                "vérification distante requise"
            ) from exc
        except httpx.HTTPError as exc:
            raise ConnectorError(
                f"connexion Shopify impossible: {type(exc).__name__}"
            ) from exc
        if response.status_code == 401:
            raise ConnectorAuthError(
                "jeton Shopify invalide, expiré ou révoqué (HTTP 401)"
            )
        if response.status_code == 403:
            raise ConnectorError(
                "Shopify a refusé l'accès (HTTP 403). Vérifiez qu'il s'agit "
                "d'un jeton Admin API actif, que l'application est installée "
                "sur cette boutique et que ses autorisations sont accordées."
            )
        if response.status_code >= 400:
            raise ConnectorError(
                f"Shopify HTTP {response.status_code}: {response.text[:180]}"
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise ConnectorError("réponse Shopify non JSON") from exc
        if not isinstance(payload, dict):
            raise ConnectorError("réponse Shopify inattendue")

        errors = payload.get("errors") or []
        if errors:
            codes = {
                (e or {}).get("extensions", {}).get("code")
                for e in errors
            }
            message = _err_text(errors)
            if "THROTTLED" in codes:
                raise ConnectorError(
                    f"limite de débit Shopify atteinte ({message})"
                )
            if "ACCESS_DENIED" in codes or "UNAUTHORIZED" in codes:
                raise ConnectorError(
                    "portée Shopify insuffisante ou refusée : " + message
                )
            raise ConnectorError(f"Shopify GraphQL: {message}")
        data = payload.get("data")
        if not isinstance(data, dict):
            raise ConnectorError("réponse Shopify sans données")
        return data

    def _mutation(self, query: str, variables: dict | None = None) -> dict:
        """Mutation avec remontée explicite des ``userErrors``."""
        data = self._graphql(query, variables)
        for key, value in data.items():
            if isinstance(value, dict):
                user_errors = value.get("userErrors") or []
                if user_errors:
                    codes = {(e or {}).get("code") for e in user_errors}
                    message = " | ".join(
                        e.get("message", "erreur") for e in user_errors)
                    if "CHANGE_FROM_QUANTITY_STALE" in codes:
                        raise ConnectorConflict(
                            "quantité Shopify obsolète (compare-and-swap) : "
                            "relisez le stock avant de réessayer — " + message)
                    raise ConnectorError(f"Shopify {key}: {message}")
        return data

    def _scopes(self) -> list[str] | None:
        """Portées accordées, ou None si l'information n'a pas pu être lue."""
        cached = getattr(self, "_granted_scopes", "unset")
        if cached != "unset":
            return cached
        try:
            data = self._graphql(
                "query { currentAppInstallation { accessScopes { handle } } }"
            )
        except ConnectorError:
            self._granted_scopes = None
            return None
        scopes = (
            (data.get("currentAppInstallation") or {}).get("accessScopes") or []
        )
        self._granted_scopes = sorted(
            {(s or {}).get("handle") for s in scopes if s})
        return self._granted_scopes

    def scope_report(self, granted: list[str] | None = None) -> dict:
        """Compare les exigences documentées aux portées réellement accordées."""
        readable = True
        if granted is None:
            granted = self._scopes()
            if granted is None:
                readable = False
                granted = []
        granted = set(granted)
        groups: dict[str, dict] = {}
        missing: list[str] = []
        for name, requirement in SCOPE_REQUIREMENTS.items():
            lacking = [s for s in requirement.get("all", []) if s not in granted]
            alternatives = requirement.get("any") or []
            if alternatives and not any(s in granted for s in alternatives):
                lacking += alternatives
            groups[name] = {
                "ok": (not lacking) if readable else None,
                "missing": lacking if readable else [],
            }
            if readable:
                missing += [s for s in lacking if s not in missing]
        advisory = {p: (p in granted) if readable else None
                    for p in ADVISORY_PERMISSIONS}
        return {"groups": groups, "missing": missing,
                "advisory": advisory, "readable": readable}

    # --- historique des commandes --------------------------------------
    def history_access(self) -> dict:
        """Distingue 60 jours, historique étendu et accès inconnu."""
        granted = self._scopes()
        if granted is None:
            return {"mode": "unknown", "extended": False,
                    "message": "portées Shopify illisibles : historique non garanti"}
        if "read_all_orders" in granted:
            return {"mode": "all_orders", "extended": True,
                    "message": "historique étendu autorisé (read_all_orders)"}
        return {"mode": "last_60_days", "extended": False,
                "message": ("historique limité aux 60 derniers jours : "
                            "read_all_orders absent")}

    # --- connexion ------------------------------------------------------
    def test_connection(self) -> ConnectionResult:
        if not self.domain:
            return ConnectionResult(False, "not_configured", "Domaine boutique manquant")
        if not self.token:
            return ConnectionResult(False, "not_configured", "Jeton Admin API manquant")
        try:
            data = self._graphql(
                "query { shop { name currencyCode myshopifyDomain } }"
            )
        except ConnectorAuthError as exc:
            return ConnectionResult(False, "expired", str(exc))
        except ConnectorError as exc:
            return ConnectionResult(False, "error", str(exc))
        shop = data.get("shop") or {}
        report = self.scope_report()
        history = self.history_access()

        details: dict[str, Any] = {
            "domain": shop.get("myshopifyDomain") or self.domain,
            "currency": shop.get("currencyCode"),
            "api_version": api_version(),
            "scopes": self._scopes(),
            "scopes_readable": report.get("readable", True),
            "missing_scopes": report["missing"],
            "scope_groups": report["groups"],
            "advisory_permissions": report["advisory"],
            "orders_history": history,
        }
        message = f"Boutique « {shop.get('name', self.domain)} » joignable"
        if report["missing"]:
            message += (" — portées manquantes : " + ", ".join(report["missing"]))
        if report["advisory"].get("fulfill_and_ship_orders") is False:
            message += " — permission fulfill_and_ship_orders non détectée"
        return ConnectionResult(True, "connected", message, details)

    # --- lecture produits ----------------------------------------------
    _PRODUCTS_QUERY = """
    query Products($first: Int!, $after: String) {
      products(first: $first, after: $after) {
        pageInfo { hasNextPage endCursor }
        nodes {
          id
          title
          updatedAt
          variants(first: 100) {
            nodes {
              id
              sku
              price
              inventoryQuantity
              inventoryItem { id }
            }
          }
        }
      }
    }
    """

    def fetch_listings(self, limit: int = 250) -> list[dict]:
        wanted = max(1, int(limit))
        out: list[dict] = []
        after = None
        while len(out) < wanted:
            data = self._graphql(
                self._PRODUCTS_QUERY,
                {"first": min(250, wanted - len(out)), "after": after},
            )
            products = data.get("products") or {}
            for product in products.get("nodes") or []:
                variants = []
                for variant in (product.get("variants") or {}).get("nodes") or []:
                    variants.append({
                        "id": numeric_id(variant.get("id")),
                        "sku": variant.get("sku") or "",
                        "price": float(money(variant.get("price"))),
                        "stock": int(variant.get("inventoryQuantity") or 0),
                        "inventory_item_id": numeric_id(
                            (variant.get("inventoryItem") or {}).get("id")
                        ),
                    })
                out.append({
                    "id": numeric_id(product.get("id")),
                    "title": product.get("title") or "",
                    "updated_at": product.get("updatedAt"),
                    "variants": variants,
                })
            page = products.get("pageInfo") or {}
            if not page.get("hasNextPage") or not page.get("endCursor"):
                break
            after = page["endCursor"]
        return out[:wanted]

    # --- écriture prix --------------------------------------------------
    _VARIANT_PRODUCT_QUERY = """
    query VariantProduct($id: ID!) {
      productVariant(id: $id) { id price product { id } }
    }
    """

    # Pas de directive @idempotent : non documentée pour cette mutation.
    # L'idempotence est assurée localement par external_operations.
    _PRICE_MUTATION = """
    mutation SetPrice($productId: ID!, $variants: [ProductVariantsBulkInput!]!) {
      productVariantsBulkUpdate(productId: $productId, variants: $variants) {
        productVariants { id price }
        userErrors { field code message }
      }
    }
    """

    @property
    def store_ref(self) -> str:
        return str(self.store.get("id") or self.domain or "default")

    def _begin_operation(self, key: str, operation: str, params: dict) -> dict:
        try:
            return idempotency.begin(
                key, operation, params, store_id=self.store.get("id"))
        except idempotency.OperationInProgress as exc:
            raise ConnectorError(str(exc)) from exc
        except idempotency.IdempotencyMismatch as exc:
            raise ConnectorError(str(exc)) from exc

    def _variant_state(self, external_variant_id: str) -> dict:
        data = self._graphql(
            self._VARIANT_PRODUCT_QUERY,
            {"id": gid("ProductVariant", external_variant_id)},
        )
        return data.get("productVariant") or {}

    def update_price(self, external_variant_id: str, price: float) -> dict:
        target = round(float(price), 2)
        key = f"price:{self.store_ref}:{external_variant_id}:{target:.2f}"
        op = self._begin_operation(
            key, "update_price",
            {"variant": str(external_variant_id), "price": f"{target:.2f}"})

        if op["state"] == "confirmed":
            return idempotency.cached_response(op) or {"ok": True, "cached": True}
        if op["state"] == "failed":
            raise ConnectorError(idempotency.last_error(op))

        variant = self._variant_state(external_variant_id)
        if op["state"] in ("sent", "uncertain"):
            # Résultat inconnu : on vérifie l'état distant avant tout renvoi.
            if abs(float(money(variant.get("price"))) - target) <= 0.005:
                result = {"ok": True, "variant": variant, "recovered": True}
                idempotency.confirm(key, response=result)
                return result

        product = ((variant.get("product") or {}).get("id"))
        if not product:
            idempotency.fail(key, "produit Shopify introuvable pour cette variante")
            raise ConnectorError("produit Shopify introuvable pour cette variante")

        idempotency.mark_sent(key)
        try:
            result = self._mutation(
                self._PRICE_MUTATION,
                {
                    "productId": product,
                    "variants": [{"id": gid("ProductVariant", external_variant_id),
                                  "price": f"{target:.2f}"}],
                },
            )
        except ConnectorUncertain as exc:
            idempotency.uncertain(key, str(exc))
            raise
        except ConnectorError as exc:
            idempotency.fail(key, str(exc))
            raise

        updated = (result.get("productVariantsBulkUpdate") or {}).get(
            "productVariants") or []
        payload = {"ok": True, "variant": updated[0] if updated else {}}
        idempotency.confirm(key, response=payload)
        return payload

    # --- inventaire -----------------------------------------------------
    _LOCATION_QUERY = """
    query Location {
      shop { locations(first: 10) { nodes { id isActive } } }
    }
    """

    def _primary_location(self) -> str:
        data = self._graphql(self._LOCATION_QUERY)
        locations = ((data.get("shop") or {}).get("locations") or {}).get("nodes") or []
        active = [loc for loc in locations if loc.get("isActive", True)]
        if not active:
            raise ConnectorError("aucun emplacement Shopify actif")
        return active[0]["id"]

    _INVENTORY_QUERY = """
    query Inventory($id: ID!, $locationId: ID!) {
      inventoryItem(id: $id) {
        id
        inventoryLevel(locationId: $locationId) {
          quantities(names: ["available"]) { name quantity }
        }
      }
    }
    """

    def _current_quantity(self, inventory_item_gid: str, location_gid: str) -> int:
        data = self._graphql(
            self._INVENTORY_QUERY,
            {"id": inventory_item_gid, "locationId": location_gid},
        )
        level = (data.get("inventoryItem") or {}).get("inventoryLevel") or {}
        for row in level.get("quantities") or []:
            if row.get("name") == "available":
                return int(row.get("quantity") or 0)
        return 0

    _STOCK_MUTATION = """
    mutation SetStock($input: InventorySetQuantitiesInput!, $key: String!)
    @idempotent(key: $key) {
      inventorySetQuantities(input: $input) {
        inventoryAdjustmentGroup { createdAt reason }
        userErrors { field code message }
      }
    }
    """

    def update_stock(self, external_variant_id: str, stock: int,
                     inventory_item_id: str | None = None) -> dict:
        item_gid = gid("InventoryItem", inventory_item_id or
                       self.inventory_item_id(external_variant_id))
        location_gid = self._primary_location()
        # Compare-and-swap : la quantité attendue est relue juste avant l'envoi.
        current = self._current_quantity(item_gid, location_gid)
        target = max(0, int(stock))
        self._mutation(
            self._STOCK_MUTATION,
            {
                "input": {
                    "name": "available",
                    "reason": "correction",
                    "quantities": [{
                        "inventoryItemId": item_gid,
                        "locationId": location_gid,
                        "quantity": target,
                        "changeFromQuantity": current,
                    }],
                },
                "key": f"stock:{numeric_id(item_gid)}:{target}:{current}",
            },
        )
        return {"ok": True, "available": target, "previous": current}

    _INVENTORY_ITEM_QUERY = """
    query VariantItem($id: ID!) {
      productVariant(id: $id) { inventoryItem { id } }
    }
    """

    def inventory_item_id(self, external_variant_id: str) -> str:
        data = self._graphql(
            self._INVENTORY_ITEM_QUERY,
            {"id": gid("ProductVariant", external_variant_id)},
        )
        item = ((data.get("productVariant") or {}).get("inventoryItem") or {}).get("id")
        if not item:
            raise ConnectorError("inventory_item_id introuvable pour cette variante")
        return numeric_id(item)

    # --- commandes ------------------------------------------------------
    _ORDER_FIELDS = """
      id
      name
      email
      createdAt
      currencyCode
      totalPriceSet { shopMoney { amount } }
      subtotalPriceSet { shopMoney { amount } }
      totalTaxSet { shopMoney { amount } }
      totalDiscountsSet { shopMoney { amount } }
      displayFinancialStatus
      displayFulfillmentStatus
      cancelledAt
      cancelReason
      note
      tags
      customer { firstName lastName email phone }
      shippingAddress {
        name firstName lastName company address1 address2
        city zip province country countryCodeV2 phone
      }
      lineItems(first: 250) {
        nodes {
          id
          title
          variantTitle
          sku
          quantity
          variant { id product { id } }
          originalUnitPriceSet { shopMoney { amount } }
          discountedTotalSet { shopMoney { amount } }
          taxLines { priceSet { shopMoney { amount } } }
        }
      }
    """

    _ORDERS_QUERY = """
    query Orders($first: Int!, $after: String, $query: String) {
      orders(first: $first, after: $after, query: $query,
             sortKey: ID, reverse: false) {
        pageInfo { hasNextPage endCursor }
        nodes { %s }
      }
    }
    """ % _ORDER_FIELDS

    _ORDER_QUERY = """
    query Order($id: ID!) {
      order(id: $id) { %s }
    }
    """ % _ORDER_FIELDS

    def fetch_orders(self, limit: int = 250, since_id: str | None = None,
                     created_at_min: str | None = None,
                     status: str = "any",
                     full_history: bool = False) -> list[dict]:
        """Commandes GraphQL normalisées.

        ``full_history`` ne contourne aucune limite : sans ``read_all_orders``,
        Shopify ne renvoie de toute façon que la fenêtre autorisée. L'appelant
        doit utiliser ``history_access()`` pour qualifier l'import.
        """
        filters = []
        if since_id and str(since_id).isdigit():
            filters.append(f"id:>{int(since_id)}")
        if created_at_min:
            filters.append(f"created_at:>='{created_at_min}'")
        if status and status != "any":
            mapped = {"paid": "financial_status:paid"}.get(
                status, f"status:{status}")
            filters.append(mapped)
        search = " AND ".join(filters) or None

        wanted = max(1, int(limit))
        out: list[dict] = []
        after = None
        while len(out) < wanted:
            data = self._graphql(
                self._ORDERS_QUERY,
                {"first": min(250, wanted - len(out)), "after": after,
                 "query": search},
            )
            batch = data.get("orders") or {}
            out.extend(normalize_order(o) for o in batch.get("nodes") or [])
            page = batch.get("pageInfo") or {}
            if not page.get("hasNextPage") or not page.get("endCursor"):
                break
            after = page["endCursor"]
        return out[:wanted]

    def fetch_order(self, remote_order_id: str) -> dict:
        data = self._graphql(
            self._ORDER_QUERY, {"id": gid("Order", remote_order_id)})
        return normalize_order(data.get("order") or {})

    _FULFILLMENT_ORDERS_QUERY = """
    query FulfillmentOrders($id: ID!) {
      order(id: $id) {
        fulfillmentOrders(first: 20) {
          nodes {
            id
            status
            lineItems(first: 250) { nodes { id remainingQuantity } }
          }
        }
      }
    }
    """

    def fulfillment_orders(self, remote_order_id: str) -> list[dict]:
        data = self._graphql(
            self._FULFILLMENT_ORDERS_QUERY,
            {"id": gid("Order", remote_order_id)},
        )
        order = data.get("order") or {}
        return ((order.get("fulfillmentOrders") or {}).get("nodes")) or []

    _ORDER_FULFILLMENTS_QUERY = """
    query OrderFulfillments($id: ID!) {
      order(id: $id) {
        fulfillments(first: 10) {
          nodes { id status trackingInfo { number company } }
        }
      }
    }
    """

    def _existing_fulfillment(self, remote_order_id: str,
                              tracking_no: str) -> dict | None:
        data = self._graphql(
            self._ORDER_FULFILLMENTS_QUERY,
            {"id": gid("Order", remote_order_id)},
        )
        nodes = (((data.get("order") or {}).get("fulfillments") or {})
                 .get("nodes")) or []
        for node in nodes:
            info = node.get("trackingInfo") or {}
            if str(info.get("number") or "").strip() == tracking_no.strip():
                return node
        return None

    # Pas de directive @idempotent : non documentée pour fulfillmentCreate.
    # Verrou local (bail) + relecture distante avant tout nouvel envoi.
    _FULFILLMENT_CREATE = """
    mutation CreateFulfillment($fulfillment: FulfillmentInput!) {
      fulfillmentCreate(fulfillment: $fulfillment) {
        fulfillment { id status trackingInfo { number company } }
        userErrors { field code message }
      }
    }
    """

    def create_fulfillment(self, remote_order_id: str, tracking_no: str,
                           carrier: str = "", notify_customer: bool = True) -> dict:
        tracking_no = (tracking_no or "").strip()
        if not tracking_no:
            raise ConnectorError("numéro de suivi manquant")
        key = (f"fulfillment:{self.store_ref}:{remote_order_id}:"
               f"{tracking_no}:{(carrier or '').strip()}")
        op = self._begin_operation(
            key, "create_fulfillment",
            {"order": str(remote_order_id), "tracking": tracking_no,
             "carrier": (carrier or "").strip()})

        if op["state"] == "confirmed":
            return idempotency.cached_response(op) or {"id": op.get("external_id")}
        if op["state"] == "failed":
            raise ConnectorError(idempotency.last_error(op))

        existing = self._existing_fulfillment(remote_order_id, tracking_no)
        if existing:
            idempotency.confirm(key, external_id=existing.get("id"),
                                response=existing)
            return existing
        if op["state"] in ("sent", "uncertain"):
            message = ("expédition Shopify au résultat incertain : "
                       "vérification manuelle requise avant nouvel envoi")
            idempotency.uncertain(key, message)
            raise ConnectorUncertain(message)

        orders = self.fulfillment_orders(remote_order_id)
        open_orders = [
            fo for fo in orders
            if fo.get("status") in ("OPEN", "IN_PROGRESS", "SCHEDULED")
            or fo.get("status") in ("open", "in_progress", "scheduled")
        ]
        if not open_orders:
            raise ConnectorError("aucun fulfillment order ouvert pour cette commande")
        groups = []
        for fo in open_orders:
            items = [
                {"id": li.get("id"),
                 "quantity": int(li.get("remainingQuantity") or 1)}
                for li in ((fo.get("lineItems") or {}).get("nodes") or [])
            ]
            entry: dict[str, Any] = {"fulfillmentOrderId": fo.get("id")}
            if items:
                entry["fulfillmentOrderLineItems"] = items
            groups.append(entry)

        idempotency.mark_sent(key)
        try:
            data = self._mutation(
                self._FULFILLMENT_CREATE,
                {"fulfillment": {
                    "lineItemsByFulfillmentOrder": groups,
                    "trackingInfo": {"number": tracking_no,
                                     "company": (carrier or "").strip()},
                    "notifyCustomer": bool(notify_customer),
                }},
            )
        except ConnectorUncertain as exc:
            idempotency.uncertain(key, str(exc))
            raise
        except ConnectorError as exc:
            idempotency.fail(key, str(exc))
            raise

        fulfillment = (data.get("fulfillmentCreate") or {}).get("fulfillment") or {}
        idempotency.confirm(key, external_id=fulfillment.get("id"),
                            response=fulfillment)
        return fulfillment

    _TRACKING_MUTATION = """
    mutation UpdateTracking($fulfillmentId: ID!, $trackingInfoInput: FulfillmentTrackingInput!,
                            $notifyCustomer: Boolean) {
      fulfillmentTrackingInfoUpdate(
        fulfillmentId: $fulfillmentId,
        trackingInfoInput: $trackingInfoInput,
        notifyCustomer: $notifyCustomer
      ) {
        fulfillment { id status }
        userErrors { field code message }
      }
    }
    """

    def update_tracking(self, remote_order_id: str, tracking_no: str,
                        carrier: str = "", notify_customer: bool = True) -> dict:
        if not (tracking_no or "").strip():
            raise ConnectorError("numéro de suivi manquant")
        data = self._graphql(
            self._ORDER_FULFILLMENTS_QUERY,
            {"id": gid("Order", remote_order_id)},
        )
        nodes = (((data.get("order") or {}).get("fulfillments") or {})
                 .get("nodes")) or []
        fulfillment_id = None
        for node in nodes:
            info = node.get("trackingInfo") or {}
            if str(info.get("number") or "") == tracking_no.strip():
                fulfillment_id = node.get("id")
                break
        if not fulfillment_id and nodes:
            fulfillment_id = nodes[0].get("id")
        if not fulfillment_id:
            raise ConnectorError("aucune expédition Shopify à mettre à jour")

        result = self._mutation(
            self._TRACKING_MUTATION,
            {
                "fulfillmentId": fulfillment_id,
                "trackingInfoInput": {
                    "number": tracking_no.strip(),
                    "company": (carrier or "").strip(),
                },
                "notifyCustomer": bool(notify_customer),
            },
        )
        return (result.get("fulfillmentTrackingInfoUpdate") or {}).get(
            "fulfillment") or {}


STATUS_FINANCIAL = {
    "PAID": "paid",
    "PENDING": "pending",
    "AUTHORIZED": "authorized",
    "PARTIALLY_PAID": "partially_paid",
    "REFUNDED": "refunded",
    "VOIDED": "voided",
    "PARTIALLY_REFUNDED": "partially_refunded",
}

STATUS_FULFILLMENT = {
    "FULFILLED": "fulfilled",
    "PARTIALLY_FULFILLED": "partial",
    "UNFULFILLED": "",
    "RESTOCKED": "restocked",
}


def normalize_order(order: dict) -> dict:
    """Commande GraphQL -> structure locale stable.

    Les montants sont calculés en ``Decimal`` ; les coordonnées restent dans
    ``shipping_address``, que l'import chiffre avant stockage.
    """
    customer = order.get("customer") or {}
    address = order.get("shippingAddress") or {}
    items = []
    for line in ((order.get("lineItems") or {}).get("nodes")) or []:
        quantity = int(line.get("quantity") or 1)
        unit = money(line.get("originalUnitPriceSet"))
        original_total = unit * quantity
        discounted = money(line.get("discountedTotalSet"))
        discount = original_total - discounted
        tax = sum(
            (money(tl.get("priceSet")) for tl in (line.get("taxLines") or [])),
            Decimal("0"),
        )
        items.append({
            "external_item_id": numeric_id(line.get("id")),
            "external_variant_id": numeric_id((line.get("variant") or {}).get("id")),
            "external_product_id": numeric_id(
                ((line.get("variant") or {}).get("product") or {}).get("id")),
            "title": line.get("title") or "Article",
            "variant_title": line.get("variantTitle") or "",
            "sku": line.get("sku") or "",
            "quantity": quantity,
            "unit_price": float(unit),
            "sale_price": float(discounted if discounted else original_total),
            "discount_amount": float(max(Decimal("0"), discount)),
            "tax_amount": float(tax),
        })

    shipping = {
        "name": address.get("name") or " ".join(
            filter(None, [customer.get("firstName"), customer.get("lastName")])
        ),
        "first_name": customer.get("firstName") or address.get("firstName") or "",
        "last_name": customer.get("lastName") or address.get("lastName") or "",
        "company": address.get("company") or "",
        "address1": address.get("address1") or "",
        "address2": address.get("address2") or "",
        "city": address.get("city") or "",
        "zip": address.get("zip") or "",
        "province": address.get("province") or "",
        "country": address.get("country") or "",
        "country_code": address.get("countryCodeV2") or "",
        "phone": address.get("phone") or customer.get("phone") or "",
        "email": order.get("email") or customer.get("email") or "",
    }

    return {
        "external_order_id": numeric_id(order.get("id")),
        "order_number": str(order.get("name") or ""),
        "currency": order.get("currencyCode") or "EUR",
        "total_sale": float(money(order.get("totalPriceSet"))),
        "total_tax": float(money(order.get("totalTaxSet"))),
        "total_discounts": float(money(order.get("totalDiscountsSet"))),
        "financial_status": STATUS_FINANCIAL.get(
            order.get("displayFinancialStatus") or "", ""),
        "fulfillment_status": STATUS_FULFILLMENT.get(
            order.get("displayFulfillmentStatus") or "", ""),
        "cancelled_at": order.get("cancelledAt"),
        "cancel_reason": order.get("cancelReason") or "",
        "placed_at": order.get("createdAt"),
        "note": order.get("note") or "",
        "tags": order.get("tags") or "",
        "shipping_address": shipping,
        "items": items,
        "raw": {"id": order.get("id"), "name": order.get("name")},
    }
