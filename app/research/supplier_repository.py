"""Accès base du Supplier Intelligence Engine (Sprint 4.3)."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime

from .. import db
from ..importer import auto_map, parse_csv
from . import supplier_rules as rules

OFFER_SYNONYMS: dict[str, list[str]] = {
    "external_id": ["external_id", "id", "product_id", "item_id", "ref", "reference"],
    "title": ["title", "name", "nom", "produit", "product", "libelle"],
    "cost": ["cost", "price", "prix", "prix_achat", "purchase_price",
             "cout", "coût", "supplier_price"],
    "shipping": ["shipping", "shipping_cost", "port", "frais_port",
                 "livraison", "ship"],
    "mandatory_fees": ["mandatory_fees", "frais_obligatoires", "fees",
                       "taxes_fixes"],
    "currency": ["currency", "devise"],
    "url": ["url", "link", "lien", "product_url"],
    "sku": ["sku", "vendor_sku", "reference_sku"],
    "gtin": ["gtin", "ean", "upc", "barcode", "code_barre"],
    "brand": ["brand", "marque", "manufacturer"],
    "category": ["category", "categorie", "catégorie", "type"],
    "image_url": ["image", "image_url", "img", "photo", "picture"],
    "dimensions": ["dimensions", "size", "taille", "mesures"],
    "features": ["features", "caracteristiques", "caractéristiques",
                 "attributes", "specs"],
    "variants": ["variants", "variantes", "colors", "couleurs"],
    "rating": ["rating", "note", "stars", "avis_note"],
    "reviews": ["reviews", "reviews_count", "nb_avis", "avis"],
    "sold": ["sold", "sales", "ventes", "sold_count"],
    "stock": ["stock", "qty", "quantite", "quantité", "inventory"],
    "ship_from": ["ship_from", "origine", "country", "pays"],
    "delivery_min": ["delivery_min", "delai_min", "délai_min"],
    "delivery_max": ["delivery_max", "delai_max", "délai_max"],
    "moq": ["moq", "min_order", "minimum"],
}
REQUIRED = ("external_id", "title", "cost")
NUMERIC = {"cost", "shipping", "mandatory_fees", "rating", "reviews", "sold",
           "stock", "delivery_min", "delivery_max", "moq"}


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _json(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _load(value, default):
    if not value:
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _num(value):
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(" ", "").replace("\u202f", "")
    text = text.replace(",", ".")
    try:
        return float(text)
    except ValueError:
        return None


def _int(value):
    number = _num(value)
    return int(number) if number is not None else None


def _norm_header(value: str) -> str:
    return (value or "").strip().lower().replace("-", "_").replace(" ", "_")


def auto_map_offers(headers: list[str]) -> dict[str, str]:
    normed = {_norm_header(h): h for h in headers}
    mapping: dict[str, str] = {}
    for logical, aliases in OFFER_SYNONYMS.items():
        for alias in aliases:
            if alias in normed:
                mapping[logical] = normed[alias]
                break
    return mapping


def supplier(supplier_id: int) -> dict | None:
    row = db.one("SELECT * FROM suppliers WHERE id = ?", (supplier_id,))
    return dict(row) if row else None


def suppliers() -> list[dict]:
    return [dict(r) for r in db.query("SELECT * FROM suppliers ORDER BY name")]


def offer(offer_id: int) -> dict | None:
    row = db.one(
        """SELECT sp.*, s.name AS supplier_name, s.slug AS supplier_slug,
                  s.country AS supplier_country, s.status AS supplier_status,
                  s.last_checked_at AS supplier_checked_at,
                  s.connector_type AS supplier_connector_type
           FROM supplier_products sp
           JOIN suppliers s ON s.id = sp.supplier_id
           WHERE sp.id = ?""",
        (offer_id,))
    return dict(row) if row else None


def offer_for_supplier_external(supplier_id: int, external_id: str) -> dict | None:
    row = db.one(
        "SELECT * FROM supplier_products WHERE supplier_id = ? AND external_id = ?",
        (supplier_id, str(external_id)))
    return dict(row) if row else None


def list_offers(*, q: str = "", url: str = "", external_id: str = "",
                sku: str = "", gtin: str = "", category: str = "",
                brand: str = "", features: str = "", supplier_id: int | None = None,
                limit: int = 300) -> list[dict]:
    clauses: list[str] = []
    params: list = []
    text = (q or "").strip()
    if text:
        like = f"%{text}%"
        clauses.append("(sp.title LIKE ? OR sp.brand LIKE ? OR sp.category LIKE ?"
                       " OR sp.features LIKE ? OR sp.sku LIKE ? OR sp.external_id LIKE ?)")
        params.extend([like] * 6)
    for column, value in (("sp.url", url), ("sp.external_id", external_id),
                          ("sp.sku", sku), ("sp.gtin", gtin),
                          ("sp.category", category), ("sp.brand", brand)):
        value = (value or "").strip()
        if value:
            clauses.append(f"{column} LIKE ?")
            params.append(f"%{value}%")
    if features and features.strip():
        clauses.append("sp.features LIKE ?")
        params.append(f"%{features.strip()}%")
    if supplier_id:
        clauses.append("sp.supplier_id = ?")
        params.append(int(supplier_id))
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = db.query(
        f"""SELECT sp.*, s.name AS supplier_name, s.slug AS supplier_slug,
                   s.country AS supplier_country, s.status AS supplier_status,
                   s.last_checked_at AS supplier_checked_at
            FROM supplier_products sp
            JOIN suppliers s ON s.id = sp.supplier_id
            {where}
            ORDER BY sp.updated_at DESC, sp.id DESC LIMIT ?""",
        tuple(params + [limit]))
    return [dict(r) for r in rows]


def observations(offer_id: int, limit: int = 100) -> list[dict]:
    return [dict(r) for r in db.query(
        """SELECT * FROM supplier_price_observations
           WHERE supplier_product_id = ?
           ORDER BY observed_at DESC, id DESC LIMIT ?""",
        (offer_id, limit))]


def latest_observation(offer_id: int) -> dict | None:
    row = db.one(
        """SELECT * FROM supplier_price_observations
           WHERE supplier_product_id = ?
           ORDER BY observed_at DESC, id DESC LIMIT 1""",
        (offer_id,))
    return dict(row) if row else None


def _source_confidence(source_key: str = "supplier") -> tuple[int | None, float, int]:
    row = db.one("SELECT id, reliability, is_simulated FROM data_sources WHERE key = ?",
                 (source_key,))
    if row is None:
        return None, 0.5, 0
    return row["id"], float(row["reliability"] or 0.5), int(row["is_simulated"] or 0)


def record_offer_observation(offer_id: int, *, observed_at: str | None = None,
                             source_key: str = "supplier",
                             confidence: float | None = None,
                             is_simulated: bool | None = None,
                             raw=None, delivery_observed_days=None) -> int:
    item = offer(offer_id)
    if item is None:
        raise ValueError("offre fournisseur introuvable")
    observed_at = observed_at or _now()
    source_id, reliability, source_simulated = _source_confidence(source_key)
    confidence = reliability if confidence is None else float(confidence)
    simulated = (source_simulated if is_simulated is None
                 else int(bool(is_simulated)))
    payload = {
        "cost": item.get("cost"),
        "shipping_cost": item.get("shipping_cost"),
        "mandatory_fees": item.get("mandatory_fees"),
        "currency": item.get("currency"),
        "stock": item.get("stock"),
        "delivery_days_min": item.get("delivery_days_min"),
        "delivery_days_max": item.get("delivery_days_max"),
        "delivery_observed_days": delivery_observed_days,
        "rating": item.get("rating"),
        "reviews_count": item.get("reviews_count"),
        "variants": _load(item.get("variants"), None),
    }
    if raw is not None:
        payload["raw"] = raw
    fingerprint = hashlib.sha1(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
        .encode("utf-8")).hexdigest()
    existing = db.one(
        """SELECT id FROM supplier_price_observations
           WHERE supplier_product_id = ? AND fingerprint = ? LIMIT 1""",
        (offer_id, fingerprint))
    if existing:
        return int(existing["id"])
    return db.execute(
        """INSERT INTO supplier_price_observations
               (supplier_id, supplier_product_id, cost, shipping_cost,
                mandatory_fees, currency, stock, available,
                delivery_days_min, delivery_days_max, delivery_observed_days,
                rating, reviews_count, observed_at, confidence, is_simulated,
                raw_json, fingerprint)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (item["supplier_id"], offer_id, item.get("cost"),
         item.get("shipping_cost"), item.get("mandatory_fees"),
         item.get("currency"), item.get("stock"),
         None if item.get("stock") is None else (1 if int(item["stock"]) > 0 else 0),
         item.get("delivery_days_min"), item.get("delivery_days_max"),
         delivery_observed_days, item.get("rating"), item.get("reviews_count"),
         observed_at, confidence, simulated, _json(payload), fingerprint))


def save_offer(supplier_id: int, data: dict, *, source_key: str = "supplier",
               raw=None, observed_at: str | None = None) -> dict:
    """Crée ou met à jour une offre fournisseur et journalise une observation."""
    if supplier(supplier_id) is None:
        raise ValueError("fournisseur inconnu")
    external_id = str(data.get("external_id") or "").strip()
    title = str(data.get("title") or "").strip()
    if not external_id:
        raise ValueError("identifiant fournisseur obligatoire")
    if not title:
        raise ValueError("titre obligatoire")
    cost = _num(data.get("cost"))
    if cost is None:
        raise ValueError("coût obligatoire")

    existing = offer_for_supplier_external(supplier_id, external_id)
    old_variants = set()
    if existing:
        from .supplier_rules import _variants_set
        old_variants = _variants_set(existing.get("variants"))

    def choose(key: str, column: str | None = None, default=None):
        column = column or key
        if key in data and data[key] not in (None, ""):
            return data[key]
        if existing and existing.get(column) is not None:
            return existing.get(column)
        return default

    shipping_provided = ("shipping_cost" in data or "shipping" in data)
    fees_provided = "mandatory_fees" in data
    shipping = _num(data.get("shipping_cost", data.get("shipping")))
    if shipping is None and existing:
        shipping = _num(existing.get("shipping_cost"))
    fees = _num(data.get("mandatory_fees"))
    if fees is None and existing:
        fees = _num(existing.get("mandatory_fees"))
    if "shipping_known" in data:
        shipping_known = int(bool(data.get("shipping_known")))
    elif shipping_provided:
        shipping_known = 1
    else:
        shipping_known = int(existing.get("shipping_known") or 0) if existing else 0
    if "fees_known" in data:
        fees_known = int(bool(data.get("fees_known")))
    elif fees_provided:
        fees_known = 1
    else:
        fees_known = int(existing.get("fees_known") or 0) if existing else 0

    values = {
        "external_id": external_id,
        "title": title[:300],
        "cost": cost,
        "shipping_cost": 0.0 if shipping is None else shipping,
        "currency": (str(choose("currency", default="EUR")).strip().upper()
                     or "EUR"),
        "url": (str(choose("url", default="")).strip() or None),
        "sku": (str(choose("sku", default="")).strip() or None),
        "gtin": (str(choose("gtin", default="")).strip() or None),
        "brand": (str(choose("brand", default="")).strip() or None),
        "category": (str(choose("category", default="")).strip() or None),
        "image_url": (str(choose("image_url", default="")).strip() or None),
        "dimensions": (str(choose("dimensions", default="")).strip() or None),
        "features": (str(choose("features", default="")).strip() or None),
        "variants": _json(choose("variants")),
        "mandatory_fees": None if fees is None else fees,
        "shipping_known": shipping_known,
        "fees_known": fees_known,
        "rating": _num(choose("rating")),
        "reviews_count": _int(choose("reviews")),
        "sold_count": _int(choose("sold")),
        "ship_from": (str(choose("ship_from", default="")).strip() or None),
        "delivery_days_min": _int(choose("delivery_min")),
        "delivery_days_max": _int(choose("delivery_max")),
        "stock": _int(choose("stock")),
        "moq": _int(choose("moq")) or 1,
        "data_source": source_key,
        "raw": _json(raw if raw is not None else data),
        "last_checked_at": observed_at or _now(),
        "updated_at": _now(),
    }
    if existing:
        cur = db.execute(
            """UPDATE supplier_products SET title=?, cost=?, shipping_cost=?,
                      currency=?, url=?, sku=?, gtin=?, brand=?, category=?,
                      image_url=?, dimensions=?, features=?, variants=?,
                      mandatory_fees=?, shipping_known=?, fees_known=?, rating=?,
                      reviews_count=?, sold_count=?, ship_from=?,
                      delivery_days_min=?, delivery_days_max=?, stock=?, moq=?,
                      data_source=?, raw=?, last_checked_at=?, updated_at=?
               WHERE id=?""",
            (values["title"], values["cost"], values["shipping_cost"],
             values["currency"], values["url"], values["sku"], values["gtin"],
             values["brand"], values["category"], values["image_url"],
             values["dimensions"], values["features"], values["variants"],
             values["mandatory_fees"], values["shipping_known"],
             values["fees_known"], values["rating"], values["reviews_count"],
             values["sold_count"], values["ship_from"],
             values["delivery_days_min"], values["delivery_days_max"],
             values["stock"], values["moq"], values["data_source"],
             values["raw"], values["last_checked_at"], values["updated_at"],
             existing["id"]))
        offer_id = int(existing["id"])
        created = False
    else:
        offer_id = db.execute(
            """INSERT INTO supplier_products
                   (supplier_id, external_id, title, cost, shipping_cost,
                    currency, url, sku, gtin, brand, category, image_url,
                    dimensions, features, variants, mandatory_fees,
                    shipping_known, fees_known, rating, reviews_count,
                    sold_count, ship_from, delivery_days_min,
                    delivery_days_max, stock, moq, data_source, raw,
                    last_checked_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (supplier_id, values["external_id"], values["title"],
             values["cost"], values["shipping_cost"], values["currency"],
             values["url"], values["sku"], values["gtin"], values["brand"],
             values["category"], values["image_url"], values["dimensions"],
             values["features"], values["variants"], values["mandatory_fees"],
             values["shipping_known"], values["fees_known"], values["rating"],
             values["reviews_count"], values["sold_count"], values["ship_from"],
             values["delivery_days_min"], values["delivery_days_max"],
             values["stock"], values["moq"], values["data_source"],
             values["raw"], values["last_checked_at"], values["updated_at"]))
        created = True

    updated = offer(offer_id)
    if old_variants and updated:
        from .supplier_rules import _variants_set
        removed = sorted(old_variants - _variants_set(updated.get("variants")))
        if removed:
            record_risk_event(
                updated["supplier_id"], offer_id, "variant_removed",
                "warning", "Variante(s) retirée(s) : "
                + ", ".join(removed[:8]), fingerprint=hashlib.sha1(
                    ",".join(removed).encode("utf-8")).hexdigest()[:12],
                payload={"removed": removed[:20]})
    record_offer_observation(offer_id, observed_at=observed_at,
                             source_key=source_key, raw=raw)
    return {"offer": offer(offer_id), "offer_id": offer_id,
            "created": created}


def import_offers_csv(supplier_id: int, filename: str, data: bytes,
                      mapping: dict | None = None,
                      source_key: str = "csv") -> dict:
    if supplier(supplier_id) is None:
        raise ValueError("fournisseur inconnu")
    headers, rows, delimiter = parse_csv(data)
    mapping = mapping or auto_map_offers(headers)
    missing = [field for field in REQUIRED if field not in mapping]
    if missing:
        raise ValueError("colonnes obligatoires non mappées : "
                         + ", ".join(missing))
    import_id = db.execute(
        """INSERT INTO supplier_offer_imports
               (supplier_id, filename, total, state, mapping)
           VALUES (?,?,?, 'running', ?)""",
        (supplier_id, filename, len(rows),
         json.dumps(mapping, ensure_ascii=False, sort_keys=True)))
    report = {"import_id": import_id, "total": len(rows), "created": 0,
              "updated": 0, "errors": 0, "messages": []}
    for row in rows:
        try:
            values = {}
            for logical, header in mapping.items():
                value = row.get(header)
                if logical in NUMERIC:
                    values[logical] = _num(value)
                else:
                    values[logical] = (value or "").strip() if isinstance(value, str) \
                        else value
            if values.get("cost") is None:
                raise ValueError("coût illisible")
            values["shipping_known"] = 1 if mapping.get("shipping") else 0
            values["fees_known"] = 1 if mapping.get("mandatory_fees") else 0
            if "mandatory_fees" in mapping and values.get("mandatory_fees") is None:
                values["fees_known"] = 0
            result = save_offer(supplier_id, values, source_key=source_key,
                                raw=row)
            report["created" if result["created"] else "updated"] += 1
        except Exception as exc:
            report["errors"] += 1
            report["messages"].append(f"{row.get(mapping.get('title', ''), '')}: {exc}")
    report["state"] = ("done" if report["errors"] == 0
                       else ("partial" if report["created"] or report["updated"]
                             else "failed"))
    db.execute(
        """UPDATE supplier_offer_imports
           SET created=?, updated=?, errors=?, state=?, message=?
           WHERE id=?""",
        (report["created"], report["updated"], report["errors"],
         report["state"], "; ".join(report["messages"][:5])[:1000], import_id))
    report["mapping"] = mapping
    report["delimiter"] = delimiter
    return report


def offer_imports(supplier_id: int | None = None, limit: int = 50) -> list[dict]:
    if supplier_id:
        rows = db.query(
            """SELECT i.*, s.name AS supplier_name
               FROM supplier_offer_imports i
               JOIN suppliers s ON s.id = i.supplier_id
               WHERE i.supplier_id = ? ORDER BY i.id DESC LIMIT ?""",
            (supplier_id, limit))
    else:
        rows = db.query(
            """SELECT i.*, s.name AS supplier_name
               FROM supplier_offer_imports i
               JOIN suppliers s ON s.id = i.supplier_id
               ORDER BY i.id DESC LIMIT ?""", (limit,))
    return [dict(r) for r in rows]


# --------------------------------------------------------------------------
# Devises
# --------------------------------------------------------------------------
def save_fx_rate(currency: str, rate, source: str, observed_at: str,
                 base_currency: str = "EUR", is_simulated: bool = False,
                 notes: str | None = None) -> int:
    currency = (currency or "").strip().upper()
    base_currency = (base_currency or "EUR").strip().upper()
    value = _num(rate)
    if not currency or value is None or value <= 0:
        raise ValueError("taux de change invalide")
    if not (source or "").strip():
        raise ValueError("source du taux obligatoire")
    if not (observed_at or "").strip():
        raise ValueError("date du taux obligatoire")
    return db.execute(
        """INSERT OR IGNORE INTO supplier_fx_rates
               (currency, base_currency, rate, source, observed_at,
                is_simulated, notes)
           VALUES (?,?,?,?,?,?,?)""",
        (currency, base_currency, value, source.strip(), observed_at,
         1 if is_simulated else 0, notes))


def latest_fx_rate(currency: str, base_currency: str = "EUR") -> dict | None:
    currency = (currency or "").strip().upper()
    base_currency = (base_currency or "EUR").strip().upper()
    if currency == base_currency:
        return {"currency": currency, "base_currency": base_currency,
                "rate": 1.0, "source": "identité", "observed_at": None,
                "is_simulated": 0, "identity": True}
    row = db.one(
        """SELECT * FROM supplier_fx_rates
           WHERE currency = ? AND base_currency = ?
           ORDER BY observed_at DESC, id DESC LIMIT 1""",
        (currency, base_currency))
    return dict(row) if row else None


def convert(amount, currency: str, base_currency: str = "EUR") -> dict:
    value = _num(amount)
    item = latest_fx_rate(currency, base_currency)
    if value is None:
        return {"known": False, "amount": None, "rate": None, "source": None,
                "observed_at": None, "is_simulated": 0, "reason": "montant inconnu"}
    if item is None:
        return {"known": False, "amount": None, "rate": None, "source": None,
                "observed_at": None, "is_simulated": 0,
                "reason": "taux de change non vérifié"}
    return {"known": True, "amount": round(value * float(item["rate"]), 4),
            "rate": float(item["rate"]), "source": item["source"],
            "observed_at": item.get("observed_at"),
            "is_simulated": int(item.get("is_simulated") or 0),
            "identity": bool(item.get("identity"))}


def fx_rates(limit: int = 100) -> list[dict]:
    return [dict(r) for r in db.query(
        "SELECT * FROM supplier_fx_rates ORDER BY observed_at DESC, id DESC LIMIT ?",
        (limit,))]


# --------------------------------------------------------------------------
# Correspondances
# --------------------------------------------------------------------------
def matches(research_id: int, *, include_rejected: bool = False) -> list[dict]:
    clause = "" if include_rejected else "AND m.decision != 'rejected'"
    rows = db.query(
        f"""SELECT m.*, sp.title AS offer_title, sp.cost, sp.shipping_cost,
                   sp.mandatory_fees, sp.shipping_known, sp.fees_known,
                   sp.currency, sp.stock, sp.rating, sp.reviews_count,
                   sp.delivery_days_min, sp.delivery_days_max,
                   sp.moq, sp.ship_from, sp.last_checked_at, sp.variants,
                   sp.brand, sp.sku, sp.gtin, sp.url AS offer_url,
                   s.name AS supplier_name, s.slug AS supplier_slug,
                   s.status AS supplier_status
            FROM supplier_matches m
            JOIN supplier_products sp ON sp.id = m.supplier_product_id
            JOIN suppliers s ON s.id = m.supplier_id
            WHERE m.research_product_id = ? {clause}
            ORDER BY m.match_confidence DESC, m.id DESC""",
        (research_id,))
    return [dict(r) for r in rows]


def match(match_id: int) -> dict | None:
    row = db.one("SELECT * FROM supplier_matches WHERE id = ?", (match_id,))
    return dict(row) if row else None


def upsert_match(research_id: int, offer_id: int, result: dict) -> int:
    item = offer(offer_id)
    if item is None:
        raise ValueError("offre fournisseur introuvable")
    existing = db.one(
        """SELECT * FROM supplier_matches
           WHERE research_product_id = ? AND supplier_product_id = ?""",
        (research_id, offer_id))
    if existing and existing["decision"] in ("confirmed", "rejected"):
        # Une validation humaine n'est jamais écrasée par un recalcul.
        return int(existing["id"])
    values = (result["match_confidence"], result["decision"],
              _json(result["reasons"]), _json(result["matched_fields"]),
              _json(result["conflicts"]))
    if existing:
        db.execute(
            """UPDATE supplier_matches
               SET match_confidence=?, decision=?, reasons=?, matched_fields=?,
                   conflicts=?, updated_at=datetime('now')
               WHERE id=?""",
            values + (existing["id"],))
        return int(existing["id"])
    return db.execute(
        """INSERT INTO supplier_matches
               (research_product_id, supplier_id, supplier_product_id,
                match_confidence, decision, reasons, matched_fields, conflicts)
           VALUES (?,?,?,?,?,?,?,?)""",
        (research_id, item["supplier_id"], offer_id) + values)


def set_match_decision(match_id: int, decision: str) -> dict:
    if decision not in ("confirmed", "rejected", "suggested", "auto"):
        raise ValueError("décision invalide")
    db.execute(
        """UPDATE supplier_matches SET decision=?, updated_at=datetime('now')
           WHERE id=?""", (decision, match_id))
    result = match(match_id)
    if result is None:
        raise ValueError("correspondance introuvable")
    return result


# --------------------------------------------------------------------------
# Sélections
# --------------------------------------------------------------------------
def selection(research_id: int) -> dict | None:
    row = db.one(
        """SELECT sel.*, s.name AS supplier_name,
                  sp.title AS offer_title, sp.external_id AS offer_external_id
           FROM research_supplier_selections sel
           JOIN suppliers s ON s.id = sel.supplier_id
           JOIN supplier_products sp ON sp.id = sel.supplier_product_id
           WHERE sel.research_product_id = ? AND sel.state = 'selected'
           ORDER BY sel.id DESC LIMIT 1""",
        (research_id,))
    return dict(row) if row else None


def selection_history(research_id: int, limit: int = 30) -> list[dict]:
    return [dict(r) for r in db.query(
        """SELECT sel.*, s.name AS supplier_name,
                  sp.title AS offer_title
           FROM research_supplier_selections sel
           JOIN suppliers s ON s.id = sel.supplier_id
           JOIN supplier_products sp ON sp.id = sel.supplier_product_id
           WHERE sel.research_product_id = ?
           ORDER BY sel.id DESC LIMIT ?""",
        (research_id, limit))]


def insert_selection(research_id: int, offer_id: int, data: dict) -> int:
    db.execute(
        """UPDATE research_supplier_selections
           SET state='superseded', superseded_at=datetime('now')
           WHERE research_product_id = ? AND state='selected'""",
        (research_id,))
    item = offer(offer_id)
    if item is None:
        raise ValueError("offre fournisseur introuvable")
    return db.execute(
        """INSERT INTO research_supplier_selections
               (research_product_id, supplier_id, supplier_product_id,
                currency, product_cost, shipping_cost, mandatory_fees,
                landed_cost, normalized_currency, landed_cost_eur,
                fx_rate, fx_source, fx_observed_at, match_confidence,
                variant_map, notes, state)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?, 'selected')""",
        (research_id, item["supplier_id"], offer_id,
         data.get("currency"), data.get("product_cost"),
         data.get("shipping_cost"), data.get("mandatory_fees"),
         data.get("landed_cost"), data.get("normalized_currency", "EUR"),
         data.get("landed_cost_eur"), data.get("fx_rate"),
         data.get("fx_source"), data.get("fx_observed_at"),
         data.get("match_confidence"), _json(data.get("variant_map")),
         data.get("notes")))


# --------------------------------------------------------------------------
# Risques
# --------------------------------------------------------------------------
def record_risk_event(supplier_id: int, offer_id: int | None, kind: str,
                      severity: str, message: str, *,
                      fingerprint: str = "", research_id: int | None = None,
                      payload=None) -> int | None:
    dedup = f"risk:{kind}:{offer_id or supplier_id}:{fingerprint}"
    existing = db.one("SELECT id FROM supplier_risk_events WHERE dedup_key = ?",
                      (dedup,))
    if existing:
        return None
    event_id = db.execute(
        """INSERT INTO supplier_risk_events
               (supplier_id, supplier_product_id, research_product_id, kind,
                severity, message, dedup_key, payload)
           VALUES (?,?,?,?,?,?,?,?)""",
        (supplier_id, offer_id, research_id, kind, severity, message[:500],
         dedup, _json(payload)))
    from .. import notifications
    notifications.notify(
        f"supplier_{kind}", severity, "Alerte fournisseur", message,
        entity_type="supplier_offer", entity_id=offer_id or supplier_id,
        dedup_key=dedup, group_key="supplier_risk")
    return event_id


def risk_events(*, state: str = "open", supplier_id: int | None = None,
                offer_id: int | None = None, limit: int = 100) -> list[dict]:
    clauses = ["e.state = ?"]
    params: list = [state]
    if supplier_id:
        clauses.append("e.supplier_id = ?")
        params.append(supplier_id)
    if offer_id:
        clauses.append("e.supplier_product_id = ?")
        params.append(offer_id)
    rows = db.query(
        f"""SELECT e.*, s.name AS supplier_name, sp.title AS offer_title
            FROM supplier_risk_events e
            JOIN suppliers s ON s.id = e.supplier_id
            LEFT JOIN supplier_products sp ON sp.id = e.supplier_product_id
            WHERE {' AND '.join(clauses)}
            ORDER BY e.detected_at DESC, e.id DESC LIMIT ?""",
        tuple(params + [limit]))
    return [dict(r) for r in rows]


def acknowledge_risk(event_id: int) -> None:
    db.execute(
        """UPDATE supplier_risk_events
           SET state='acknowledged', acknowledged_at=datetime('now')
           WHERE id=?""", (event_id,))


# --------------------------------------------------------------------------
# Watchlist
# --------------------------------------------------------------------------
def watch(offer_id: int, research_id: int | None = None,
          reason: str = "") -> int:
    item = offer(offer_id)
    if item is None:
        raise ValueError("offre fournisseur introuvable")
    existing = db.one(
        """SELECT id FROM supplier_watchlist
           WHERE supplier_product_id = ? AND
                 ((research_product_id IS NULL AND ? IS NULL)
                  OR research_product_id = ?)""",
        (offer_id, research_id, research_id))
    if existing:
        db.execute(
            """UPDATE supplier_watchlist SET state='watching', reason=?,
                      updated_at=datetime('now') WHERE id=?""",
            (reason, existing["id"]))
        return int(existing["id"])
    return db.execute(
        """INSERT INTO supplier_watchlist
               (supplier_id, supplier_product_id, research_product_id, reason)
           VALUES (?,?,?,?)""",
        (item["supplier_id"], offer_id, research_id, reason))


def unwatch(offer_id: int, research_id: int | None = None) -> None:
    db.execute(
        """UPDATE supplier_watchlist SET state='resolved',
                  updated_at=datetime('now')
           WHERE supplier_product_id = ? AND
                 ((research_product_id IS NULL AND ? IS NULL)
                  OR research_product_id = ?)""",
        (offer_id, research_id, research_id))


def watchlist(limit: int = 100) -> list[dict]:
    return [dict(r) for r in db.query(
        """SELECT w.*, sp.title AS offer_title, sp.cost, sp.shipping_cost,
                  sp.mandatory_fees, sp.shipping_known, sp.fees_known,
                  sp.currency, sp.stock, sp.rating, sp.reviews_count,
                  sp.delivery_days_min, sp.delivery_days_max,
                  sp.last_checked_at, s.name AS supplier_name,
                  rp.title AS research_title
           FROM supplier_watchlist w
           JOIN supplier_products sp ON sp.id = w.supplier_product_id
           JOIN suppliers s ON s.id = w.supplier_id
           LEFT JOIN research_products rp ON rp.id = w.research_product_id
           WHERE w.state = 'watching'
           ORDER BY w.created_at DESC LIMIT ?""", (limit,))]


# --------------------------------------------------------------------------
# Fiabilité
# --------------------------------------------------------------------------
def save_reliability(supplier_id: int, offer_id: int | None, result: dict) -> int:
    return db.execute(
        """INSERT INTO supplier_reliability_scores
               (supplier_id, supplier_product_id, engine_version, score,
                coverage, confidence, freshness, sub_scores, missing,
                explanation, observed_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (supplier_id, offer_id, result["engine_version"], result["score"],
         result["coverage"], result.get("confidence"),
         result.get("freshness"), _json(result["sub_scores"]),
         _json(result["missing"]), _json(result.get("explanation")),
         result.get("observed_at")))


def latest_reliability(supplier_id: int,
                       offer_id: int | None = None) -> dict | None:
    if offer_id is None:
        row = db.one(
            """SELECT * FROM supplier_reliability_scores
               WHERE supplier_id = ? AND supplier_product_id IS NULL
               ORDER BY id DESC LIMIT 1""", (supplier_id,))
    else:
        row = db.one(
            """SELECT * FROM supplier_reliability_scores
               WHERE supplier_id = ? AND supplier_product_id = ?
               ORDER BY id DESC LIMIT 1""", (supplier_id, offer_id))
    return dict(row) if row else None


def stats() -> dict:
    def one(sql):
        row = db.one(sql)
        return int(row["n"]) if row else 0

    return {
        "suppliers": one("SELECT COUNT(*) n FROM suppliers"),
        "offers": one("SELECT COUNT(*) n FROM supplier_products"),
        "observations": one("SELECT COUNT(*) n FROM supplier_price_observations"),
        "pending_matches": one(
            "SELECT COUNT(*) n FROM supplier_matches WHERE decision='suggested'"),
        "risk_open": one(
            "SELECT COUNT(*) n FROM supplier_risk_events WHERE state='open'"),
        "watchlist": one(
            "SELECT COUNT(*) n FROM supplier_watchlist WHERE state='watching'"),
        "selections": one(
            "SELECT COUNT(*) n FROM research_supplier_selections "
            "WHERE state='selected'"),
    }


def offers_with_observations(limit: int = 500) -> list[dict]:
    return [dict(r) for r in db.query(
        """SELECT sp.*, s.name AS supplier_name, s.status AS supplier_status,
                  s.last_checked_at AS supplier_checked_at
           FROM supplier_products sp
           JOIN suppliers s ON s.id = sp.supplier_id
           ORDER BY sp.id LIMIT ?""", (limit,))]


def offer_observations_by_offer(limit: int = 20) -> dict[int, list[dict]]:
    rows = db.query(
        """SELECT * FROM supplier_price_observations
           ORDER BY supplier_product_id, observed_at DESC, id DESC""")
    grouped: dict[int, list[dict]] = {}
    for row in rows:
        item = dict(row)
        bucket = grouped.setdefault(item["supplier_product_id"], [])
        if len(bucket) < limit:
            bucket.append(item)
    return grouped
