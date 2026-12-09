"""Connecteurs eBay / Amazon / Facebook Marketplace — squelettes honnêtes.

Sprint 1 : ces canaux exposent leurs capacités et refusent proprement ce qu'ils
ne savent pas encore faire. Aucun faux succès.
"""
from __future__ import annotations

from .store_base import ConnectionResult, StoreConnector


class EbayConnector(StoreConnector):
    channel = "ebay"
    # eBay API officielle : produits, commandes, messages, retours
    capabilities = {"products", "orders", "messages", "returns"}
    requires = ("oauth_token",)

    def test_connection(self) -> ConnectionResult:
        token = self.credentials.get("oauth_token")
        if not token:
            return ConnectionResult(
                False, "requires_oauth",
                "OAuth eBay requis (Application Keys + consentement vendeur)",
            )
        return ConnectionResult(
            False, "requires_oauth",
            "Jeton présent mais échange OAuth non implémenté en Sprint 1",
        )


class EbayMipConnector(EbayConnector):
    channel = "ebay_mip"
    capabilities = {"products", "orders"}


class AmazonConnector(StoreConnector):
    channel = "amazon"
    # SP-API : nécessite un rôle IAM + approbation partenaire
    capabilities = {"products", "orders"}
    requires = ("refresh_token", "client_id", "client_secret")

    def test_connection(self) -> ConnectionResult:
        missing = [k for k in self.requires if not self.credentials.get(k)]
        if missing:
            return ConnectionResult(
                False, "requires_oauth",
                "SP-API Amazon : " + ", ".join(missing) + " manquant(s)",
            )
        return ConnectionResult(
            False, "requires_oauth",
            "Configuration complète mais signature LWA non implémentée en Sprint 1",
        )


class FacebookMarketplaceConnector(StoreConnector):
    channel = "facebook_marketplace"
    capabilities = set()  # pas d'API d'écriture publique
    requires = ()

    def test_connection(self) -> ConnectionResult:
        return ConnectionResult(
            False, "not_supported",
            "Facebook Marketplace n'expose pas d'API de publication : gestion manuelle",
        )
