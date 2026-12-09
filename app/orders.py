"""Import et gestion locale des commandes boutiques (Sprint 3, Shopify d'abord).

Principes :
  - une commande distante n'est importée qu'une seule fois ;
  - les coordonnées de livraison sont chiffrées et jamais journalisées ;
  - l'import ne passe aucune commande fournisseur et ne paie rien ;
  - une commande annulée ou remboursée est détectée et historisée.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from . import db, notifications
from .connectors.store_base import ConnectorAuthError, ConnectorError, NotSupported
from .errors import log_error
from .privacy import encrypt_address, missing_address_fields

DEFAULT_INTERVAL_MINUTES = 15


@dataclass
class OrderImportReport:
    store_id: int
    ok: bool = True
    fetched: int = 0
    created: int = 0
    updated: int = 0
    cancelled: int = 0
    refunded: int = 0
    review: int = 0
    errors: int = 0
    history_mode: str = "recent"
    history_note: str = ""
    messages: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return self.__dict__.copy()


# --------------------------------------------------------------------------
# Curseur par boutique
# --------------------------------------------------------------------------
def get_cursor(store_id: int) -> dict:
    row = db.one("SELECT * FROM order_sync_cursors WHERE store_id = ?", (store_id,))
    if row is None:
        db.execute(
            "INSERT OR IGNORE INTO order_sync_cursors(store_id) VALUES (?)",
            (store_id,),
        )
        row = db.one("SELECT * FROM order_sync_cursors WHERE store_id = ?", (store_id,))
    return dict(row)


def save_cursor(store_id: int, *, cursor: str | None = None,
                last_order_at: str | None = None,
                error: str | None = None) -> None:
    db.execute(
        """UPDATE order_sync_cursors
           SET cursor = COALESCE(?, cursor), last_order_at = COALESCE(?, last_order_at),
               last_sync_at = datetime('now'), last_error = ?, updated_at = datetime('now')
           WHERE store_id = ?""",
        (cursor, last_order_at, error, store_id),
    )


def save_settings(store_id: int, data: dict) -> None:
    get_cursor(store_id)
    db.execute(
        """UPDATE order_sync_cursors
           SET enabled = ?, interval_minutes = ?, updated_at = datetime('now')
           WHERE store_id = ?""",
        (1 if data.get("enabled") else 0,
         max(1, int(data.get("interval_minutes") or DEFAULT_INTERVAL_MINUTES)),
         store_id),
    )


def stores_due_orders() -> list[dict]:
    rows = db.query(
        """SELECT s.*, COALESCE(c.enabled, 1) AS sync_enabled,
                  COALESCE(c.interval_minutes, ?) AS interval_minutes,
                  c.last_sync_at AS order_last_sync
           FROM stores s
           LEFT JOIN order_sync_cursors c ON c.store_id = s.id
           WHERE s.channel = 'shopify' AND COALESCE(c.enabled, 1) = 1""",
        (DEFAULT_INTERVAL_MINUTES,),
    )
    due = []
    for row in rows:
        if _minutes_since(row["order_last_sync"]) >= int(row["interval_minutes"] or 15):
            due.append(dict(row))
    return due


def _minutes_since(timestamp: str | None) -> float:
    if not timestamp:
        return 10**9
    row = db.one("SELECT (julianday('now') - julianday(?)) * 1440.0 AS m", (timestamp,))
    return float(row["m"]) if row and row["m"] is not None else 10**9


# --------------------------------------------------------------------------
# Import
# --------------------------------------------------------------------------
def import_orders(store_id: int, *, transport=None, full: bool = False,
                  limit: int = 250) -> OrderImportReport:
    from .sync import build_connector

    report = OrderImportReport(store_id=store_id)
    try:
        store, connector = build_connector(store_id, transport)
    except Exception as exc:
        report.ok = False
        report.messages.append(str(exc))
        return report

    cursor = get_cursor(store_id)
    since_id = None if full else (cursor.get("cursor") or None)
    if full:
        try:
            access = connector.history_access()
        except Exception:
            access = {"mode": "unknown", "extended": False,
                      "message": "portées Shopify illisibles"}
        report.history_mode = access.get("mode") or "unknown"
        report.history_note = access.get("message") or ""
        if not access.get("extended"):
            report.messages.append(
                "Import historique partiel : " + report.history_note)
    try:
        orders = connector.fetch_orders(limit=limit, since_id=since_id,
                                        full_history=full)
    except ConnectorAuthError as exc:
        _auth_error(store, exc)
        report.ok = False
        report.errors += 1
        report.messages.append(str(exc))
        save_cursor(store_id, error=str(exc)[:300])
        return report
    except (ConnectorError, NotSupported) as exc:
        log_error("orders", f"import commandes boutique #{store_id}: {exc}",
                  code="ORDER_FETCH", context={"store_id": store_id})
        notifications.notify(
            "order_sync_error", "warning", "Import de commandes en échec",
            f"{store['name']} : {exc}",
            entity_type="store", entity_id=store_id,
            dedup_key=f"order_sync_error:{store_id}", group_key="orders",
        )
        report.ok = False
        report.errors += 1
        report.messages.append(str(exc))
        save_cursor(store_id, error=str(exc)[:300])
        return report

    max_cursor = cursor.get("cursor")
    max_placed = cursor.get("last_order_at")
    for order in orders:
        report.fetched += 1
        try:
            outcome = _upsert_order(store_id, order, report)
        except Exception as exc:  # une commande cassée ne bloque pas les autres
            report.errors += 1
            log_error("orders", f"commande {order.get('external_order_id')}: {exc}",
                      code="ORDER_UPSERT", context={"store_id": store_id})
            continue
        external_id = str(order.get("external_order_id") or "")
        if external_id and (max_cursor is None or external_id.isdigit()
                            and int(external_id) > int(str(max_cursor))):
            max_cursor = external_id
        placed = order.get("placed_at")
        if placed and (max_placed is None or placed > max_placed):
            max_placed = placed
        if outcome == "created":
            report.created += 1
        elif outcome == "cancelled":
            report.cancelled += 1
        elif outcome == "refunded":
            report.refunded += 1
        elif outcome == "updated":
            report.updated += 1

    if not full:
        save_cursor(store_id, cursor=str(max_cursor) if max_cursor else None,
                    last_order_at=max_placed, error=None)
    else:
        save_cursor(store_id, last_order_at=max_placed, error=None)

    report.review = int((db.one(
        "SELECT COUNT(*) AS n FROM orders WHERE store_id = ? AND review_required = 1",
        (store_id,),
    ) or [0])[0] or 0)

    db.execute(
        """INSERT INTO sync_logs(store_id, operation, state, items_count, message, payload)
           VALUES (?, 'import_orders', ?, ?, ?, ?)""",
        (store_id, "ok" if report.errors == 0 else "partial", report.created,
         f"{report.created} créée(s), {report.updated} mise(s) à jour, "
         f"{report.cancelled} annulée(s), {report.refunded} remboursée(s)",
         json.dumps(report.as_dict(), ensure_ascii=False)),
    )
    if report.created:
        notifications.notify(
            "orders_imported", "info", "Nouvelles commandes importées",
            f"{store['name']} : {report.created} nouvelle(s) commande(s).",
            entity_type="store", entity_id=store_id,
            dedup_key=f"orders_imported:{store_id}:{_today()}:{report.created}",
            group_key="orders",
        )
    return report


def _auth_error(store: dict, exc: Exception) -> None:
    db.execute("UPDATE stores SET status = 'expired', last_error = ? WHERE id = ?",
               (str(exc)[:300], store["id"]))
    log_error("orders", f"{store['name']}: {exc}", code="AUTH_EXPIRED",
              context={"store_id": store["id"]})
    notifications.notify(
        "connection_error", "critical", "Jeton expiré",
        f"{store['name']} : {exc}. La synchronisation des commandes est interrompue.",
        entity_type="store", entity_id=store["id"],
        dedup_key=f"connection_error:{store['id']}:expired", group_key="sync",
    )


def _today() -> str:
    row = db.one("SELECT date('now') AS d")
    return row["d"] if row else ""


def _upsert_order(store_id: int, order: dict,
                  report: OrderImportReport) -> str:
    external_id = str(order.get("external_order_id") or "")
    if not external_id:
        raise ValueError("commande sans identifiant distant")
    existing = db.one(
        "SELECT * FROM orders WHERE store_id = ? AND external_order_id = ?",
        (store_id, external_id),
    )
    new_status = _derive_status(order, existing)

    if existing is None:
        order_id = db.execute(
            """INSERT INTO orders(store_id, external_order_id, order_number,
                                  currency, total_sale, status, placed_at,
                                  financial_status, fulfillment_status,
                                  cancel_reason, cancelled_at, shipping_address_enc,
                                  note, total_tax, total_discounts, last_synced_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?, datetime('now'))""",
            (store_id, external_id, order.get("order_number"),
             order.get("currency") or "EUR", order.get("total_sale") or 0,
             new_status, order.get("placed_at"),
             order.get("financial_status") or None,
             order.get("fulfillment_status") or None,
             order.get("cancel_reason") or None, order.get("cancelled_at") or None,
             encrypt_address(order.get("shipping_address")),
             order.get("note") or None,
             float(order.get("total_tax") or 0),
             float(order.get("total_discounts") or 0)),
        )
        _insert_items(order_id, store_id, order.get("items") or [])
        recompute_order(order_id)
        _history(order_id, "status", None, new_status, "import boutique")
        notifications.notify(
            "new_order", "info", "Nouvelle commande",
            f"{order.get('order_number') or external_id} : "
            f"{len(order.get('items') or [])} article(s), "
            f"{float(order.get('total_sale') or 0):.2f} €.",
            entity_type="order", entity_id=order_id,
            dedup_key=f"new_order:{store_id}:{external_id}",
            group_key="orders",
        )
        return "created"

    # Mise à jour d'une commande déjà connue : jamais de doublon d'articles.
    old_status = existing["status"]
    db.execute(
        """UPDATE orders SET order_number = ?, currency = ?, total_sale = ?,
                  financial_status = ?, fulfillment_status = ?,
                  cancel_reason = ?, cancelled_at = ?,
                  total_tax = ?, total_discounts = ?,
                  status = ?, last_synced_at = datetime('now'),
                  updated_at = datetime('now')
           WHERE id = ?""",
        (order.get("order_number"), order.get("currency") or "EUR",
         order.get("total_sale") or 0, order.get("financial_status") or None,
         order.get("fulfillment_status") or None, order.get("cancel_reason") or None,
         order.get("cancelled_at") or None,
         float(order.get("total_tax") or 0),
         float(order.get("total_discounts") or 0), new_status, existing["id"]),
    )
    if new_status != old_status:
        _history(existing["id"], "status", old_status, new_status, "synchronisation")
        if new_status == "cancelled":
            notifications.notify(
                "order_cancelled", "warning", "Commande annulée",
                f"Commande {existing['order_number'] or external_id} annulée dans la boutique.",
                entity_type="order", entity_id=existing["id"],
                dedup_key=f"order_cancelled:{existing['id']}", group_key="orders",
            )
            return "cancelled"
        if new_status == "refunded":
            notifications.notify(
                "order_refunded", "warning", "Commande remboursée",
                f"Commande {existing['order_number'] or external_id} remboursée.",
                entity_type="order", entity_id=existing["id"],
                dedup_key=f"order_refunded:{existing['id']}", group_key="orders",
            )
            return "refunded"
    recompute_order(existing["id"])
    return "updated"


def _derive_status(order: dict, existing) -> str:
    if order.get("cancelled_at"):
        return "cancelled"
    if (order.get("financial_status") in ("refunded", "voided")
            or float(order.get("refunded_total") or 0) >= float(order.get("total_sale") or 0) > 0):
        return "refunded"
    if order.get("fulfillment_status") == "fulfilled":
        return "shipped"
    if existing is not None and existing["status"] in ("ordered", "shipped", "delivered"):
        return existing["status"]
    return "pending"


def _insert_items(order_id: int, store_id: int, items: list[dict]) -> None:
    for item in items:
        mapping = _resolve_mapping(store_id, item)
        product_id = mapping["product_id"] if mapping else None
        variant_id = mapping["variant_id"] if mapping else None
        supplier_id = None
        supplier_item_id = None
        cost = 0.0
        issue = None
        state = "ready"
        if variant_id:
            variant = db.one(
                """SELECT v.*, p.primary_supplier_id, p.source_product_id
                   FROM product_variants v JOIN products p ON p.id = v.product_id
                   WHERE v.id = ?""",
                (variant_id,),
            )
            if variant:
                cost = float(variant["cost"] or 0)
                supplier_id = variant["primary_supplier_id"]
                if variant["source_product_id"]:
                    sp = db.one("SELECT * FROM supplier_products WHERE id = ?",
                                (variant["source_product_id"],))
                    supplier_item_id = sp["external_id"] if sp else None
                if not supplier_id:
                    state = "unmapped"
                    issue = "fournisseur inconnu"
        else:
            state = "unmapped"
            issue = "variante non associée"

        db.execute(
            """INSERT OR IGNORE INTO order_items(
                   order_id, product_id, variant_id, supplier_id, supplier_item_id,
                   title, variant_title, sku, external_item_id, quantity,
                   sale_price, cost_price, discount_amount, tax_amount,
                   mapping_id, item_state, issue)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (order_id, product_id, variant_id, supplier_id, supplier_item_id,
             item.get("title") or "Article", item.get("variant_title") or "",
             item.get("sku") or "", item.get("external_item_id") or None,
             int(item.get("quantity") or 1), float(item.get("sale_price") or 0),
             cost, float(item.get("discount_amount") or 0),
             float(item.get("tax_amount") or 0),
             mapping["id"] if mapping else None, state, issue),
        )


def _resolve_mapping(store_id: int, item: dict) -> dict | None:
    external_variant_id = item.get("external_variant_id")
    if external_variant_id:
        row = db.one(
            "SELECT * FROM variant_mappings WHERE store_id = ? AND external_variant_id = ?",
            (store_id, str(external_variant_id)),
        )
        if row:
            return dict(row)
    sku = (item.get("sku") or "").strip()
    if not sku:
        return None
    row = db.one(
        """SELECT v.id AS variant_id, v.product_id, v.sku
           FROM product_variants v WHERE v.sku = ? ORDER BY v.id LIMIT 1""",
        (sku,),
    )
    if row is None:
        return None
    mapping_id = db.execute(
        """INSERT OR IGNORE INTO variant_mappings(
               store_id, product_id, variant_id, external_variant_id, external_sku)
           VALUES (?,?,?,?,?)""",
        (store_id, row["product_id"], row["variant_id"], f"sku:{sku}", sku),
    )
    saved = db.one(
        "SELECT * FROM variant_mappings WHERE store_id = ? AND external_variant_id = ?",
        (store_id, f"sku:{sku}"),
    )
    return {
        "id": saved["id"] if saved else None,
        "product_id": row["product_id"],
        "variant_id": row["variant_id"],
        "external_sku": sku,
    }


def map_item(item_id: int, variant_id: int) -> None:
    """Association manuelle d'un article à une variante locale."""
    item = db.one("SELECT * FROM order_items WHERE id = ?", (item_id,))
    if item is None:
        raise ValueError("article inconnu")
    variant = db.one(
        """SELECT v.*, p.primary_supplier_id, p.source_product_id
           FROM product_variants v JOIN products p ON p.id = v.product_id
           WHERE v.id = ?""",
        (variant_id,),
    )
    if variant is None:
        raise ValueError("variante inconnue")
    order = db.one("SELECT * FROM orders WHERE id = ?", (item["order_id"],))
    supplier_item_id = None
    if variant["source_product_id"]:
        sp = db.one("SELECT * FROM supplier_products WHERE id = ?",
                    (variant["source_product_id"],))
        supplier_item_id = sp["external_id"] if sp else None
    mapping_id = db.execute(
        """INSERT OR IGNORE INTO variant_mappings(
               store_id, product_id, variant_id, external_variant_id, external_sku)
           VALUES (?,?,?,?,?)""",
        (order["store_id"], variant["product_id"], variant_id,
         f"manual:{item['id']}", variant["sku"] or ""),
    )
    db.execute(
        """UPDATE order_items SET product_id = ?, variant_id = ?, supplier_id = ?,
                  supplier_item_id = ?, cost_price = ?, mapping_id = ?,
                  item_state = 'ready', issue = NULL WHERE id = ?""",
        (variant["product_id"], variant_id, variant["primary_supplier_id"],
         supplier_item_id, float(variant["cost"] or 0), mapping_id, item_id),
    )
    recompute_order(item["order_id"])
    _history(item["order_id"], "variant_mapping", None, str(variant_id),
             f"article #{item_id} associé manuellement")


def recompute_order(order_id: int) -> dict:
    order = db.one("SELECT * FROM orders WHERE id = ?", (order_id,))
    if order is None:
        raise ValueError("commande inconnue")
    items = db.query("SELECT * FROM order_items WHERE order_id = ?", (order_id,))
    total_cost = sum(float(i["cost_price"] or 0) * int(i["quantity"] or 1)
                     for i in items)
    rule = db.one(
        "SELECT * FROM pricing_rules WHERE is_active = 1 ORDER BY priority, id LIMIT 1"
    )
    fee_pct = float(rule["fee_pct"]) if rule else 0.029
    fee_fixed = float(rule["fee_fixed"]) if rule else 0.25
    fees = round(float(order["total_sale"] or 0) * fee_pct + fee_fixed, 2)
    profit = round(float(order["total_sale"] or 0) - total_cost - fees, 2)

    problems = []
    unmapped = [i for i in items if i["item_state"] != "ready"]
    if unmapped:
        problems.append(f"{len(unmapped)} article(s) non associé(s)")
    missing_supplier = [i for i in items if not i["supplier_id"]]
    if missing_supplier:
        problems.append("fournisseur manquant")
    address = _address(order)
    missing = missing_address_fields(address)
    if missing:
        problems.append("adresse incomplète : " + ", ".join(missing))

    db.execute(
        """UPDATE orders SET total_cost = ?, fees_total = ?, profit_estimated = ?,
                  review_required = ?, review_reason = ?, updated_at = datetime('now')
           WHERE id = ?""",
        (round(total_cost, 2), fees, profit, 1 if problems else 0,
         "; ".join(problems) or None, order_id),
    )
    return {"total_cost": round(total_cost, 2), "fees_total": fees,
            "profit_estimated": profit, "problems": problems}


# --------------------------------------------------------------------------
# Lecture / détail
# --------------------------------------------------------------------------
def list_orders(status: str | None = None, limit: int = 300) -> list[dict]:
    where = ""
    params: list = []
    if status == "to_process":
        where = " WHERE o.status = 'pending' AND o.review_required = 0"
    elif status == "review":
        where = " WHERE o.review_required = 1"
    elif status == "awaiting_supplier":
        where = (" WHERE EXISTS (SELECT 1 FROM supplier_orders so WHERE so.order_id = o.id "
                 "AND so.state IN ('draft','awaiting_validation','approved','submitted'))")
    elif status in ("shipped", "delivered", "cancelled", "refunded", "pending", "ordered"):
        where = " WHERE o.status = ?"
        params.append(status)
    params.append(limit)
    return db.query(
        f"""SELECT o.*, s.name AS store_name,
                   (SELECT COUNT(*) FROM order_items i WHERE i.order_id = o.id) AS item_count
            FROM orders o JOIN stores s ON s.id = o.store_id
            {where}
            ORDER BY o.created_at DESC, o.id DESC LIMIT ?""",
        tuple(params),
    )


def order_kpis() -> dict:
    def scalar(sql: str, params: tuple = ()) -> int:
        row = db.one(sql, params)
        return int(row[0]) if row else 0

    return {
        "total": scalar("SELECT COUNT(*) FROM orders"),
        "to_process": scalar(
            "SELECT COUNT(*) FROM orders WHERE status = 'pending' AND review_required = 0"),
        "awaiting_supplier": scalar(
            """SELECT COUNT(DISTINCT order_id) FROM supplier_orders
               WHERE state IN ('draft','awaiting_validation','approved','submitted')"""),
        "done": scalar(
            "SELECT COUNT(*) FROM orders WHERE status IN ('shipped','delivered')"),
        "review": scalar("SELECT COUNT(*) FROM orders WHERE review_required = 1"),
    }


def get_order(order_id: int) -> dict | None:
    order = db.one(
        """SELECT o.*, s.name AS store_name, s.channel
           FROM orders o JOIN stores s ON s.id = o.store_id WHERE o.id = ?""",
        (order_id,),
    )
    if order is None:
        return None
    data = dict(order)
    data["address"] = _address(order)
    data["items"] = [dict(r) for r in db.query(
        """SELECT i.*, p.title AS product_title, v.sku AS variant_sku
           FROM order_items i
           LEFT JOIN products p ON p.id = i.product_id
           LEFT JOIN product_variants v ON v.id = i.variant_id
           WHERE i.order_id = ? ORDER BY i.id""", (order_id,))]
    data["supplier_orders"] = [dict(r) for r in db.query(
        """SELECT so.*, sup.name AS supplier_name
           FROM supplier_orders so JOIN suppliers sup ON sup.id = so.supplier_id
           WHERE so.order_id = ? ORDER BY so.id""", (order_id,))]
    data["events"] = [dict(r) for r in db.query(
        """SELECT e.*, so.supplier_id FROM supplier_order_events e
           JOIN supplier_orders so ON so.id = e.supplier_order_id
           WHERE so.order_id = ? ORDER BY e.id""", (order_id,))]
    data["tracking"] = [dict(r) for r in db.query(
        "SELECT * FROM tracking_events WHERE order_id = ? ORDER BY id DESC",
        (order_id,))]
    data["history"] = [dict(r) for r in db.query(
        "SELECT * FROM order_status_history WHERE order_id = ? ORDER BY id DESC",
        (order_id,))]
    data["fulfillments"] = [dict(r) for r in db.query(
        "SELECT * FROM fulfillments WHERE order_id = ? ORDER BY id", (order_id,))]
    return data


def _address(order) -> dict:
    from .privacy import decrypt_address

    return decrypt_address(order["shipping_address_enc"])


def _history(order_id: int, field_name: str, old, new, reason: str) -> None:
    db.execute(
        """INSERT INTO order_status_history(order_id, field, old_value, new_value, reason)
           VALUES (?,?,?,?,?)""",
        (order_id, field_name, None if old is None else str(old),
         None if new is None else str(new), reason),
    )


# --------------------------------------------------------------------------
# Annulation / remboursement
# --------------------------------------------------------------------------
def mark_cancelled(order_id: int, reason: str = "annulation manuelle") -> None:
    order = db.one("SELECT * FROM orders WHERE id = ?", (order_id,))
    if order is None:
        raise ValueError("commande inconnue")
    if order["status"] == "cancelled":
        return
    db.execute(
        "UPDATE orders SET status = 'cancelled', cancel_reason = ?, "
        "updated_at = datetime('now') WHERE id = ?", (reason[:300], order_id))
    _history(order_id, "status", order["status"], "cancelled", reason)
    _cancel_pending_supplier_orders(order_id, reason)
    notifications.notify(
        "order_cancelled", "warning", "Commande annulée",
        f"Commande {(order['order_number'] or order_id)} annulée : {reason}.",
        entity_type="order", entity_id=order_id,
        dedup_key=f"order_cancelled:{order_id}", group_key="orders")


def mark_refunded(order_id: int, amount: float | None = None,
                  reason: str = "remboursement manuel") -> None:
    order = db.one("SELECT * FROM orders WHERE id = ?", (order_id,))
    if order is None:
        raise ValueError("commande inconnue")
    total = float(order["total_sale"] or 0)
    refunded = float(amount if amount is not None else total)
    status = "refunded" if refunded >= total else order["status"]
    db.execute(
        """UPDATE orders SET refunded_total = ?, status = ?,
                  updated_at = datetime('now') WHERE id = ?""",
        (refunded, status, order_id))
    _history(order_id, "refunded_total", order["refunded_total"], refunded, reason)
    if status == "refunded":
        _history(order_id, "status", order["status"], "refunded", reason)
        notifications.notify(
            "order_refunded", "warning", "Commande remboursée",
            f"Commande {(order['order_number'] or order_id)} remboursée "
            f"({refunded:.2f} €).",
            entity_type="order", entity_id=order_id,
            dedup_key=f"order_refunded:{order_id}", group_key="orders")


def _cancel_pending_supplier_orders(order_id: int, reason: str) -> None:
    for so in db.query(
        """SELECT * FROM supplier_orders WHERE order_id = ?
           AND state IN ('draft','awaiting_validation','approved')""",
        (order_id,),
    ):
        db.execute(
            "UPDATE supplier_orders SET state = 'cancelled', error = ?, "
            "updated_at = datetime('now') WHERE id = ?",
            (reason[:300], so["id"]))
        log_supplier_event(so["id"], "cancelled", reason)


# --------------------------------------------------------------------------
# Événements et suivi
# --------------------------------------------------------------------------
def log_supplier_event(supplier_order_id: int, event: str, message: str = "",
                       payload: dict | None = None) -> None:
    db.execute(
        """INSERT INTO supplier_order_events(supplier_order_id, event, message, payload)
           VALUES (?,?,?,?)""",
        (supplier_order_id, event, (message or "")[:500],
         json.dumps(payload or {}, ensure_ascii=False, default=str)),
    )


def record_tracking(order_id: int, tracking_no: str, carrier: str = "",
                    status: str = "info_received", location: str = "") -> int:
    if not (tracking_no or "").strip():
        raise ValueError("numéro de suivi manquant")
    order = db.one("SELECT * FROM orders WHERE id = ?", (order_id,))
    if order is None:
        raise ValueError("commande inconnue")
    event_id = db.execute(
        """INSERT INTO tracking_events(order_id, carrier, tracking_no, status, location)
           VALUES (?,?,?,?,?)""",
        (order_id, carrier.strip() or None, tracking_no.strip(), status, location or None),
    )
    fulfillment = db.one(
        "SELECT * FROM fulfillments WHERE order_id = ? ORDER BY id DESC LIMIT 1",
        (order_id,))
    if fulfillment:
        db.execute(
            """UPDATE fulfillments SET tracking_no = ?, carrier = ?,
                      updated_at = datetime('now') WHERE id = ?""",
            (tracking_no.strip(), carrier.strip() or None, fulfillment["id"]))
    if order["status"] not in ("cancelled", "refunded"):
        db.execute(
            "UPDATE orders SET status = CASE WHEN status = 'pending' THEN 'ordered' "
            "ELSE status END, updated_at = datetime('now') WHERE id = ?",
            (order_id,))
    _history(order_id, "tracking", None, tracking_no.strip(),
             f"{carrier or 'transporteur inconnu'} / {status}")
    return event_id
