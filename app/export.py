"""Export Shopify (CSV d'import produits)."""
from __future__ import annotations

import csv
import html
import io
import re
import unicodedata

from . import db

COLS = [
    "Handle", "Title", "Body (HTML)", "Vendor", "Type", "Tags", "Published",
    "Option1 Name", "Option1 Value", "Variant SKU", "Variant Grams",
    "Variant Inventory Tracker", "Variant Inventory Qty", "Variant Inventory Policy",
    "Variant Fulfillment Service", "Variant Price", "Variant Compare At Price",
    "Variant Requires Shipping", "Variant Taxable", "Image Src", "Status",
]


def slugify(text: str, fallback: str) -> str:
    flat = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    s = re.sub(r"[^a-z0-9]+", "-", flat.lower()).strip("-")
    return s[:60] or fallback


def build_csv(store_id: int | None = None) -> bytes:
    sql = """
        SELECT p.*, v.price AS variant_price, v.sku, v.stock,
               (SELECT url FROM product_images i WHERE i.product_id = p.id
                 ORDER BY i.is_primary DESC, i.position LIMIT 1) AS image
        FROM products p
        LEFT JOIN product_variants v ON v.product_id = p.id
        WHERE p.status != 'archived'
        ORDER BY p.id
    """
    rows = db.query(sql)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(COLS)
    for r in rows:
        price = r["variant_price"] or r["target_price"] or 0
        writer.writerow([
            slugify(r["title"], f"produit-{r['id']}"),
            r["title"],
            f"<p>{html.escape(r['title'])}</p>",
            r["vendor"] or "DROPMASTER",
            r["product_type"] or "",
            r["tags"] or "",
            "FALSE",
            "Title", "Default Title",
            r["sku"] or f"DM-{r['id']}",
            500, "shopify", r["stock"] or 0, "deny", "manual",
            f"{price:.2f}", "", "TRUE", "TRUE",
            r["image"] or "", "draft",
        ])
    return buf.getvalue().encode("utf-8-sig")
