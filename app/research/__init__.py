"""Product Finder & Research Import Engine (Sprint 4.1).

Toute donnée de recherche provient d'une observation tracée :
source, date, confiance, JSON brut et indicateur simulé. Aucune valeur
manquante n'est inventée : elle reste absente et sera affichée « Non vérifié ».

Ce module ne publie rien. Il peut créer un brouillon local en réutilisant le
moteur tarifaire existant ; la validation et la publication restent humaines.
"""
from __future__ import annotations

import json
import re
import unicodedata
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from .. import db, notifications
from ..errors import log_error
from ..importer import parse_csv
from ..pricing import resolve_price
from ..security import redact
from ..url_safety import (
    FetchError, UnsafeURLError, extract_product, fetch_url, parse_money,
    validate_url,
)

RESEARCH_FIELDS = (
    "title", "url", "external_id", "cost", "suggested_price", "currency",
    "category", "niche", "description", "image_url", "stock", "sold",
    "rating", "reviews", "sku", "gtin", "brand", "dimensions", "features",
    "variants",
)
NUMERIC_FIELDS = {"cost", "suggested_price", "stock", "sold", "rating", "reviews"}

# champ logique -> synonymes de colonnes CSV
RESEARCH_SYNONYMS: dict[str, list[str]] = {
    "title": ["title", "name", "nom", "produit", "product", "libelle", "libellé"],
    "url": ["url", "link", "lien", "product_url", "page"],
    "external_id": ["external_id", "id", "sku", "product_id", "item_id", "ref"],
    "cost": ["cost", "prix_achat", "purchase_price", "cout", "coût",
             "supplier_price", "price"],
    "suggested_price": ["suggested_price", "sell_price", "prix_vente",
                        "retail_price", "prix_conseille"],
    "currency": ["currency", "devise"],
    "category": ["category", "categorie", "catégorie", "type"],
    "niche": ["niche", "segment"],
    "description": ["description", "desc", "resume", "résumé"],
    "image_url": ["image", "image_url", "img", "photo", "picture"],
    "stock": ["stock", "qty", "quantite", "quantité", "inventory"],
    "sold": ["sold", "sales", "ventes", "sold_count"],
    "rating": ["rating", "note", "stars"],
    "reviews": ["reviews", "reviews_count", "nb_avis", "avis"],
    "sku": ["sku", "reference_sku", "vendor_sku"],
    "gtin": ["gtin", "ean", "upc", "barcode", "code_barre"],
    "brand": ["brand", "marque", "manufacturer"],
    "dimensions": ["dimensions", "size", "taille", "mesures"],
    "features": ["features", "caracteristiques", "caractéristiques", "attributes"],
    "variants": ["variants", "variantes", "colors", "couleurs"],
}

REQUIRED_FIELDS = ("title",)


class ResearchError(ValueError):
    """Entrée de recherche invalide."""


@dataclass
class ImportReport:
    import_id: int
    kind: str
    total: int = 0
    created: int = 0
    updated: int = 0
    skipped: int = 0
    errors: int = 0
    state: str = "done"
    messages: list[str] = field(default_factory=list)
    research_ids: list[int] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "import_id": self.import_id, "kind": self.kind, "total": self.total,
            "created": self.created, "updated": self.updated,
            "skipped": self.skipped, "errors": self.errors,
            "state": self.state, "messages": self.messages[:20],
        }


# --------------------------------------------------------------------------
# Sources et normalisation
# --------------------------------------------------------------------------
def seed_sources() -> None:
    """Complète le registre sans écraser une configuration existante."""
    defaults = (
        ("manual", "Saisie manuelle", "manual", 1.0, 0, "available",
         "données saisies par l'opérateur"),
        ("csv", "Import CSV", "csv", 0.8, 0, "available",
         "fichier fourni par l'opérateur"),
        ("url", "Import URL", "url", 0.6, 0, "available",
         "page publique lue avec protection SSRF"),
        ("supplier", "Catalogue fournisseur", "supplier", 0.9, 0, "available",
         "catalogue interne des fournisseurs"),
        ("trending", "Signaux tendance", "api", 0.5, 1, "not_connected",
         "aucune source autorisée connectée"),
        ("ads", "Signaux publicitaires", "api", 0.5, 1, "not_connected",
         "aucune source autorisée connectée"),
        ("simulated", "Jeu de démonstration", "simulated", 0.3, 1,
         "available", "données explicitement simulées"),
    )
    for item in defaults:
        db.execute(
            """INSERT OR IGNORE INTO data_sources
                   (key, name, kind, reliability, is_simulated, status, notes)
               VALUES (?,?,?,?,?,?,?)""",
            item,
        )


def sources() -> list[dict]:
    return [dict(r) for r in db.query("SELECT * FROM data_sources ORDER BY id")]


def source(key: str) -> dict:
    if not key:
        raise ResearchError("source de données manquante")
    row = db.one("SELECT * FROM data_sources WHERE key = ?", (key,))
    if row is None:
        raise ResearchError(f"source de données inconnue : {key}")
    return dict(row)


def _strip_accents(value: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFKD", value)
                   if not unicodedata.combining(ch))


def title_key(title: str) -> str:
    text = _strip_accents((title or "").lower())
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return " ".join(text.split())


def url_key(url: str | None) -> str | None:
    if not url:
        return None
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return None
    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path = re.sub(r"/+", "/", parsed.path or "/").rstrip("/") or "/"
    query = [
        (k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in {"utm_source", "utm_medium", "utm_campaign",
                             "utm_term", "utm_content", "fbclid", "gclid",
                             "msclkid", "igshid", "ref", "spm"}
    ]
    return urlunparse(("", host, path, "", urlencode(sorted(query)), ""))


def auto_map(headers: list[str]) -> dict[str, str]:
    mapping: dict[str, str] = {}
    normed = {(h or "").strip().lower().replace("-", "_").replace(" ", "_"): h
              for h in headers}
    for logical, aliases in RESEARCH_SYNONYMS.items():
        for alias in aliases:
            if alias in normed:
                mapping[logical] = normed[alias]
                break
    return mapping


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _json_text(value) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, str):
        return value.strip() or None
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _decimal(value, field_name: str) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ResearchError(f"{field_name}: booléen invalide")
    if isinstance(value, (int, float, Decimal)):
        parsed_direct = Decimal(str(value))
        if not parsed_direct.is_finite():
            raise ResearchError(f"{field_name}: valeur non finie interdite")
        return parsed_direct
    text = str(value).strip()
    if not text:
        return None
    parsed = parse_money(text)
    if parsed is None:
        raise ResearchError(f"{field_name}: valeur numérique invalide « {text[:40]} »")
    try:
        parsed = Decimal(str(parsed))
    except InvalidOperation as exc:
        raise ResearchError(f"{field_name}: valeur numérique invalide") from exc
    if not parsed.is_finite():
        raise ResearchError(f"{field_name}: valeur non finie interdite")
    return parsed


def _safe_raw(raw) -> str | None:
    if raw is None:
        return None
    try:
        text = json.dumps(raw, ensure_ascii=False, default=str, sort_keys=True)
    except (TypeError, ValueError):
        return None
    text = redact(text)
    return text[:20_000]


# --------------------------------------------------------------------------
# Observations / provenance
# --------------------------------------------------------------------------
def record_observation(research_id: int, src: dict, field_name: str, *,
                       value_text=None, value_num=None, currency=None,
                       observed_at: str | None = None,
                       confidence: float | None = None,
                       raw=None, is_simulated: bool | None = None) -> int:
    if value_text is None and value_num is None:
        raise ResearchError("observation sans valeur")
    confidence = (src.get("reliability") if confidence is None else confidence)
    simulated = (int(src.get("is_simulated") or 0)
                 if is_simulated is None else int(bool(is_simulated)))
    if raw is None:
        raw = {"field": field_name,
               "value": value_text if value_text is not None else value_num}
    return db.execute(
        """INSERT INTO research_observations
               (research_product_id, source_id, field, value_text, value_num,
                currency, observed_at, confidence, raw_json, is_simulated)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (research_id, src.get("id"), field_name,
         None if value_text is None else str(value_text)[:4000],
         None if value_num is None else float(value_num),
         currency, observed_at or _now(),
         None if confidence is None else float(confidence),
         _safe_raw(raw), simulated),
    )


def observations(research_id: int) -> list[dict]:
    return [dict(r) for r in db.query(
        """SELECT o.*, s.key AS source_key, s.name AS source_name
           FROM research_observations o
           LEFT JOIN data_sources s ON s.id = o.source_id
           WHERE o.research_product_id = ?
           ORDER BY o.observed_at DESC, o.id DESC""",
        (research_id,),
    )]


def latest_values(research_id: int) -> dict:
    """Dernière valeur vérifiée par champ (provenance incluse)."""
    rows = db.query(
        """SELECT o.*, s.key AS source_key, s.name AS source_name
           FROM research_observations o
           LEFT JOIN data_sources s ON s.id = o.source_id
           WHERE o.research_product_id = ?
           ORDER BY o.observed_at DESC, o.id DESC""",
        (research_id,),
    )
    latest: dict[str, dict] = {}
    for row in rows:
        if row["field"] not in latest:
            latest[row["field"]] = dict(row)
    return latest


# --------------------------------------------------------------------------
# Création / déduplication
# --------------------------------------------------------------------------
def _conflicts(candidate: dict, *, external_id: str | None,
               category: str | None, niche: str | None) -> bool:
    """Un titre proche ne suffit pas : un identifiant ou une caractéristique
    franchement différente interdit la fusion automatique."""
    if external_id and candidate.get("external_id"):
        if str(external_id).strip().lower() != str(
                candidate["external_id"]).strip().lower():
            return True
    if category and candidate.get("category"):
        if title_key(str(category)) != title_key(str(candidate["category"])):
            return True
    if niche and candidate.get("niche"):
        if title_key(str(niche)) != title_key(str(candidate["niche"])):
            return True
    return False


def _find_duplicate(*, tkey: str | None, ukey: str | None,
                    external_id: str | None, source_id: int | None,
                    category: str | None = None,
                    niche: str | None = None) -> dict | None:
    if external_id and source_id is not None:
        row = db.one(
            """SELECT * FROM research_products
               WHERE external_id = ? AND source_id = ? ORDER BY id LIMIT 1""",
            (str(external_id), source_id),
        )
        if row:
            return dict(row)
    if ukey:
        row = db.one(
            "SELECT * FROM research_products WHERE url_key = ? ORDER BY id LIMIT 1",
            (ukey,),
        )
        if row:
            return dict(row)
    if tkey:
        rows = db.query(
            "SELECT * FROM research_products WHERE title_key = ? ORDER BY id LIMIT 1",
            (tkey,),
        )
        if rows:
            candidate = dict(rows[0])
            if not _conflicts(candidate, external_id=external_id,
                              category=category, niche=niche):
                return candidate
    return None


def _fill_missing(existing: dict, fields: dict, *, src: dict,
                  confidence: float | None,
                  observed_at: str) -> None:
    updates = []
    params = []
    column_map = {
        "title": "title", "url": "url", "external_id": "external_id",
        "cost": "cost", "suggested_price": "suggested_price",
        "category": "category", "niche": "niche", "description": "description",
        "image_url": "image_url", "currency": "currency",
        "stock": "stock", "sold": "sold", "rating": "rating",
        "reviews": "reviews", "sku": "sku", "gtin": "gtin", "brand": "brand",
        "dimensions": "dimensions", "features": "features",
        "variants": "variants",
    }
    for logical, column in column_map.items():
        value = fields.get(logical)
        if value is None:
            continue
        if existing.get(column) in (None, ""):
            updates.append(f"{column} = ?")
            params.append(float(value) if logical in NUMERIC_FIELDS else value)
        elif logical in NUMERIC_FIELDS and float(value) > 0:
            # un nouveau coût/prix positif remplace l'ancien, avec observation
            updates.append(f"{column} = ?")
            params.append(float(value))
    updates.append("last_observed_at = ?")
    params.append(observed_at)
    updates.append("updated_at = ?")
    params.append(observed_at)
    if confidence is not None:
        updates.append("confidence = COALESCE(MAX(confidence, ?), ?)")
        params.extend([confidence, confidence])
    params.append(existing["id"])
    db.execute(
        f"UPDATE research_products SET {', '.join(updates)} WHERE id = ?",
        tuple(params),
    )


def _record_fields(research_id: int, fields: dict, *, src: dict,
                   observed_at: str, confidence: float | None,
                   raw, is_simulated: bool | None) -> None:
    for logical in RESEARCH_FIELDS:
        value = fields.get(logical)
        if value is None or value == "":
            continue
        if logical in NUMERIC_FIELDS:
            record_observation(
                research_id, src, logical, value_num=float(value),
                currency=fields.get("currency"), observed_at=observed_at,
                confidence=confidence, raw=raw, is_simulated=is_simulated)
        else:
            record_observation(
                research_id, src, logical, value_text=value,
                currency=fields.get("currency"), observed_at=observed_at,
                confidence=confidence, raw=raw, is_simulated=is_simulated)


def create_research_product(
    *,
    title: str,
    source_key: str = "manual",
    url: str | None = None,
    external_id: str | None = None,
    cost=None,
    price=None,
    currency: str | None = None,
    category: str | None = None,
    niche: str | None = None,
    description: str | None = None,
    image_url: str | None = None,
    stock=None,
    sold=None,
    rating=None,
    reviews=None,
    sku: str | None = None,
    gtin: str | None = None,
    brand: str | None = None,
    dimensions: str | None = None,
    features: str | None = None,
    variants=None,
    notes: str | None = None,
    observed_at: str | None = None,
    confidence: float | None = None,
    raw=None,
    is_simulated: bool | None = None,
    dedupe: bool = True,
) -> dict:
    """Crée (ou rattache à l'existant) un produit de recherche tracé."""
    title = (title or "").strip()
    if not title:
        raise ResearchError("titre obligatoire")
    src = source(source_key)
    tkey = title_key(title)
    ukey = url_key(url)
    observed_at = observed_at or _now()

    numeric = {
        "cost": _decimal(cost, "coût"),
        "suggested_price": _decimal(price, "prix suggéré"),
        "stock": _decimal(stock, "stock"),
        "sold": _decimal(sold, "ventes"),
        "rating": _decimal(rating, "note"),
        "reviews": _decimal(reviews, "nombre d'avis"),
    }
    for name, value in numeric.items():
        if value is not None and value < 0:
            raise ResearchError(f"{name}: valeur négative interdite")
    fields = {
        "title": title,
        "url": (url or "").strip() or None,
        "external_id": (external_id or "").strip() or None,
        "cost": numeric["cost"],
        "suggested_price": numeric["suggested_price"],
        "currency": (currency or "").strip().upper() or None,
        "category": (category or "").strip() or None,
        "niche": (niche or "").strip() or None,
        "description": (description or "").strip() or None,
        "image_url": (image_url or "").strip() or None,
        "stock": numeric["stock"],
        "sold": numeric["sold"],
        "rating": numeric["rating"],
        "reviews": numeric["reviews"],
        "sku": (sku or "").strip() or None,
        "gtin": (gtin or "").strip() or None,
        "brand": (brand or "").strip() or None,
        "dimensions": (dimensions or "").strip() or None,
        "features": (features or "").strip() or None,
        "variants": (_json_text(variants)),
    }

    existing = _find_duplicate(
        tkey=tkey, ukey=ukey, external_id=fields["external_id"],
        source_id=src.get("id"), category=fields["category"],
        niche=fields["niche"]) if dedupe else None

    if existing is not None:
        _fill_missing(existing, fields, src=src, confidence=confidence,
                      observed_at=observed_at)
        _record_fields(existing["id"], fields, src=src,
                       observed_at=observed_at, confidence=confidence,
                       raw=raw, is_simulated=is_simulated)
        return {"id": existing["id"], "created": False, "duplicate": True,
                "title": existing["title"]}

    research_id = db.execute(
        """INSERT INTO research_products
               (title, url, url_key, title_key, external_id, description,
                image_url, cost, suggested_price, currency, category, niche,
                stock, sold, rating, reviews, sku, gtin, brand, dimensions,
                features, variants,
                source_id, confidence, last_observed_at, notes, status,
                updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?, 'new', ?)""",
        (title, fields["url"], ukey, tkey, fields["external_id"],
         fields["description"], fields["image_url"],
         None if numeric["cost"] is None else float(numeric["cost"]),
         None if numeric["suggested_price"] is None else float(numeric["suggested_price"]),
         fields["currency"], fields["category"], fields["niche"],
         None if numeric["stock"] is None else int(numeric["stock"]),
         None if numeric["sold"] is None else int(numeric["sold"]),
         None if numeric["rating"] is None else float(numeric["rating"]),
         None if numeric["reviews"] is None else int(numeric["reviews"]),
         fields["sku"], fields["gtin"], fields["brand"], fields["dimensions"],
         fields["features"], fields["variants"],
         src.get("id"),
         float(confidence if confidence is not None else src.get("reliability") or 0),
         observed_at, notes, observed_at),
    )
    _record_fields(research_id, fields, src=src, observed_at=observed_at,
                   confidence=confidence, raw=raw, is_simulated=is_simulated)
    return {"id": research_id, "created": True, "duplicate": False,
            "title": title}


# --------------------------------------------------------------------------
# Import manuel / CSV / URL
# --------------------------------------------------------------------------
def _open_import(kind: str, src: dict, *, filename=None, url=None,
                 total=0) -> int:
    return db.execute(
        """INSERT INTO research_imports
               (source_id, kind, filename, url, total, state)
           VALUES (?,?,?,?,?, 'running')""",
        (src.get("id"), kind, filename, url, total),
    )


def _close_import(import_id: int, report: ImportReport, message: str = "") -> None:
    state = report.state
    db.execute(
        """UPDATE research_imports
           SET total=?, created=?, updated=?, skipped=?, errors=?,
               state=?, message=?, payload=?
           WHERE id=?""",
        (report.total, report.created, report.updated, report.skipped,
         report.errors, state, (message or "")[:1000],
         json.dumps(report.as_dict(), ensure_ascii=False), import_id),
    )


def _import_row(import_id: int, row_number, title, action, research_id,
                error=None) -> None:
    db.execute(
        """INSERT INTO research_import_rows
               (import_id, row_number, title, action, research_product_id, error)
           VALUES (?,?,?,?,?,?)""",
        (import_id, row_number, (title or "")[:300], action, research_id,
         None if error is None else str(error)[:500]),
    )


def import_manual(values: dict) -> ImportReport:
    src = source("manual")
    import_id = _open_import("manual", src, total=1)
    report = ImportReport(import_id=import_id, kind="manual", total=1)
    try:
        result = create_research_product(
            title=values.get("title"),
            source_key="manual",
            url=values.get("url"),
            external_id=values.get("external_id"),
            cost=values.get("cost"), price=values.get("price"),
            currency=values.get("currency"), category=values.get("category"),
            niche=values.get("niche"), description=values.get("description"),
            image_url=values.get("image_url"), stock=values.get("stock"),
            sold=values.get("sold"), rating=values.get("rating"),
            reviews=values.get("reviews"), notes=values.get("notes"),
            raw={"manual": True},
        )
    except Exception as exc:
        report.errors = 1
        report.state = "failed"
        report.messages.append(str(exc))
        _import_row(import_id, 1, values.get("title"), "error", None, exc)
        _close_import(import_id, report, str(exc))
        raise
    if result["created"]:
        report.created = 1
        action = "created"
    else:
        report.updated = 1
        action = "duplicate"
    report.research_ids.append(result["id"])
    _import_row(import_id, 1, result["title"], action, result["id"])
    _close_import(import_id, report)
    notifications.notify(
        "research_imported", "info", "Produit de recherche ajouté",
        f"{result['title']} (saisie manuelle).",
        entity_type="research", entity_id=result["id"],
        dedup_key=f"research-manual:{result['id']}")
    return report


def import_csv(filename: str, data: bytes,
               mapping: dict[str, str] | None = None,
               source_key: str = "csv") -> ImportReport:
    src = source(source_key)
    try:
        headers, rows, _delimiter = parse_csv(data)
    except Exception as exc:
        raise ResearchError(f"CSV illisible : {exc}") from exc
    mapping = mapping or auto_map(headers)
    missing = [name for name in REQUIRED_FIELDS if name not in mapping]
    if missing:
        raise ResearchError(
            "colonnes obligatoires non mappées : " + ", ".join(missing))

    import_id = _open_import("csv", src, filename=filename, total=len(rows))
    report = ImportReport(import_id=import_id, kind="csv", total=len(rows))
    seen: set[str] = set()

    def value(row: dict, logical: str):
        column = mapping.get(logical)
        if not column:
            return None
        raw_value = row.get(column)
        if raw_value is None:
            return None
        text = str(raw_value).strip()
        return text or None

    for index, row in enumerate(rows, start=2):  # ligne 1 = en-têtes
        title = value(row, "title")
        try:
            if not title:
                raise ResearchError("titre manquant")
            key = title_key(title) or ("|".join([
                url_key(value(row, "url")) or "",
                value(row, "external_id") or "",
            ]))
            if key in seen:
                report.skipped += 1
                _import_row(import_id, index, title, "duplicate", None,
                            "doublon dans le fichier")
                continue
            seen.add(key)
            result = create_research_product(
                title=title,
                source_key=source_key,
                url=value(row, "url"),
                external_id=value(row, "external_id"),
                cost=value(row, "cost"),
                price=value(row, "suggested_price"),
                currency=value(row, "currency"),
                category=value(row, "category"),
                niche=value(row, "niche"),
                description=value(row, "description"),
                image_url=value(row, "image_url"),
                stock=value(row, "stock"),
                sold=value(row, "sold"),
                rating=value(row, "rating"),
                reviews=value(row, "reviews"),
                raw={"csv": filename, "row": index,
                     "values": {k: v for k, v in row.items()}},
            )
        except Exception as exc:
            report.errors += 1
            report.messages.append(f"ligne {index}: {exc}")
            _import_row(import_id, index, title, "error", None, exc)
            log_error("research", f"ligne CSV {index}: {exc}",
                      code="RESEARCH_CSV_ROW",
                      context={"import_id": import_id, "row": index})
            continue
        if result["created"]:
            report.created += 1
            action = "created"
        else:
            report.updated += 1
            action = "duplicate"
        report.research_ids.append(result["id"])
        _import_row(import_id, index, result["title"], action, result["id"])

    if report.errors and not (report.created or report.updated):
        report.state = "failed"
    elif report.errors:
        report.state = "partial"
    else:
        report.state = "done"
    _close_import(import_id, report)
    return report


def import_url(url: str, *, fetcher=None) -> ImportReport:
    """Importe une page publique. Aucune donnée absente n'est complétée."""
    src = source("url")
    safe_url = (url or "").strip()
    import_id = _open_import("url", src, url=safe_url, total=1)
    report = ImportReport(import_id=import_id, kind="url", total=1)
    try:
        validate_url(safe_url)
        if fetcher is None:
            fetched = fetch_url(safe_url)
        else:
            fetched = fetcher(safe_url)
        document = fetched.text if hasattr(fetched, "text") else str(fetched)
        final_url = getattr(fetched, "final_url", safe_url)
        status = getattr(fetched, "status", 200)
        headers = getattr(fetched, "headers", {}) or {}
        extracted = extract_product(document, final_url)
        title = extracted.get("title")
        if not title:
            raise ResearchError("aucun titre produit détecté sur la page")
        canonical = extracted.get("canonical_url") or final_url
        price_text = extracted.get("price")
        price_value = parse_money(price_text) if price_text is not None else None
        result = create_research_product(
            title=title,
            source_key="url",
            url=final_url,
            external_id=extracted.get("external_id"),
            cost=None,
            price=price_value,
            currency=extracted.get("currency"),
            description=extracted.get("description"),
            image_url=extracted.get("image_url"),
            raw={
                "url": safe_url,
                "final_url": final_url,
                "canonical_url": canonical,
                "status": status,
                "content_type": headers.get("content-type"),
                "origins": extracted.get("_origins", {}),
                "present": extracted.get("_present", []),
            },
        )
        # Trace explicite de la lecture réseau, y compris champs non trouvés.
        record_observation(
            result["id"], src, "fetch",
            value_text=final_url, observed_at=_now(), raw={
                "status": status,
                "present": extracted.get("_present", []),
                "missing": [f for f in RESEARCH_FIELDS
                            if f not in extracted.get("_present", [])],
            })
        if price_text is not None and price_value is None:
            record_observation(result["id"], src, "price_text",
                               value_text=price_text)
        if getattr(fetched, "redirects", None):
            record_observation(result["id"], src, "redirects",
                               value_text=json.dumps(getattr(fetched, "redirects")))
    except (UnsafeURLError, FetchError, ResearchError, ValueError) as exc:
        report.errors = 1
        report.state = "failed"
        report.messages.append(str(exc))
        _import_row(import_id, 1, safe_url, "error", None, exc)
        _close_import(import_id, report, str(exc))
        raise
    if result["created"]:
        report.created = 1
        action = "created"
    else:
        report.updated = 1
        action = "duplicate"
    report.research_ids.append(result["id"])
    _import_row(import_id, 1, result["title"], action, result["id"])
    _close_import(import_id, report)
    return report


# --------------------------------------------------------------------------
# Lecture / brouillon
# --------------------------------------------------------------------------
def get(research_id: int) -> dict | None:
    row = db.one(
        """SELECT rp.*, s.key AS source_key, s.name AS source_name,
                  s.is_simulated AS source_simulated
           FROM research_products rp
           LEFT JOIN data_sources s ON s.id = rp.source_id
           WHERE rp.id = ?""",
        (research_id,),
    )
    return dict(row) if row else None


def list_products(*, q: str = "", status: str = "", source_key: str = "",
                  missing: bool = False, limit: int = 200) -> list[dict]:
    clauses = []
    params: list = []
    if q:
        clauses.append("(rp.title LIKE ? OR rp.url LIKE ? OR rp.category LIKE ?)")
        like = f"%{q}%"
        params.extend([like, like, like])
    if status:
        clauses.append("rp.status = ?")
        params.append(status)
    if source_key:
        clauses.append("s.key = ?")
        params.append(source_key)
    if missing:
        clauses.append("(rp.cost IS NULL OR rp.suggested_price IS NULL)")
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = db.query(
        f"""SELECT rp.*, s.key AS source_key, s.name AS source_name,
                   s.is_simulated AS source_simulated,
                   (SELECT COUNT(*) FROM research_observations o
                     WHERE o.research_product_id = rp.id) AS observations_count
            FROM research_products rp
            LEFT JOIN data_sources s ON s.id = rp.source_id
            {where}
            ORDER BY rp.id DESC LIMIT ?""",
        tuple(params + [limit]),
    )
    return [dict(r) for r in rows]


def stats() -> dict:
    total = db.one("SELECT COUNT(*) AS n FROM research_products")
    imported = db.one("SELECT COUNT(*) AS n FROM research_products WHERE status='imported'")
    missing = db.one(
        "SELECT COUNT(*) AS n FROM research_products WHERE cost IS NULL")
    observations_count = db.one("SELECT COUNT(*) AS n FROM research_observations")
    return {
        "total": int(total["n"] if total else 0),
        "imported": int(imported["n"] if imported else 0),
        "missing_cost": int(missing["n"] if missing else 0),
        "observations": int(observations_count["n"] if observations_count else 0),
    }


def imports(limit: int = 50) -> list[dict]:
    return [dict(r) for r in db.query(
        """SELECT i.*, s.name AS source_name
           FROM research_imports i
           LEFT JOIN data_sources s ON s.id = i.source_id
           ORDER BY i.id DESC LIMIT ?""", (limit,))]


def import_detail(import_id: int) -> tuple[dict | None, list[dict]]:
    row = db.one("SELECT * FROM research_imports WHERE id = ?", (import_id,))
    if row is None:
        return None, []
    rows = [dict(r) for r in db.query(
        "SELECT * FROM research_import_rows WHERE import_id = ? ORDER BY id",
        (import_id,))]
    return dict(row), rows


def create_draft(research_id: int, *, store_id: int | None = None) -> dict:
    """Crée un brouillon local. Aucune publication automatique."""
    research = get(research_id)
    if research is None:
        raise ResearchError("produit de recherche introuvable")
    if research.get("draft_product_id"):
        return {"product_id": research["draft_product_id"],
                "draft_id": None, "already": True}

    cost_raw = research.get("cost")
    if cost_raw is None:
        latest = latest_values(research_id).get("cost")
        if latest and latest.get("value_num") is not None:
            cost_raw = latest["value_num"]
    if cost_raw is None:
        raise ResearchError(
            "coût non vérifié : brouillon refusé (aucune valeur inventée)")
    cost = Decimal(str(cost_raw))
    if cost <= 0:
        raise ResearchError("coût nul ou négatif : brouillon refusé")

    rule = None
    try:
        breakdown, rule = resolve_price(
            float(cost), supplier_id=research.get("supplier_id"),
            store_id=store_id)
    except ValueError as exc:
        breakdown = None
        log_error("research", f"brouillon recherche #{research_id}: {exc}",
                  code="RESEARCH_NO_RULE")
    price = breakdown.price if breakdown else None
    blocked = bool(breakdown.blocked) if breakdown else True
    block_reason = (breakdown.block_reason if breakdown
                    else "aucune règle de prix applicable")

    provenance = observations(research_id)
    simulated = any(int(o.get("is_simulated") or 0) for o in provenance)
    payload = {
        "research_id": research_id,
        "title": research["title"],
        "description": research.get("description"),
        "cost": float(cost),
        "price": price,
        "currency": research.get("currency"),
        "blocked": blocked,
        "block_reason": block_reason,
        "price_breakdown": breakdown.as_dict() if breakdown else None,
        "source": research.get("source_key"),
        "source_name": research.get("source_name"),
        "provenance": {
            "observations": len(provenance),
            "simulated": simulated,
            "last_observed_at": research.get("last_observed_at"),
        },
        "stock_verified": research.get("stock") is not None,
        "images": [research["image_url"]] if research.get("image_url") else [],
        "auto_publish": False,
    }

    with closing(db.connect()) as conn, conn:
        cur = conn.execute(
            """INSERT INTO products
                   (primary_supplier_id, title, description_html, vendor,
                    product_type, tags, status, target_price, cost_snapshot,
                    min_margin_pct, updated_at)
               VALUES (?,?,?,?,?,?, 'paused', ?,?,?, datetime('now'))""",
            (research.get("supplier_id"), research["title"],
             research.get("description"),
             (research.get("source_name") or "Recherche")[:120],
             research.get("category"), research.get("niche"),
             price, float(cost),
             float(rule.get("min_margin_pct") or 0) if rule else 0),
        )
        product_id = cur.lastrowid
        conn.execute(
            """INSERT INTO product_variants
                   (product_id, sku, cost, price, stock)
               VALUES (?,?,?,?,?)""",
            (product_id, research.get("external_id"), float(cost), price, 0),
        )
        if research.get("image_url"):
            conn.execute(
                """INSERT INTO product_images(product_id, url, position, is_primary)
                   VALUES (?,?,0,1)""",
                (product_id, research["image_url"]),
            )
        cur = conn.execute(
            """INSERT INTO drafts(product_id, store_id, payload, state)
               VALUES (?,?,?,?)""",
            (product_id, store_id,
             json.dumps(payload, ensure_ascii=False, default=str),
             "failed" if blocked else "draft"),
        )
        draft_id = cur.lastrowid
        conn.execute(
            """UPDATE research_products
               SET status='imported', draft_product_id=?, updated_at=datetime('now')
               WHERE id=?""",
            (product_id, research_id),
        )
        conn.commit()

    notifications.notify(
        "research_draft_created", "info", "Brouillon créé depuis la recherche",
        f"{research['title']} → produit #{product_id} (aucune publication).",
        entity_type="research", entity_id=research_id,
        dedup_key=f"research-draft:{research_id}")
    return {"product_id": product_id, "draft_id": draft_id,
            "price": price, "blocked": blocked,
            "block_reason": block_reason, "simulated": simulated,
            "already": False}
