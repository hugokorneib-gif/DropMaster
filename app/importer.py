"""Import CSV : analyse, mapping, déduplication, création de brouillons."""
from __future__ import annotations

import csv
import io
import json
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timezone

from . import db
from .connectors import get_supplier_connector
from .errors import log_error
from .pricing import price_with_rules

# champ logique -> synonymes de colonnes
SYNONYMS: dict[str, list[str]] = {
    "external_id": ["external_id", "id", "sku", "product_id", "item_id", "ref"],
    "title": ["title", "name", "nom", "produit", "product", "libelle", "libellé"],
    "cost": ["cost", "price", "prix", "prix_achat", "purchase_price", "cout", "coût"],
    "shipping": ["shipping", "shipping_cost", "port", "frais_port", "livraison", "ship"],
    "url": ["url", "link", "lien", "product_url"],
    "rating": ["rating", "note", "stars", "avis_note"],
    "reviews": ["reviews", "reviews_count", "nb_avis", "avis"],
    "sold": ["sold", "sales", "ventes", "sold_count"],
    "stock": ["stock", "qty", "quantite", "quantité", "inventory"],
    "image": ["image", "image_url", "img", "photo", "picture"],
    "ship_from": ["ship_from", "origine", "country", "pays"],
    "delivery_min": ["delivery_min", "delai_min", "délai_min"],
    "delivery_max": ["delivery_max", "delai_max", "délai_max"],
    "moq": ["moq", "min_order", "minimum"],
    "currency": ["currency", "devise"],
}

REQUIRED_FIELDS = ("external_id", "title", "cost")


def _norm(h: str) -> str:
    return (h or "").strip().lower().replace("-", "_").replace(" ", "_")


def auto_map(headers: list[str]) -> dict[str, str]:
    mapping: dict[str, str] = {}
    normed = {_norm(h): h for h in headers}
    for logical, aliases in SYNONYMS.items():
        for alias in aliases:
            if alias in normed:
                mapping[logical] = normed[alias]
                break
    return mapping


def parse_csv(data: bytes) -> tuple[list[str], list[dict], str]:
    text = data.decode("utf-8-sig", errors="replace")
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        delimiter = dialect.delimiter
    except csv.Error:
        delimiter = ";" if sample.count(";") > sample.count(",") else ","
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    rows = [dict(r) for r in reader]
    headers = list(reader.fieldnames or [])
    return headers, rows, delimiter


@dataclass
class ImportSummary:
    job_id: int
    total: int = 0
    created: int = 0
    updated: int = 0
    skipped: int = 0
    errors: int = 0
    messages: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "job_id": self.job_id, "total": self.total, "created": self.created,
            "updated": self.updated, "skipped": self.skipped, "errors": self.errors,
            "messages": self.messages[:20],
        }


def _rules() -> list[dict]:
    return [dict(r) for r in db.query("SELECT * FROM pricing_rules")]


def import_csv(
    supplier_id: int,
    filename: str,
    data: bytes,
    mapping: dict[str, str] | None = None,
) -> ImportSummary:
    supplier = db.one("SELECT * FROM suppliers WHERE id = ?", (supplier_id,))
    if supplier is None:
        raise ValueError("fournisseur inconnu")

    headers, rows, delimiter = parse_csv(data)
    mapping = mapping or auto_map(headers)
    missing = [f for f in REQUIRED_FIELDS if f not in mapping]
    if missing:
        raise ValueError("colonnes obligatoires non mappées: " + ", ".join(missing))

    job_id = db.execute(
        """INSERT INTO import_jobs(supplier_id, source_type, filename, mapping_json,
                                   total_rows, state)
           VALUES (?, 'csv', ?, ?, ?, 'running')""",
        (supplier_id, filename, json.dumps(mapping, ensure_ascii=False), len(rows)),
    )
    summary = ImportSummary(job_id=job_id, total=len(rows))
    connector = get_supplier_connector(dict(supplier))
    rules = _rules()
    seen_in_file: set[str] = set()

    for index, row in enumerate(rows, start=1):
        try:
            sp = connector.parse_row(row, mapping)
        except Exception as exc:  # ligne invalide
            summary.errors += 1
            db.execute(
                """INSERT INTO import_rows(job_id, row_number, title, action, error)
                   VALUES (?,?,?,?,?)""",
                (job_id, index, (row.get(mapping.get("title", ""), "") or "")[:200],
                 "error", str(exc)[:500]),
            )
            log_error("import", f"ligne {index}: {exc}", code="CSV_ROW",
                      context={"job_id": job_id, "row": index})
            continue

        if sp.external_id in seen_in_file:
            summary.skipped += 1
            db.execute(
                """INSERT INTO import_rows(job_id, row_number, external_id, title,
                                           action, error)
                   VALUES (?,?,?,?, 'skipped_duplicate', ?)""",
                (job_id, index, sp.external_id, sp.title, "doublon dans le fichier"),
            )
            continue
        seen_in_file.add(sp.external_id)

        existing = db.one(
            "SELECT * FROM supplier_products WHERE supplier_id = ? AND external_id = ?",
            (supplier_id, sp.external_id),
        )

        try:
            with closing(db.connect()) as conn, conn:
                if existing:
                    conn.execute(
                        """UPDATE supplier_products
                           SET title=?, cost=?, shipping_cost=?, currency=?, url=?,
                               rating=?, reviews_count=?, sold_count=?, ship_from=?,
                               delivery_days_min=?, delivery_days_max=?, stock=?,
                               moq=?, last_checked_at=datetime('now')
                           WHERE id=?""",
                        (sp.title, sp.cost, sp.shipping_cost, sp.currency, sp.url,
                         sp.rating, sp.reviews_count, sp.sold_count, sp.ship_from,
                         sp.delivery_days_min, sp.delivery_days_max, sp.stock,
                         sp.moq, existing["id"]),
                    )
                    sp_id = existing["id"]
                else:
                    cur = conn.execute(
                        """INSERT INTO supplier_products
                           (supplier_id, external_id, url, title, cost, shipping_cost,
                            currency, rating, reviews_count, sold_count, ship_from,
                            delivery_days_min, delivery_days_max, stock, moq,
                            last_checked_at)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?, datetime('now'))""",
                        (supplier_id, sp.external_id, sp.url, sp.title, sp.cost,
                         sp.shipping_cost, sp.currency, sp.rating, sp.reviews_count,
                         sp.sold_count, sp.ship_from, sp.delivery_days_min,
                         sp.delivery_days_max, sp.stock, sp.moq),
                    )
                    sp_id = cur.lastrowid
                conn.commit()
        except Exception as exc:
            summary.errors += 1
            db.execute(
                """INSERT INTO import_rows(job_id, row_number, external_id, title,
                                           action, error) VALUES (?,?,?,?, 'error', ?)""",
                (job_id, index, sp.external_id, sp.title, str(exc)[:500]),
            )
            log_error("import", f"enregistrement {sp.external_id}: {exc}",
                      code="CSV_PERSIST", context={"job_id": job_id})
            continue

        product = db.one(
            "SELECT * FROM products WHERE source_product_id = ?", (sp_id,)
        )

        if product is not None:
            # produit déjà importé : mise à jour du coût + historique si changement
            if abs((product["cost_snapshot"] or 0) - sp.delivered_cost) > 0.005:
                db.execute(
                    "UPDATE products SET cost_snapshot=?, updated_at=datetime('now') WHERE id=?",
                    (sp.delivered_cost, product["id"]),
                )
                db.execute(
                    """INSERT INTO price_history(product_id, source, old_cost, new_cost,
                                                 reason, created_at)
                       VALUES (?, 'supplier', ?, ?, 'import CSV', datetime('now'))""",
                    (product["id"], product["cost_snapshot"], sp.delivered_cost),
                )
            summary.updated += 1
            db.execute(
                """INSERT INTO import_rows(job_id, row_number, external_id, title,
                                           action, product_id) VALUES (?,?,?,?, 'updated', ?)""",
                (job_id, index, sp.external_id, sp.title, product["id"]),
            )
            continue

        # nouveau produit -> prix calculé -> brouillon
        try:
            breakdown = price_with_rules(rules, {"supplier_id": supplier_id,
                                                 "cost": sp.delivered_cost})
            blocked = breakdown.blocked
        except Exception as exc:
            blocked = True
            breakdown = None
            log_error("pricing", f"{sp.external_id}: {exc}", code="NO_RULE")

        with closing(db.connect()) as conn, conn:
            cur = conn.execute(
                """INSERT INTO products(primary_supplier_id, source_product_id, title,
                                        vendor, status, target_price, cost_snapshot,
                                        min_margin_pct, updated_at)
                   VALUES (?,?,?,?, 'active', ?,?,?, datetime('now'))""",
                (supplier_id, sp_id, sp.title, supplier["name"],
                 breakdown.price if breakdown else None, sp.delivered_cost,
                 (breakdown.margin_on_price_pct if breakdown else 0)),
            )
            product_id = cur.lastrowid
            conn.execute(
                """INSERT INTO product_variants(product_id, supplier_variant_id, sku,
                                                cost, price, stock)
                   VALUES (?,?,?,?,?,?)""",
                (product_id, sp.external_id, sp.external_id, sp.delivered_cost,
                 breakdown.price if breakdown else None, sp.stock or 0),
            )
            if sp.image_url:
                conn.execute(
                    """INSERT INTO product_images(product_id, url, position, is_primary)
                       VALUES (?,?,0,1)""",
                    (product_id, sp.image_url),
                )
            payload = {
                "title": sp.title,
                "source": {"supplier_id": supplier_id, "external_id": sp.external_id},
                "delivered_cost": sp.delivered_cost,
                "price": breakdown.price if breakdown else None,
                "blocked": blocked,
                "block_reason": breakdown.block_reason if breakdown else "aucune règle",
                "images": [sp.image_url] if sp.image_url else [],
                "raw": sp.raw,
            }
            cur = conn.execute(
                """INSERT INTO drafts(product_id, payload, state)
                   VALUES (?,?,?)""",
                (product_id, json.dumps(payload, ensure_ascii=False, default=str),
                 "failed" if blocked else "draft"),
            )
            draft_id = cur.lastrowid
            conn.commit()

        summary.created += 1
        db.execute(
            """INSERT INTO import_rows(job_id, row_number, external_id, title, action,
                                       product_id, draft_id)
               VALUES (?,?,?,?, 'created', ?,?)""",
            (job_id, index, sp.external_id, sp.title, product_id, draft_id),
        )

    state = "done" if summary.errors == 0 else ("partial" if summary.created or summary.updated else "failed")
    db.execute(
        """UPDATE import_jobs
           SET created_rows=?, updated_rows=?, skipped_rows=?, error_rows=?,
               state=?, finished_at=datetime('now'), message=?
           WHERE id=?""",
        (summary.created, summary.updated, summary.skipped, summary.errors,
         state, f"{delimiter!r} mappé sur {len(mapping)} champs", job_id),
    )
    return summary
