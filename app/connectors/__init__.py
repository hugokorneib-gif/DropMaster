"""Registre des connecteurs — point d'extension unique.

Ajouter un canal = ajouter une classe + une ligne ici. Aucun autre fichier
du moteur ne doit connaître les canaux par leur nom.
"""
from __future__ import annotations

from .others import (
    AmazonConnector, EbayConnector, EbayMipConnector, EtsyConnector,
    FacebookMarketplaceConnector, TikTokShopConnector, WixConnector,
)
from .shopify import ShopifyConnector
from .store_base import NotSupported, StoreConnector
from .supplier_base import (
    AliExpressConnector, CjConnector, CsvSupplierConnector, GenericApiConnector,
    SupplierConnector,
)
from .woocommerce import WooCommerceConnector

STORE_CONNECTORS: dict[str, type[StoreConnector]] = {
    "shopify": ShopifyConnector,
    "ebay_api": EbayConnector,
    "ebay_mip": EbayMipConnector,
    "amazon": AmazonConnector,
    "etsy": EtsyConnector,
    "tiktok_shop": TikTokShopConnector,
    "woocommerce": WooCommerceConnector,
    "wix": WixConnector,
    "facebook_marketplace": FacebookMarketplaceConnector,
}

SUPPLIER_CONNECTORS: dict[str, type[SupplierConnector]] = {
    "csv": CsvSupplierConnector,
    "aliexpress": AliExpressConnector,
    "cj": CjConnector,
    "api": GenericApiConnector,
}


def get_store_connector(store: dict, credentials: dict) -> StoreConnector:
    channel = store.get("channel", "")
    cls = STORE_CONNECTORS.get(channel)
    if cls is None:
        raise NotSupported(f"canal non pris en charge: {channel}")
    return cls(store=store, credentials=credentials)


def get_supplier_connector(supplier: dict, credentials: dict | None = None) -> SupplierConnector:
    key = supplier.get("connector_type", "")
    cls = SUPPLIER_CONNECTORS.get(key)
    if cls is None:
        raise NotSupported(f"connecteur fournisseur non pris en charge: {key}")
    return cls(supplier=supplier, credentials=credentials)


def store_capabilities(channel: str) -> set[str]:
    cls = STORE_CONNECTORS.get(channel)
    return cls.capabilities if cls else set()


def channel_label(channel: str) -> str:
    return {
        "shopify": "Shopify",
        "ebay_api": "eBay (API)",
        "ebay_mip": "eBay (MIP)",
        "amazon": "Amazon",
        "etsy": "Etsy",
        "tiktok_shop": "TikTok Shop",
        "woocommerce": "WooCommerce",
        "wix": "Wix",
        "facebook_marketplace": "Facebook Marketplace",
    }.get(channel, channel)
