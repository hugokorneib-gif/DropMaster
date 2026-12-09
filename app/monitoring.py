"""Surveillance fournisseur : prix, stocks, ruptures, retours en stock.

Règle d'or : une lecture manquante ou en erreur n'est JAMAIS interprétée comme
une rupture de stock ou un prix nul. Seules les valeurs réellement lues sont
appliquées ; le reste est signalé comme « non vérifié ».
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from . import db, notifications
from .connectors import get_supplier_connector
from .errors import log_error
from .pricing import resolve_price

DEFAULT_INTERVAL_MINUTES = 240


@dataclass
class Observation:
    external_id: str
    cost: float | None = None
    shipping: float | None = None
    stock: int | None = None
    available: bool | None = None
    error: str | None = None

    @classmethod
    def from_dict(cls, data: dict) -> "Observation":
        return cls(
            external_id=str(data.get("external_id") or ""),
            cost=_as_float(data.get("cost")),
            shipping=_as_float(data.get("shipping")),
            stock=_as_int(data.get("stock")),
            available=data.get("available"),
            error=data.get("error"),
        )


@dataclass
class CheckReport:
    supplier_id: int
    ok: bool = True
    dry_run: bool = False
    checked: int = 0
    price_changes: int = 0
    stock_changes: int = 0
    blocked: int = 0
    failed_rows: int = 0
    unreachable: str = ""
    skipped_no_source: bool = False
    result_status: str | None = None
    messages: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "supplier_id": self.supplier_id,
            "ok": self.ok,
            "dry_run": self.dry_run,
            "checked": self.checked,
            "price_changes": self.price_changes,
            "stock_changes": self.stock_changes,
            "blocked": self.blocked,
            "failed_rows": self.failed_rows,
            "unreachable": self.unreachable,
            "skipped_no_source": self.skipped_no_source,
            "result_status": self.result_status,
            "messages": self.messages[:20],
        }


def _as_float(value) -> float | None:
    if value is None or str(value).strip() == "":
        return None
    try:
        return float(str(value).replace(",", "."))
    except ValueError:
        return None


def _as_int(value) -> int | None:
    number = _as_float(value)
    return int(number) if number is not None else None


# --------------------------------------------------------------------------
# Réglages par fournisseur
# --------------------------------------------------------------------------

def get_settings(supplier_id: int) -> dict:
    row = db.one("SELECT * FROM supplier_monitor_settings WHERE supplier_id = ?",
                 (supplier_id,))
    if row is None:
        db.execute(
            """INSERT OR IGNORE INTO supplier_monitor_settings(supplier_id)
               VALUES (?)""",
            (supplier_id,),
        )
        row = db.one("SELECT * FROM supplier_monitor_settings WHERE supplier_id = ?",
                     (supplier_id,))
    return dict(row)


def save_settings(supplier_id: int, data: dict) -> None:
    db.execute(
        """UPDATE supplier_monitor_settings
           SET enabled = ?, interval_minutes = ?, price_enabled = ?, stock_enabled = ?,
               price_alert_pct = ?, low_stock_threshold = ?, updated_at = datetime('now')
           WHERE supplier_id = ?""",
        (1 if data.get("enabled") else 0,
         max(5, int(data.get("interval_minutes") or DEFAULT_INTERVAL_MINUTES)),
         1 if data.get("price_enabled") else 0,
         1 if data.get("stock_enabled") else 0,
         max(0.0, float(data.get("price_alert_pct") or 0)),
         max(0, int(data.get("low_stock_threshold") or 0)),
         supplier_id),
    )


def suppliers_due() -> list[dict]:
    rows = db.query(
        """SELECT s.*, COALESCE(ms.enabled, 1) AS monitor_enabled,
                  COALESCE(ms.interval_minutes, ?) AS interval_minutes,
                  ms.last_run_at
           FROM suppliers s
           LEFT JOIN supplier_monitor_settings ms ON ms.supplier_id = s.id
           WHERE COALESCE(ms.enabled, 1) = 1""",
        (DEFAULT_INTERVAL_MINUTES,),
    )
    due = []
    for row in rows:
        if row["connector_type"] == "csv":
            snapshot = db.DATA_DIR / "supplier_snapshots" / f"{row['id']}.csv"
            if not snapshot.is_file():
                continue
        interval = int(row["interval_minutes"] or DEFAULT_INTERVAL_MINUTES)
        if _minutes_since(row["last_run_at"]) >= interval:
            due.append(dict(row))
    return due


def _minutes_since(timestamp: str | None) -> float:
    if not timestamp:
        return 10**9
    row = db.one("SELECT (julianday('now') - julianday(?)) * 1440.0 AS m", (timestamp,))
    return float(row["m"]) if row and row["m"] is not None else 10**9


# --------------------------------------------------------------------------
# Passe de contrôle
# --------------------------------------------------------------------------

def check_supplier(
    supplier_id: int,
    observations: list[dict] | None = None,
    *,
    dry_run: bool = False,
) -> CheckReport:
    """Contrôle un fournisseur.

    `observations` permet d'injecter des valeurs lues (tests, import manuel).
    Sans elles, on interroge le connecteur et toute exception est traitée comme
    « fournisseur indisponible » : aucun prix ni stock n'est modifié.
    """
    supplier = db.one("SELECT * FROM suppliers WHERE id = ?", (supplier_id,))
    if supplier is None:
        raise ValueError("fournisseur inconnu")

    settings = get_settings(supplier_id)
    report = CheckReport(supplier_id=supplier_id, dry_run=dry_run)
    products = db.query(
        "SELECT * FROM supplier_products WHERE supplier_id = ? ORDER BY id",
        (supplier_id,),
    )
    if not products:
        report.ok = True
        report.messages.append("aucun produit fournisseur à contrôler")
        _log_pass(supplier_id, report, dry_run)
        return report

    if observations is None:
        observations = _fetch_observations(dict(supplier), products, report)
        if observations is None:
            if report.skipped_no_source:
                report.ok = True
                report.result_status = "skipped_no_source"
                _log_pass(supplier_id, report, dry_run)
                return report
            _mark_unreachable(supplier_id, report.unreachable, dry_run)
            report.ok = False
            _log_pass(supplier_id, report, dry_run)
            return report

    by_id = {}
    for item in observations:
        observation = item if isinstance(item, Observation) else Observation.from_dict(item)
        if observation.external_id:
            by_id[observation.external_id] = observation

    for sp in products:
        observation = by_id.get(sp["external_id"])
        if observation is None:
            report.messages.append(f"{sp['external_id']}: aucune donnée lue")
            continue
        if observation.error:
            report.failed_rows += 1
            report.messages.append(f"{sp['external_id']}: {observation.error}")
            log_error("monitoring", f"{sp['external_id']}: {observation.error}",
                      code="SUPPLIER_ROW", context={"supplier_id": supplier_id})
            continue

        has_price = observation.cost is not None
        has_stock = observation.stock is not None or observation.available is False
        if not has_price and not has_stock:
            report.messages.append(f"{sp['external_id']}: prix et stock non lus")
            continue

        report.checked += 1
        if settings["price_enabled"] and has_price:
            _apply_price(sp, observation, settings, report, dry_run)
        if settings["stock_enabled"] and has_stock:
            _apply_stock(sp, observation, settings, report, dry_run)

        if not dry_run:
            db.execute(
                "UPDATE supplier_products SET last_checked_at = datetime('now') WHERE id = ?",
                (sp["id"],),
            )

    if not dry_run:
        db.execute(
            """UPDATE supplier_monitor_settings
               SET last_run_at = datetime('now') WHERE supplier_id = ?""",
            (supplier_id,),
        )
        db.execute(
            """UPDATE suppliers SET last_checked_at = datetime('now'), last_error = NULL,
                      status = 'available' WHERE id = ?""",
            (supplier_id,),
        )
        _log_pass(supplier_id, report, dry_run)
    return report


def _fetch_observations(supplier: dict, products: list,
                        report: CheckReport) -> list[dict] | None:
    from .connectors.supplier_base import SupplierNotSupported

    try:
        credentials = _credentials(supplier["id"])
        connector = get_supplier_connector(supplier, credentials)
        ids = [row["external_id"] for row in products]
        return connector.check_price_stock(ids)
    except SupplierNotSupported as exc:
        report.skipped_no_source = True
        report.unreachable = str(exc)
        report.messages.append(str(exc))
        return None
    except Exception as exc:
        report.unreachable = f"{type(exc).__name__}: {exc}"
        return None


def _credentials(supplier_id: int) -> dict:
    from .security import decrypt

    row = db.one("SELECT secret_enc FROM supplier_credentials WHERE supplier_id = ?",
                 (supplier_id,))
    return {"api_key": decrypt(row["secret_enc"])} if row else {}


def _mark_unreachable(supplier_id: int, reason: str, dry_run: bool) -> None:
    if dry_run:
        return
    db.execute(
        "UPDATE suppliers SET status = 'error', last_error = ? WHERE id = ?",
        (reason[:300], supplier_id),
    )
    db.execute(
        """INSERT INTO sync_logs(supplier_id, operation, state, message, payload)
           VALUES (?, 'supplier_check', 'error', ?, ?)""",
        (supplier_id, reason[:500], json.dumps({"reason": reason}, ensure_ascii=False)),
    )
    log_error("monitoring", f"fournisseur #{supplier_id} indisponible: {reason}",
              code="SUPPLIER_UNREACHABLE", context={"supplier_id": supplier_id})
    notifications.notify(
        "supplier_unreachable", "warning",
        "Fournisseur inaccessible",
        f"Fournisseur #{supplier_id} : {reason}. Prix et stocks inchangés.",
        entity_type="supplier", entity_id=supplier_id,
        dedup_key=f"supplier_unreachable:{supplier_id}",
        group_key="supplier",
    )


def _log_pass(supplier_id: int, report: CheckReport, dry_run: bool) -> None:
    if dry_run:
        return
    state = "ok" if report.ok and report.failed_rows == 0 else (
        "partial" if report.ok else "error"
    )
    db.execute(
        """INSERT INTO sync_logs(supplier_id, operation, state, items_count, message, payload)
           VALUES (?, 'supplier_check', ?, ?, ?, ?)""",
        (supplier_id, state, report.checked,
         f"{report.price_changes} variation(s) prix, {report.stock_changes} stock, "
         f"{report.blocked} bloquée(s)",
         json.dumps(report.as_dict(), ensure_ascii=False)),
    )


def _variant_for(product_id: int, external_id: str):
    return db.one(
        """SELECT * FROM product_variants
           WHERE product_id = ?
           ORDER BY CASE WHEN supplier_variant_id = ? THEN 0 ELSE 1 END, id
           LIMIT 1""",
        (product_id, external_id),
    )


def _apply_price(sp, observation: Observation, settings: dict,
                 report: CheckReport, dry_run: bool) -> None:
    old_total = round(float(sp["cost"] or 0) + float(sp["shipping_cost"] or 0), 2)
    new_total = round(float(observation.cost)
                      + (float(observation.shipping)
                         if observation.shipping is not None
                         else float(sp["shipping_cost"] or 0)), 2)
    if abs(new_total - old_total) < 0.005:
        return

    delta_pct = ((new_total - old_total) / old_total * 100) if old_total else 0.0
    if not dry_run:
        from . import automation
        automation.handle_event("supplier_price", {
            "supplier_id": sp["supplier_id"],
            "supplier_product_id": sp["id"],
            "entity_type": "supplier_product",
            "entity_id": sp["id"],
            "delta_pct": delta_pct,
            "old_total": old_total,
            "new_total": new_total,
            "dedup": f"{sp['id']}:{round(delta_pct, 1)}",
        })
    report.price_changes += 1
    report.messages.append(
        f"{sp['external_id']}: {old_total:.2f} € → {new_total:.2f} €"
    )
    if not dry_run:
        db.execute(
            """UPDATE supplier_products SET cost = ?, shipping_cost = ? WHERE id = ?""",
            (observation.cost,
             observation.shipping if observation.shipping is not None
             else sp["shipping_cost"],
             sp["id"]),
        )

    linked = db.query("SELECT * FROM products WHERE source_product_id = ?", (sp["id"],))
    for product in linked:
        old_cost = float(product["cost_snapshot"] or old_total)
        if not dry_run:
            db.execute(
                "UPDATE products SET cost_snapshot = ?, updated_at = datetime('now') WHERE id = ?",
                (new_total, product["id"]),
            )
            db.execute(
                """INSERT INTO price_history(product_id, source, old_cost, new_cost,
                                             delta_pct, reason)
                   VALUES (?, 'supplier', ?, ?, ?, 'surveillance fournisseur')""",
                (product["id"], old_cost, new_total, round(delta_pct, 2)),
            )

        try:
            breakdown, rule = resolve_price(
                new_total, supplier_id=sp["supplier_id"], product_id=product["id"]
            )
        except Exception as exc:
            report.blocked += 1
            log_error("pricing", f"produit #{product['id']}: {exc}", code="NO_RULE")
            continue

        variant = _variant_for(product["id"], sp["external_id"])
        old_price = float(variant["price"]) if variant and variant["price"] else None

        if breakdown.blocked:
            report.blocked += 1
            notifications.notify(
                "negative_margin", "critical",
                "Prix déficitaire bloqué",
                f"{product['title']} : coût {new_total:.2f} €, prix cible "
                f"{breakdown.price:.2f} € — {breakdown.block_reason}. Ancien prix conservé.",
                entity_type="product", entity_id=product["id"],
                dedup_key=f"negative_margin:{product['id']}",
                group_key="margin",
            )
            continue

        if not dry_run and variant:
            db.execute(
                "UPDATE product_variants SET cost = ?, price = ? WHERE id = ?",
                (new_total, breakdown.price, variant["id"]),
            )
            db.execute(
                """UPDATE products SET target_price = ?, updated_at = datetime('now')
                   WHERE id = ?""",
                (breakdown.price, product["id"]),
            )
            db.execute(
                """INSERT INTO price_history(product_id, variant_id, source,
                                             old_price, new_price, delta_pct, reason)
                   VALUES (?, ?, 'supplier', ?, ?, ?, 'recalcul après hausse/baisse')""",
                (product["id"], variant["id"], old_price, breakdown.price,
                 round(((breakdown.price - old_price) / old_price * 100)
                       if old_price else 0, 2)),
            )

        direction = "price_up" if delta_pct > 0 else "price_down"
        if abs(delta_pct) >= float(settings["price_alert_pct"] or 0):
            notifications.notify(
                direction,
                "warning" if delta_pct > 0 else "info",
                "Hausse importante du prix" if delta_pct > 0 else "Baisse du prix",
                f"{product['title']} : coût livré {old_total:.2f} € → {new_total:.2f} € "
                f"({delta_pct:+.1f} %). Nouveau prix de vente : "
                f"{breakdown.price:.2f} €.",
                entity_type="product", entity_id=product["id"],
                dedup_key=f"{direction}:{product['id']}",
                group_key="supplier_price",
            )


def _apply_stock(sp, observation: Observation, settings: dict,
                 report: CheckReport, dry_run: bool) -> None:
    old_stock = sp["stock"]
    if observation.available is False:
        new_stock = 0
    else:
        new_stock = observation.stock
    if new_stock is None:
        return
    if old_stock is not None and int(old_stock) == int(new_stock):
        return

    report.stock_changes += 1
    threshold = int(settings["low_stock_threshold"] or 0)
    if new_stock <= 0:
        state = "out_of_stock"
    elif old_stock == 0:
        state = "back_in_stock"
    elif threshold and new_stock <= threshold:
        state = "low_stock"
    else:
        state = "in_stock"

    report.messages.append(f"{sp['external_id']}: stock {old_stock} → {new_stock} ({state})")
    if dry_run:
        return

    db.execute("UPDATE supplier_products SET stock = ? WHERE id = ?",
               (new_stock, sp["id"]))
    linked = db.query("SELECT * FROM products WHERE source_product_id = ?", (sp["id"],))
    for product in linked:
        variant = _variant_for(product["id"], sp["external_id"])
        db.execute(
            "UPDATE product_variants SET stock = ? WHERE product_id = ?",
            (max(0, int(new_stock)), product["id"]),
        )
        db.execute(
            """INSERT INTO stock_history(product_id, variant_id, old_stock, new_stock, state)
               VALUES (?, ?, ?, ?, ?)""",
            (product["id"], variant["id"] if variant else None,
             old_stock, new_stock, state),
        )
        if state == "out_of_stock":
            notifications.notify(
                "out_of_stock", "critical",
                "Rupture de stock",
                f"{product['title']} · {_supplier_name(sp['supplier_id'])}. "
                "Le produit doit être mis en pause ou réapprovisionné.",
                entity_type="product", entity_id=product["id"],
                dedup_key=f"out_of_stock:{product['id']}",
                group_key="stock",
            )
        elif state == "back_in_stock":
            notifications.notify(
                "back_in_stock", "info",
                "Retour en stock",
                f"{product['title']} est de nouveau disponible ({new_stock} unités).",
                entity_type="product", entity_id=product["id"],
                dedup_key=f"back_in_stock:{product['id']}",
                group_key="stock",
            )
        elif state == "low_stock":
            notifications.notify(
                "low_stock", "warning",
                "Stock faible",
                f"{product['title']} : {new_stock} unités restantes "
                f"(seuil {threshold}).",
                entity_type="product", entity_id=product["id"],
                dedup_key=f"low_stock:{product['id']}",
                group_key="stock",
            )


def _supplier_name(supplier_id: int) -> str:
    row = db.one("SELECT name FROM suppliers WHERE id = ?", (supplier_id,))
    return row["name"] if row else f"fournisseur #{supplier_id}"
