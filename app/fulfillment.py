"""Fulfillment semi-automatique : préparation, validation humaine, suivi.

Aucune commande fournisseur n'est passée ni payée par le logiciel. Le logiciel
prépare un brouillon, l'utilisateur valide, passe la commande auprès du
fournisseur, puis enregistre la référence. Le suivi est ensuite synchronisé
vers Shopify via l'API officielle.

Statuts fournisseur (séparés des statuts client) :
  draft -> awaiting_validation -> approved -> submitted -> confirmed
        -> shipped -> delivered / cancelled / failed
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from . import db, notifications, orders
from .connectors.store_base import (
    ConnectorAuthError, ConnectorConflict, ConnectorError, ConnectorUncertain,
    NotSupported,
)
from .errors import log_error


@dataclass
class PrepareReport:
    order_id: int
    ok: bool = True
    prepared: int = 0
    reused: int = 0
    issues: list[str] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return self.__dict__.copy()


@dataclass
class TrackingReport:
    ok: bool = True
    skipped: bool = False
    message: str = ""
    shopify_fulfillment_id: str | None = None


def _order(order_id: int) -> dict:
    row = db.one("SELECT * FROM orders WHERE id = ?", (order_id,))
    if row is None:
        raise ValueError("commande inconnue")
    return dict(row)


def _writable(order: dict) -> None:
    if order["status"] in ("cancelled", "refunded"):
        raise ValueError("commande annulée ou remboursée : fulfillment interdit")


# --------------------------------------------------------------------------
# Préparation
# --------------------------------------------------------------------------
def prepare_supplier_orders(order_id: int, *, dry_run: bool = False) -> PrepareReport:
    order = _order(order_id)
    _writable(order)
    report = PrepareReport(order_id=order_id)

    already = {
        row["order_item_id"]
        for row in db.query(
            """SELECT fi.order_item_id FROM fulfillment_items fi
               JOIN fulfillments f ON f.id = fi.fulfillment_id
               WHERE f.order_id = ? AND f.state NOT IN ('failed','cancelled')""",
            (order_id,),
        )
    }
    items = db.query(
        "SELECT * FROM order_items WHERE order_id = ? ORDER BY id", (order_id,)
    )
    pending = [i for i in items if i["id"] not in already]
    if not pending:
        report.messages.append("aucun article à préparer")
        return report

    groups: dict[int, list] = {}
    for item in pending:
        supplier_id = item["supplier_id"]
        if not supplier_id:
            issue = f"article « {item['title']} » : fournisseur introuvable"
            report.issues.append(issue)
            _flag_order(order_id, issue)
            continue
        groups.setdefault(int(supplier_id), []).append(item)

    for supplier_id, group in groups.items():
        issue = _check_group(order, supplier_id, group)
        if issue:
            report.issues.append(issue)
            _flag_order(order_id, issue)
            if not dry_run:
                _save_failed_preparation(order_id, supplier_id, group, issue)
            continue
        if dry_run:
            report.prepared += 1
            report.messages.append(
                f"[simulation] fournisseur #{supplier_id}: "
                f"{len(group)} article(s), coût "
                f"{sum(float(i['cost_price'] or 0) * int(i['quantity']) for i in group):.2f} €"
            )
            continue
        created = _create_supplier_order(order, supplier_id, group, report)
        report.prepared += 1 if created else 0
        report.reused += 1 if not created else 0

    if not report.issues:
        db.execute(
            "UPDATE orders SET review_required = 0, review_reason = NULL WHERE id = ?",
            (order_id,))
    return report


def _check_group(order: dict, supplier_id: int, group: list) -> str | None:
    supplier = db.one("SELECT * FROM suppliers WHERE id = ?", (supplier_id,))
    if supplier is None:
        return f"fournisseur #{supplier_id} introuvable"
    if supplier["status"] == "error":
        return f"fournisseur « {supplier['name']} » indisponible"
    for item in group:
        if item["item_state"] != "ready":
            return f"article « {item['title']} » : {item['issue'] or 'non associé'}"
        if not item["supplier_item_id"]:
            return f"article « {item['title']} » : référence fournisseur manquante"
        sp = db.one(
            "SELECT * FROM supplier_products WHERE supplier_id = ? AND external_id = ?",
            (supplier_id, item["supplier_item_id"]),
        )
        if sp is None:
            return f"produit fournisseur introuvable pour « {item['title']} »"
        quantity = int(item["quantity"] or 1)
        if sp["stock"] is not None and int(sp["stock"]) < quantity:
            return (f"stock insuffisant pour « {item['title']} » "
                    f"({sp['stock']} disponible, {quantity} demandé)")
        current = round(float(sp["cost"] or 0) + float(sp["shipping_cost"] or 0), 2)
        recorded = float(item["cost_price"] or 0)
        if recorded and abs(current - recorded) > 0.01:
            return (f"prix fournisseur modifié pour « {item['title']} » "
                    f"({recorded:.2f} € → {current:.2f} €)")
    return None


def _flag_order(order_id: int, issue: str) -> None:
    db.execute(
        """UPDATE orders SET review_required = 1, review_reason = ?,
                  updated_at = datetime('now') WHERE id = ?""",
        (issue[:500], order_id))
    notifications.notify(
        "order_review", "warning", "Commande à vérifier",
        issue,
        entity_type="order", entity_id=order_id,
        dedup_key=f"order_review:{order_id}:{abs(hash(issue)) % 100000}",
        group_key="orders")


def _save_failed_preparation(order_id: int, supplier_id: int,
                             group: list, issue: str) -> None:
    key = f"so:{order_id}:{supplier_id}"
    so_id = db.execute(
        """INSERT OR IGNORE INTO supplier_orders(
               order_id, supplier_id, state, idempotency_key, total_cost, error,
               prepared_at)
           VALUES (?,?, 'draft', ?, ?, ?, datetime('now'))""",
        (order_id, supplier_id, key,
         round(sum(float(i["cost_price"] or 0) * int(i["quantity"]) for i in group), 2),
         issue[:500]),
    )
    if so_id:
        orders.log_supplier_event(so_id, "preparation_failed", issue)


def _create_supplier_order(order: dict, supplier_id: int, group: list,
                           report: PrepareReport) -> bool:
    key = f"so:{order['id']}:{supplier_id}"
    total = round(sum(float(i["cost_price"] or 0) * int(i["quantity"]) for i in group), 2)
    existing = db.one("SELECT * FROM supplier_orders WHERE idempotency_key = ?", (key,))
    created = False
    if existing is None:
        so_id = db.execute(
            """INSERT INTO supplier_orders(
                   order_id, supplier_id, state, idempotency_key, total_cost,
                   currency, prepared_at)
               VALUES (?,?, 'awaiting_validation', ?, ?, ?, datetime('now'))""",
            (order["id"], supplier_id, key, total, order["currency"] or "EUR"),
        )
        created = True
        orders.log_supplier_event(so_id, "prepared",
                                  f"{len(group)} article(s), {total:.2f} €")
    else:
        so_id = existing["id"]
        if existing["state"] in ("cancelled", "failed"):
            db.execute(
                "UPDATE supplier_orders SET state = 'awaiting_validation', "
                "error = NULL, prepared_at = datetime('now'), "
                "updated_at = datetime('now') WHERE id = ?", (so_id,))
            created = True
        orders.log_supplier_event(so_id, "prepare_reused", "préparation existante réutilisée")

    ful_key = f"ful:{order['id']}:{supplier_id}"
    fulfillment = db.one(
        "SELECT * FROM fulfillments WHERE idempotency_key = ?", (ful_key,))
    if fulfillment is None:
        fulfillment_id = db.execute(
            """INSERT INTO fulfillments(
                   order_id, supplier_id, mode, state, idempotency_key,
                   created_at, updated_at)
               VALUES (?,?, 'semi_auto', 'pending', ?, datetime('now'), datetime('now'))""",
            (order["id"], supplier_id, ful_key),
        )
    else:
        fulfillment_id = fulfillment["id"]
    db.execute(
        "UPDATE supplier_orders SET fulfillment_id = ? WHERE id = ?",
        (fulfillment_id, so_id))
    for item in group:
        db.execute(
            """INSERT OR IGNORE INTO fulfillment_items(
                   fulfillment_id, order_item_id, quantity)
               VALUES (?,?,?)""",
            (fulfillment_id, item["id"], int(item["quantity"] or 1)),
        )
    report.messages.append(
        f"fournisseur #{supplier_id}: {len(group)} article(s), {total:.2f} €")
    return created


# --------------------------------------------------------------------------
# Validation humaine
# --------------------------------------------------------------------------
def validate_supplier_order(supplier_order_id: int) -> dict:
    so = db.one("SELECT * FROM supplier_orders WHERE id = ?", (supplier_order_id,))
    if so is None:
        raise ValueError("commande fournisseur inconnue")
    if so["state"] == "approved":
        return dict(so)
    if so["state"] != "awaiting_validation":
        raise ValueError(f"validation impossible depuis l'état « {so['state']} »")
    db.execute(
        """UPDATE supplier_orders SET state = 'approved', error = NULL,
                  updated_at = datetime('now') WHERE id = ?""",
        (supplier_order_id,))
    orders.log_supplier_event(supplier_order_id, "approved",
                              "validation humaine explicite")
    # une fois validée, la commande client attend la commande fournisseur
    db.execute(
        "UPDATE orders SET status = CASE WHEN status = 'pending' THEN 'pending' "
        "ELSE status END WHERE id = ?", (so["order_id"],))
    _history(so["order_id"], "supplier_order_approved", so["state"], "approved",
             f"commande fournisseur #{supplier_order_id}")
    return dict(db.one("SELECT * FROM supplier_orders WHERE id = ?", (supplier_order_id,)))


# --------------------------------------------------------------------------
# Enregistrement de la commande fournisseur (jamais automatique)
# --------------------------------------------------------------------------
def record_supplier_order(supplier_order_id: int, reference: str,
                          amount: float | None = None, *,
                          simulate: bool = True) -> dict:
    so = db.one("SELECT * FROM supplier_orders WHERE id = ?", (supplier_order_id,))
    if so is None:
        raise ValueError("commande fournisseur inconnue")
    reference = (reference or "").strip()
    if not reference:
        raise ValueError("référence fournisseur obligatoire")
    if so["state"] in ("submitted", "confirmed", "shipped", "delivered"):
        return dict(so)  # idempotent : on ne crée pas de seconde commande
    if so["state"] != "approved":
        raise ValueError("la commande fournisseur doit être validée manuellement avant")
    if simulate:
        orders.log_supplier_event(
            supplier_order_id, "simulation",
            f"simulation d'enregistrement référence {reference}",
            {"reference": reference, "amount": amount})
        return {"simulated": True, "state": so["state"],
                "message": "simulation : aucune commande marquée comme passée"}

    db.execute(
        """UPDATE supplier_orders SET state = 'submitted', reference = ?,
                  total_cost = COALESCE(?, total_cost), submitted_at = datetime('now'),
                  updated_at = datetime('now') WHERE id = ?""",
        (reference, amount, supplier_order_id))
    if so["fulfillment_id"]:
        db.execute(
            """UPDATE fulfillments SET state = 'submitted', supplier_order_id = ?,
                      amount_paid = ?, submitted_at = datetime('now'),
                      updated_at = datetime('now') WHERE id = ?""",
            (reference, amount, so["fulfillment_id"]))
    db.execute(
        "UPDATE order_items SET supplier_order_ref = ? WHERE order_id = ? "
        "AND supplier_id = ?", (reference, so["order_id"], so["supplier_id"]))
    orders.log_supplier_event(supplier_order_id, "submitted",
                              f"référence fournisseur {reference}",
                              {"reference": reference, "amount": amount})
    db.execute(
        "UPDATE orders SET status = CASE WHEN status IN ('pending','ordered') "
        "THEN 'ordered' ELSE status END, updated_at = datetime('now') WHERE id = ?",
        (so["order_id"],))
    _history(so["order_id"], "supplier_order_submitted", so["state"], "submitted",
             f"référence {reference}")
    notifications.notify(
        "supplier_order_recorded", "info", "Commande fournisseur enregistrée",
        f"Commande #{so['order_id']} · référence {reference}.",
        entity_type="supplier_order", entity_id=supplier_order_id,
        dedup_key=f"supplier_order_recorded:{supplier_order_id}", group_key="orders")
    return dict(db.one("SELECT * FROM supplier_orders WHERE id = ?", (supplier_order_id,)))


def confirm_supplier_order(supplier_order_id: int) -> dict:
    so = db.one("SELECT * FROM supplier_orders WHERE id = ?", (supplier_order_id,))
    if so is None:
        raise ValueError("commande fournisseur inconnue")
    if so["state"] not in ("submitted", "confirmed"):
        raise ValueError("seule une commande soumise peut être confirmée")
    db.execute(
        "UPDATE supplier_orders SET state = 'confirmed', confirmed_at = datetime('now'), "
        "updated_at = datetime('now') WHERE id = ?", (supplier_order_id,))
    if so["fulfillment_id"]:
        db.execute(
            "UPDATE fulfillments SET state = 'confirmed', confirmed_at = datetime('now'), "
            "updated_at = datetime('now') WHERE id = ?", (so["fulfillment_id"],))
    orders.log_supplier_event(supplier_order_id, "confirmed",
                              "confirmation fournisseur enregistrée")
    return dict(db.one("SELECT * FROM supplier_orders WHERE id = ?", (supplier_order_id,)))


def cancel_supplier_order(supplier_order_id: int, reason: str = "") -> dict:
    so = db.one("SELECT * FROM supplier_orders WHERE id = ?", (supplier_order_id,))
    if so is None:
        raise ValueError("commande fournisseur inconnue")
    if so["state"] in ("submitted", "confirmed", "shipped", "delivered"):
        raise ValueError("commande déjà passée : annulation à faire chez le fournisseur")
    db.execute(
        "UPDATE supplier_orders SET state = 'cancelled', error = ?, "
        "updated_at = datetime('now') WHERE id = ?",
        ((reason or "annulée manuellement")[:300], supplier_order_id))
    orders.log_supplier_event(supplier_order_id, "cancelled", reason)
    return dict(db.one("SELECT * FROM supplier_orders WHERE id = ?", (supplier_order_id,)))


# --------------------------------------------------------------------------
# Tracking -> Shopify
# --------------------------------------------------------------------------
def sync_tracking_to_shopify(fulfillment_id: int, *, transport=None,
                             notify_customer: bool = True) -> TrackingReport:
    ful = db.one(
        """SELECT f.*, o.external_order_id, o.order_number, o.store_id,
                  s.name AS store_name
           FROM fulfillments f JOIN orders o ON o.id = f.order_id
           JOIN stores s ON s.id = o.store_id
           WHERE f.id = ?""",
        (fulfillment_id,))
    if ful is None:
        raise ValueError("expédition inconnue")
    if ful["shopify_fulfillment_id"]:
        return TrackingReport(True, True, "déjà synchronisé", ful["shopify_fulfillment_id"])
    if not ful["tracking_no"]:
        return TrackingReport(False, False, "aucun numéro de suivi enregistré")
    if ful["state"] in ("cancelled", "failed"):
        return TrackingReport(False, False, "expédition annulée ou en échec")

    from .sync import build_connector

    try:
        store, connector = build_connector(ful["store_id"], transport)
        result = connector.create_fulfillment(
            str(ful["external_order_id"]), ful["tracking_no"],
            ful["carrier"] or "", notify_customer=notify_customer)
    except ConnectorAuthError as exc:
        _sync_failure(ful, str(exc), critical=True)
        return TrackingReport(False, False, str(exc))
    except ConnectorUncertain as exc:
        _sync_uncertain(ful, exc)
        return TrackingReport(False, False, str(exc))
    except ConnectorConflict as exc:
        _sync_failure(ful, str(exc), critical=False)
        return TrackingReport(False, False, str(exc))
    except (ConnectorError, NotSupported, ValueError) as exc:
        _sync_failure(ful, str(exc), critical=False)
        return TrackingReport(False, False, str(exc))

    shopify_id = str((result or {}).get("id") or "")
    db.execute(
        """UPDATE fulfillments SET shopify_fulfillment_id = ?,
                  tracking_synced_at = datetime('now'), state = 'confirmed',
                  last_error = NULL, updated_at = datetime('now') WHERE id = ?""",
        (shopify_id or "sent", fulfillment_id))
    db.execute(
        "UPDATE orders SET status = 'shipped', fulfillment_status = 'fulfilled', "
        "updated_at = datetime('now') WHERE id = ?", (ful["order_id"],))
    db.execute(
        """INSERT INTO tracking_events(order_id, carrier, tracking_no, status, location)
           VALUES (?,?,?, 'info_received', NULL)""",
        (ful["order_id"], ful["carrier"], ful["tracking_no"]))
    _history(ful["order_id"], "tracking_synced", None, ful["tracking_no"],
             f"Shopify fulfillment {shopify_id or '(envoyé)'}")
    notifications.notify(
        "tracking_synced", "info", "Suivi synchronisé",
        f"Commande {ful['order_number'] or ful['order_id']} : suivi "
        f"{ful['tracking_no']} envoyé à {ful['store_name']}.",
        entity_type="order", entity_id=ful["order_id"],
        dedup_key=f"tracking_synced:{fulfillment_id}", group_key="orders")
    return TrackingReport(True, False, "suivi synchronisé", shopify_id or "sent")


def _sync_failure(ful, message: str, critical: bool) -> None:
    db.execute(
        "UPDATE fulfillments SET last_error = ?, updated_at = datetime('now') WHERE id = ?",
        (message[:500], ful["id"]))
    log_error("fulfillment", f"sync tracking expédition #{ful['id']}: {message}",
              code="TRACKING_SYNC", severity="critical" if critical else "error",
              context={"fulfillment_id": ful["id"], "order_id": ful["order_id"]})
    if critical:
        db.execute("UPDATE stores SET status = 'expired', last_error = ? WHERE id = ?",
                   (message[:300], ful["store_id"]))
    notifications.notify(
        "tracking_sync_error", "critical" if critical else "warning",
        "Échec de synchronisation du suivi",
        f"Commande {ful['order_number'] or ful['order_id']} : {message}",
        entity_type="fulfillment", entity_id=ful["id"],
        dedup_key=f"tracking_sync_error:{ful['id']}", group_key="orders")


def _sync_uncertain(ful, exc: Exception) -> None:
    """Résultat ambigu : la commande passe en vérification, aucun retry aveugle."""
    message = str(exc)[:500]
    db.execute(
        "UPDATE fulfillments SET last_error = ?, updated_at = datetime('now') WHERE id = ?",
        (message, ful["id"]))
    db.execute(
        """UPDATE orders SET review_required = 1, review_reason = ?,
                  updated_at = datetime('now') WHERE id = ?""",
        (f"expédition au résultat incertain : {message}"[:500], ful["order_id"]))
    _history(ful["order_id"], "tracking_uncertain", None, ful["tracking_no"],
             message)
    log_error("fulfillment",
              f"sync tracking incertain expédition #{ful['id']}: {message}",
              code="TRACKING_UNCERTAIN", severity="warning",
              context={"fulfillment_id": ful["id"], "order_id": ful["order_id"]})
    notifications.notify(
        "tracking_uncertain", "warning",
        "Expédition au résultat incertain",
        f"Commande {ful['order_number'] or ful['order_id']} : {message}. "
        "Vérifiez dans Shopify avant de réessayer.",
        entity_type="fulfillment", entity_id=ful["id"],
        dedup_key=f"tracking_uncertain:{ful['id']}", group_key="orders")


def _history(order_id: int, field_name: str, old, new, reason: str) -> None:
    db.execute(
        """INSERT INTO order_status_history(order_id, field, old_value, new_value, reason)
           VALUES (?,?,?,?,?)""",
        (order_id, field_name, None if old is None else str(old),
         None if new is None else str(new), reason))


def list_supplier_orders(state: str | None = None, limit: int = 200) -> list:
    where = ""
    params: list = []
    if state:
        where = " WHERE so.state = ?"
        params.append(state)
    params.append(limit)
    return db.query(
        f"""SELECT so.*, s.name AS supplier_name, o.order_number, o.status AS order_status
            FROM supplier_orders so
            JOIN suppliers s ON s.id = so.supplier_id
            JOIN orders o ON o.id = so.order_id
            {where} ORDER BY so.id DESC LIMIT ?""",
        tuple(params))
