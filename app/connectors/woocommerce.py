"""Connecteur WooCommerce — REST API v3.

Les appels partent réellement vers le domaine de la boutique lorsque des
identifiants sont présents. Aucun succès n'est simulé.
"""
from __future__ import annotations

import re
from typing import Any

import httpx

from .store_base import (
    ConnectionResult, ConnectorAuthError, ConnectorError, StoreConnector,
)


def normalize_domain(raw: str) -> str:
    d = (raw or "").strip().lower()
    d = re.sub(r"^https?://", "", d)
    return d.split("/")[0]


class WooCommerceConnector(StoreConnector):
    channel = "woocommerce"
    capabilities = {"products", "prices", "stock", "orders"}
    requires = ("consumer_key", "consumer_secret")

    @property
    def domain(self) -> str:
        return normalize_domain(self.store.get("domain") or "")

    def _auth(self) -> tuple[str, str]:
        key = (self.credentials.get("consumer_key")
               or self.credentials.get("api_token") or "").strip()
        secret = (self.credentials.get("consumer_secret")
                  or self.credentials.get("api_secret") or "").strip()
        if ":" in key and not secret:
            key, secret = key.split(":", 1)
        return key, secret

    def _client(self) -> httpx.Client:
        key, secret = self._auth()
        return httpx.Client(
            timeout=30,
            auth=(key, secret),
            transport=self.transport,
        )

    def _url(self, path: str) -> str:
        return f"https://{self.domain}/wp-json/wc/v3/{path.lstrip('/')}"

    def _get(self, path: str, params: dict | None = None) -> Any:
        key, secret = self._auth()
        if not key or not secret:
            raise ConnectorAuthError("clé et secret WooCommerce requis")
        try:
            with self._client() as client:
                response = client.get(self._url(path), params=params or {})
        except httpx.HTTPError as exc:
            raise ConnectorError(f"WooCommerce injoignable: {type(exc).__name__}") from exc
        if response.status_code in (401, 403):
            raise ConnectorAuthError(f"WooCommerce a refusé le jeton (HTTP {response.status_code})")
        if response.status_code >= 400:
            raise ConnectorError(f"WooCommerce HTTP {response.status_code}: {response.text[:180]}")
        return response.json()

    def _put(self, path: str, payload: dict) -> Any:
        key, secret = self._auth()
        if not key or not secret:
            raise ConnectorAuthError("clé et secret WooCommerce requis")
        try:
            with self._client() as client:
                response = client.put(self._url(path), json=payload)
        except httpx.HTTPError as exc:
            raise ConnectorError(
                f"WooCommerce injoignable: {type(exc).__name__}"
            ) from exc
        if response.status_code in (401, 403):
            raise ConnectorAuthError(
                f"WooCommerce a refusé le jeton (HTTP {response.status_code})"
            )
        if response.status_code >= 400:
            raise ConnectorError(
                f"WooCommerce HTTP {response.status_code}: {response.text[:180]}"
            )
        return response.json()

    def test_connection(self) -> ConnectionResult:
        key, secret = self._auth()
        if not key or not secret:
            return ConnectionResult(
                False, "not_configured",
                "WooCommerce : consumer_key et consumer_secret requis "
                "(secret dans le jeton sous la forme clé:secret)",
            )
        try:
            data = self._get("system_status")
        except ConnectorAuthError as exc:
            return ConnectionResult(False, "error", str(exc))
        except ConnectorError as exc:
            return ConnectionResult(False, "error", str(exc))
        env = (data or {}).get("environment") or {}
        version = env.get("version") or "inconnue"
        return ConnectionResult(
            True, "connected",
            f"WooCommerce {version} joignable sur {self.domain}",
            {"version": version},
        )

    def fetch_listings(self, limit: int = 250) -> list[dict]:
        products = self._get("products", {"per_page": min(int(limit), 100)})
        listings = []
        for product in products or []:
            variants = []
            for variation in product.get("variations") or []:
                if isinstance(variation, dict):
                    variants.append({
                        "id": str(variation.get("id")),
                        "price": variation.get("price"),
                        "stock": variation.get("stock_quantity"),
                    })
            if not variants:
                variants = [{
                    "id": str(product.get("id")),
                    "price": product.get("price"),
                    "stock": product.get("stock_quantity"),
                }]
            listings.append({
                "id": str(product.get("id")),
                "title": product.get("name"),
                "variants": variants,
            })
        return listings

    def list_products(self, limit: int = 50) -> list[dict]:
        products = self._get("products", {"per_page": min(int(limit), 100)})
        return [
            {
                "id": str(product.get("id")),
                "title": product.get("name"),
                "variants": [
                    {
                        "id": str(product.get("id")),
                        "price": product.get("price"),
                        "stock": product.get("stock_quantity"),
                    }
                ],
            }
            for product in (products or [])
        ]

    def update_price(self, external_variant_id: str, price: float) -> dict:
        data = self._put(
            f"products/{external_variant_id}",
            {"regular_price": f"{float(price):.2f}"},
        )
        return {
            "id": str(data.get("id")),
            "price": data.get("regular_price"),
            "verified": True,
        }

    def update_stock(self, external_variant_id: str, stock: int,
                     inventory_item_id: str | None = None) -> dict:
        data = self._put(
            f"products/{external_variant_id}",
            {"stock_quantity": int(stock), "manage_stock": True},
        )
        return {
            "id": str(data.get("id")),
            "stock": data.get("stock_quantity"),
            "verified": True,
        }

    def pull_orders(self, since: str | None = None) -> list[dict]:
        params: dict[str, Any] = {"per_page": 100, "orderby": "date", "order": "desc"}
        if since:
            params["after"] = since
        orders = self._get("orders", params)
        return [
            {
                "id": str(order.get("id")),
                "number": str(order.get("number") or order.get("id")),
                "status": order.get("status"),
                "currency": order.get("currency"),
                "total": order.get("total"),
                "created_at": order.get("date_created"),
            }
            for order in (orders or [])
        ]
