"""Contrat commun des connecteurs de boutiques.

Chaque canal (Shopify, eBay, Amazon, ...) implémente cette interface.
Les capacités déclarées sont affichées telles quelles dans l'interface :
aucun bouton ne doit promettre mieux que ce que le connecteur sait faire.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class NotSupported(Exception):
    """Le canal ne permet pas cette opération (API absente ou hors périmètre)."""


class ConnectorError(Exception):
    """Erreur d'appel distante (réseau, auth, quota)."""


class ConnectorAuthError(ConnectorError):
    """Jeton refusé ou expiré : déclenche la boucle de réparation de connexion."""


class ConnectorUncertain(ConnectorError):
    """Résultat ambigu (timeout après envoi) : vérification distante requise."""


class ConnectorConflict(ConnectorError):
    """Conflit de version distant (compare-and-swap, quantité obsolète)."""


@dataclass
class ConnectionResult:
    ok: bool
    status: str                      # 'connected' | 'error' | 'not_configured' | 'requires_oauth'
    message: str
    details: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "ok": self.ok,
            "status": self.status,
            "message": self.message,
            "details": self.details,
        }


@dataclass
class StoreConnector:
    store: dict
    credentials: dict = field(default_factory=dict)
    transport: Any = None               # httpx transport injectable (tests)

    channel: str = "generic"
    capabilities: set[str] = field(default_factory=set)
    requires: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        self.channel = type(self).channel
        self.capabilities = set(type(self).capabilities)
        self.requires = type(self).requires

    # --- capacité -------------------------------------------------------
    def supports(self, capability: str) -> bool:
        return capability in self.capabilities

    def require(self, capability: str) -> None:
        if not self.supports(capability):
            raise NotSupported(
                f"capacité '{capability}' non prise en charge par {self.channel}"
            )

    # --- opérations -----------------------------------------------------
    def test_connection(self) -> ConnectionResult:
        raise NotImplementedError

    def list_products(self, limit: int = 50) -> list[dict]:
        raise NotSupported(f"{self.channel}: list_products non implémenté")

    def fetch_listings(self, limit: int = 250) -> list[dict]:
        """Annonces publiées, normalisées : id, title, variants[].price/stock."""
        raise NotSupported(f"{self.channel}: fetch_listings non implémenté")

    def update_price(self, external_variant_id: str, price: float) -> dict:
        raise NotSupported(f"{self.channel}: update_price non implémenté")

    def update_stock(self, external_variant_id: str, stock: int,
                     inventory_item_id: str | None = None) -> dict:
        raise NotSupported(f"{self.channel}: update_stock non implémenté")

    def push_product(self, listing: dict) -> dict:
        raise NotSupported(f"{self.channel}: push_product non implémenté")

    def pull_orders(self, since: str | None = None) -> list[dict]:
        raise NotSupported(f"{self.channel}: pull_orders non implémenté")

    def push_tracking(self, order: dict) -> dict:
        raise NotSupported(f"{self.channel}: push_tracking non implémenté")
