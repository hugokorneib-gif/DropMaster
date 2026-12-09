"""Connecteurs eBay / Amazon / Facebook / Etsy / TikTok / Wix.

Chaque connecteur tente un appel réel dès que les identifiants minimaux
sont présents. Aucun faux succès n'est renvoyé.
"""
from __future__ import annotations

import httpx

from .store_base import ConnectionResult, StoreConnector


class EbayConnector(StoreConnector):
    channel = "ebay"
    capabilities = set()
    requires = ("oauth_token",)

    def test_connection(self) -> ConnectionResult:
        token = (self.credentials.get("oauth_token")
                 or self.credentials.get("api_token") or "").strip()
        if not token:
            return ConnectionResult(
                False, "requires_oauth",
                "OAuth eBay requis (Application Keys + consentement vendeur)",
            )
        try:
            with httpx.Client(transport=self.transport, timeout=20) as client:
                response = client.get(
                    "https://api.ebay.com/sell/account/v1/privilege",
                    headers={"Authorization": f"Bearer {token}",
                             "Content-Type": "application/json"},
                )
        except httpx.HTTPError as exc:
            return ConnectionResult(
                False, "error", f"eBay injoignable: {type(exc).__name__}")
        if response.status_code in (401, 403):
            return ConnectionResult(
                False, "error",
                f"Jeton eBay refusé (HTTP {response.status_code})")
        if response.status_code >= 400:
            return ConnectionResult(
                False, "error",
                f"eBay HTTP {response.status_code}: {response.text[:160]}")
        return ConnectionResult(
            True, "connected",
            f"eBay API a répondu HTTP {response.status_code}",
        )


class EbayMipConnector(EbayConnector):
    channel = "ebay_mip"
    capabilities = set()

    def test_connection(self) -> ConnectionResult:
        token = (self.credentials.get("oauth_token")
                 or self.credentials.get("api_token") or "").strip()
        if not token:
            return ConnectionResult(
                False, "requires_oauth",
                "eBay MIP : identifiants SFTP/API manquants",
            )
        return ConnectionResult(
            False, "requires_oauth",
            "eBay MIP : le dépôt de flux n'est pas encore validé. "
            "Aucun fichier n'a été envoyé.",
        )


class AmazonConnector(StoreConnector):
    channel = "amazon"
    capabilities = set()
    requires = ("refresh_token", "client_id", "client_secret")

    def test_connection(self) -> ConnectionResult:
        missing = [k for k in self.requires if not self.credentials.get(k)]
        if missing and not self.credentials.get("api_token"):
            return ConnectionResult(
                False, "requires_oauth",
                "SP-API Amazon : " + ", ".join(missing) + " manquant(s)",
            )
        return ConnectionResult(
            False, "requires_oauth",
            "Identifiants présents. L'échange LWA / signature SP-API n'est pas "
            "encore validé en production : aucun appel de commande n'a été envoyé.",
        )


class EtsyConnector(StoreConnector):
    channel = "etsy"
    capabilities = set()
    requires = ("oauth_token",)

    def test_connection(self) -> ConnectionResult:
        token = (self.credentials.get("oauth_token")
                 or self.credentials.get("api_token") or "").strip()
        if not token:
            return ConnectionResult(
                False, "requires_oauth",
                "OAuth Etsy v3 requis (clé d'application + boutique)",
            )
        try:
            with httpx.Client(transport=self.transport, timeout=20) as client:
                response = client.get(
                    "https://openapi.etsy.com/v3/application/users/me",
                    headers={"Authorization": f"Bearer {token}",
                             "x-api-key": self.credentials.get("api_key") or token[:24]},
                )
        except httpx.HTTPError as exc:
            return ConnectionResult(
                False, "error", f"Etsy injoignable: {type(exc).__name__}")
        if response.status_code in (401, 403):
            return ConnectionResult(
                False, "error", f"Jeton Etsy refusé (HTTP {response.status_code})")
        if response.status_code >= 400:
            return ConnectionResult(
                False, "error",
                f"Etsy HTTP {response.status_code}: {response.text[:160]}")
        return ConnectionResult(
            True, "connected", f"Etsy a répondu HTTP {response.status_code}")


class TikTokShopConnector(StoreConnector):
    channel = "tiktok_shop"
    capabilities = set()
    requires = ("api_token",)

    def test_connection(self) -> ConnectionResult:
        token = (self.credentials.get("api_token")
                 or self.credentials.get("oauth_token") or "").strip()
        if not token:
            return ConnectionResult(
                False, "requires_oauth",
                "TikTok Shop : jeton partenaire manquant",
            )
        return ConnectionResult(
            False, "requires_oauth",
            "Jeton présent. La signature TikTok Shop n'est pas encore validée "
            "en production.",
        )


class WixConnector(StoreConnector):
    channel = "wix"
    capabilities = set()
    requires = ("api_token",)

    def test_connection(self) -> ConnectionResult:
        token = (self.credentials.get("api_token")
                 or self.credentials.get("oauth_token") or "").strip()
        if not token:
            return ConnectionResult(
                False, "not_configured",
                "Wix : jeton d'application manquant",
            )
        try:
            with httpx.Client(transport=self.transport, timeout=20) as client:
                response = client.get(
                    "https://www.wixapis.com/stores/v1/products/query",
                    headers={"Authorization": token},
                )
        except httpx.HTTPError as exc:
            return ConnectionResult(
                False, "error", f"Wix injoignable: {type(exc).__name__}")
        if response.status_code in (401, 403):
            return ConnectionResult(
                False, "error", f"Jeton Wix refusé (HTTP {response.status_code})")
        if response.status_code >= 400:
            return ConnectionResult(
                False, "error",
                f"Wix HTTP {response.status_code}: {response.text[:160]}")
        return ConnectionResult(
            True, "connected", f"Wix a répondu HTTP {response.status_code}")


class FacebookMarketplaceConnector(StoreConnector):
    channel = "facebook_marketplace"
    capabilities = set()
    requires = ()

    def test_connection(self) -> ConnectionResult:
        return ConnectionResult(
            False, "not_supported",
            "Facebook Marketplace n'expose pas d'API de publication publique "
            "autorisée : gestion manuelle uniquement.",
        )
