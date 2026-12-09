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

        path = DATA_DIR / "supplier_snapshots"
        path.mkdir(parents=True, exist_ok=True)
        return path / f"{self.supplier['id']}.csv"

    def check_price_stock(self, external_ids: list[str]) -> list[dict]:
        import csv

        path = self.snapshot_path()
        if not path.exists():
            raise SupplierNotSupported(
                f"aucun instantané de contrôle pour ce fournisseur ({path.name}). "
                "Dépose un CSV external_id;cost;shipping;stock "
                "dans data/supplier_snapshots/."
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
                "source": "csv_snapshot",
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
    capabilities = {"import_url_assisted", "price", "stock"}

    ITEM_RE = re.compile(r"/item/(\d+)")

    def extract_item_id(self, url: str) -> str | None:
        m = self.ITEM_RE.search(url or "")
        return m.group(1) if m else None

    def test_connection(self) -> tuple[bool, str]:
        app_key = self.credentials.get("app_key") or self.credentials.get("api_key")
        app_secret = self.credentials.get("app_secret") or self.credentials.get("api_secret")
        if not app_key:
            return False, "Clé Open Platform AliExpress manquante"
        if not app_secret:
            return False, "Secret Open Platform AliExpress manquant"
        import hashlib
        import httpx
        import time
        params = {
            "method": "aliexpress.affiliate.category.get",
            "app_key": str(app_key),
            "timestamp": str(int(time.time() * 1000)),
            "sign_method": "md5",
            "format": "json",
            "v": "2",
        }
        sign_source = "".join(
            f"{key}{params[key]}" for key in sorted(params)
        )
        params["sign"] = hashlib.md5(
            (str(app_secret) + sign_source + str(app_secret)).encode("utf-8")
        ).hexdigest().upper()
        try:
            with httpx.Client(timeout=20) as client:
                response = client.get(
                    "https://api-sg.aliexpress.com/sync",
                    params=params,
                )
        except httpx.HTTPError as exc:
            return False, f"AliExpress injoignable: {type(exc).__name__}"
        if response.status_code in (401, 403):
            return False, f"AliExpress a refusé les identifiants (HTTP {response.status_code})"
        if response.status_code >= 400:
            return False, f"AliExpress HTTP {response.status_code}: {response.text[:160]}"
        try:
            payload = response.json()
        except ValueError:
            return False, "AliExpress a renvoyé une réponse non JSON"
        if payload.get("error_response"):
            error = payload["error_response"]
            return False, f"AliExpress API: {error.get('msg') or error.get('code')}"
        return True, "AliExpress Open Platform a répondu avec une réponse API valide"

    def import_url(self, url: str) -> SupplierProduct:
        item_id = self.extract_item_id(url)
        if not item_id:
            raise SupplierError("URL AliExpress invalide (identifiant introuvable)")
        raise SupplierNotSupported(
            "AliExpress: l'import par URL nécessite une API partenaire autorisée "
            f"ou l'extension navigateur. Identifiant détecté: {item_id}"
        )

    def check_price_stock(self, external_ids: list[str]) -> list[dict]:
        raise SupplierNotSupported(
            "AliExpress: contrôle prix/stock distant non connecté "
            "(aucune clé Open Platform validée)."
        )


class CjConnector(SupplierConnector):
    slug = "cj"
    capabilities = {"import_api", "price", "stock", "order"}

    def test_connection(self) -> tuple[bool, str]:
        token = self.credentials.get("api_key")
        if not token:
            return False, "Clé API CJ manquante"
        import httpx

        try:
            response = httpx.get(
                "https://developers.cjdropshipping.com/api2.0/v1/product/list",
                headers={"CJ-Access-Token": token},
                params={"pageNum": 1, "pageSize": 1},
                timeout=20,
            )
        except httpx.HTTPError as exc:
            return False, f"CJ injoignable: {type(exc).__name__}"
        if response.status_code in (401, 403):
            return False, f"Jeton CJ refusé (HTTP {response.status_code})"
        if response.status_code >= 400:
            return False, f"CJ HTTP {response.status_code}: {response.text[:160]}"
        return True, f"CJ a répondu HTTP {response.status_code}"

    def check_price_stock(self, external_ids: list[str]) -> list[dict]:
        ok, message = self.test_connection()
        if not ok:
            raise SupplierNotSupported(message)
        raise SupplierNotSupported(
            "CJ: connexion testée mais la lecture catalogue n'est pas encore "
            "validée en production."
        )


class GenericApiConnector(SupplierConnector):
    slug = "api"
    capabilities = {"import_api", "price", "stock"}

    def test_connection(self) -> tuple[bool, str]:
        base = (self.credentials.get("base_url")
                or self.supplier.get("notes") or "").strip()
        token = self.credentials.get("api_key")
        if not token:
            return False, "Clé API manquante"
        if not base:
            return False, "URL de l'API fournisseur manquante"
        import httpx

        try:
            response = httpx.get(
                base, headers={"Authorization": f"Bearer {token}"}, timeout=20)
        except httpx.HTTPError as exc:
            return False, f"API injoignable: {type(exc).__name__}"
        if response.status_code >= 400:
            return False, f"API HTTP {response.status_code}"
        return True, f"API a répondu HTTP {response.status_code}"
