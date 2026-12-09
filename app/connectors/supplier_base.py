"""Contrat commun des connecteurs fournisseurs + implémentations Sprint 1."""
from __future__ import annotations

import re
from dataclasses import dataclass, field, asdict
from typing import Any


class SupplierNotSupported(Exception):
    pass


class SupplierError(Exception):
    pass


@dataclass
class SupplierProduct:
    external_id: str
    title: str
    cost: float
    shipping_cost: float = 0.0
    currency: str = "EUR"
    url: str = ""
    rating: float | None = None
    reviews_count: int | None = None
    sold_count: int | None = None
    ship_from: str | None = None
    delivery_days_min: int | None = None
    delivery_days_max: int | None = None
    stock: int | None = None
    moq: int = 1
    image_url: str = ""
    raw: dict = field(default_factory=dict)

    @property
    def delivered_cost(self) -> float:
        return round(self.cost + self.shipping_cost, 2)

    def as_dict(self) -> dict:
        d = asdict(self)
        d["delivered_cost"] = self.delivered_cost
        return d


class SupplierConnector:
    slug = "generic"
    capabilities: set[str] = set()

    def __init__(self, supplier: dict, credentials: dict | None = None):
        self.supplier = supplier
        self.credentials = credentials or {}

    def supports(self, capability: str) -> bool:
        return capability in self.capabilities

    def test_connection(self) -> tuple[bool, str]:
        if not self.credentials:
            return False, "Aucun identifiant configuré"
        return True, "Identifiants présents"

    def parse_row(self, row: dict, mapping: dict) -> SupplierProduct:
        raise SupplierNotSupported(f"{self.slug}: parse_row non implémenté")

    def import_url(self, url: str) -> SupplierProduct:
        raise SupplierNotSupported(
            f"{self.slug}: import par URL non disponible en Sprint 1"
        )

    def check_price_stock(self, external_ids: list[str]) -> list[dict]:
        raise SupplierNotSupported(f"{self.slug}: contrôle prix/stock non implémenté")


# --------------------------------------------------------------------------
# CSV générique — pleinement fonctionnel
# --------------------------------------------------------------------------

def _num(value: Any, default: float | None = None) -> float | None:
    if value is None or str(value).strip() == "":
        return default
    txt = str(value).strip().replace("€", "").replace(" ", "").replace("\u202f", "")
    txt = txt.replace(",", ".")
    m = re.search(r"-?\d+(?:\.\d+)?", txt)
    return float(m.group(0)) if m else default


def _int(value: Any, default: int | None = None) -> int | None:
    n = _num(value)
    return int(n) if n is not None else default


class CsvSupplierConnector(SupplierConnector):
    slug = "csv"
    capabilities = {"import_csv", "price", "stock"}

    REQUIRED = ("external_id", "title", "cost")

    def snapshot_path(self):
        """Instantané de contrôle : data/supplier_snapshots/<id>.csv.

        Colonnes : external_id;cost;shipping;stock (les autres sont ignorées).
        C'est le moyen honnête de simuler une source distante sans scraping.
        """
        from ..db import DATA_DIR

        return DATA_DIR / "supplier_snapshots" / f"{self.supplier['id']}.csv"

    def check_price_stock(self, external_ids: list[str]) -> list[dict]:
        import csv

        path = self.snapshot_path()
        if not path.exists():
            raise SupplierNotSupported(
                f"aucun instantané de contrôle pour ce fournisseur ({path.name}). "
                "Dépose un CSV external_id;cost;shipping;stock dans data/supplier_snapshots/."
            )
        with open(path, encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh, delimiter=";")
            rows = list(reader)
        wanted = set(external_ids)
        observations = []
        for row in rows:
            external_id = (row.get("external_id") or "").strip()
            if not external_id or (wanted and external_id not in wanted):
                continue
            observations.append({
                "external_id": external_id,
                "cost": _num(row.get("cost")),
                "shipping": _num(row.get("shipping")),
                "stock": _int(row.get("stock")),
                "available": None if (row.get("stock") or "").strip() == ""
                else (_int(row.get("stock")) or 0) > 0,
            })
        return observations

    def parse_row(self, row: dict, mapping: dict) -> SupplierProduct:
        get = lambda key: (row.get(mapping.get(key, key)) or "").strip()

        missing = [k for k in self.REQUIRED if not get(k)]
        if missing:
            raise SupplierError("champs obligatoires manquants: " + ", ".join(missing))

        cost = _num(get("cost"))
        if cost is None:
            raise SupplierError(f"coût illisible: {get('cost')!r}")

        return SupplierProduct(
            external_id=get("external_id"),
            title=get("title")[:300],
            cost=cost,
            shipping_cost=_num(get("shipping"), 0.0) or 0.0,
            currency=get("currency") or "EUR",
            url=get("url"),
            rating=_num(get("rating")),
            reviews_count=_int(get("reviews")),
            sold_count=_int(get("sold")),
            ship_from=get("ship_from") or None,
            delivery_days_min=_int(get("delivery_min")),
            delivery_days_max=_int(get("delivery_max")),
            stock=_int(get("stock")),
            moq=_int(get("moq"), 1) or 1,
            image_url=get("image"),
            raw=dict(row),
        )


# --------------------------------------------------------------------------
# Fournisseurs réseau — capacités déclarées, accès non implémenté Sprint 1
# --------------------------------------------------------------------------

class AliExpressConnector(SupplierConnector):
    slug = "aliexpress"
    capabilities = {"import_url_assisted"}

    ITEM_RE = re.compile(r"/item/(\d+)")

    def extract_item_id(self, url: str) -> str | None:
        m = self.ITEM_RE.search(url or "")
        return m.group(1) if m else None

    def import_url(self, url: str) -> SupplierProduct:
        item_id = self.extract_item_id(url)
        if not item_id:
            raise SupplierError("URL AliExpress invalide (identifiant introuvable)")
        raise SupplierNotSupported(
            "AliExpress: l'import par URL nécessite l'extension navigateur (phase 7). "
            f"Identifiant détecté: {item_id}"
        )


class CjConnector(SupplierConnector):
    slug = "cj"
    capabilities = {"import_api", "price", "stock", "order"}

    def test_connection(self) -> tuple[bool, str]:
        if not self.credentials.get("api_key"):
            return False, "Clé API CJ manquante"
        return False, "Accès partenaire CJ non implémenté en Sprint 1"


class GenericApiConnector(SupplierConnector):
    slug = "api"
    capabilities = {"import_api", "price", "stock"}
