"""Synchronisation boutique : comparaison local/remote, push sécurisé.

Trois opérations strictement séparées :
  - pull_store        : lire la boutique et calculer les écarts (drift)
  - push_store        : envoyer prix/stock locaux, avec garde-fous de marge
  - repair_connection : tester/réparer une connexion (jeton expiré)
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from . import db, notifications
from .connectors import get_store_connector
from .connectors.store_base import (
    ConnectionResult, ConnectorAuthError, ConnectorError, NotSupported,
)
from .errors import log_error
from .pricing import margin_at_price, resolve_price

DEFAULT_INTERVAL_MINUTES = 30


@dataclass
class SyncReport:
    store_id: int
    ok: bool = True
    simulation: bool = False
    pulled: int = 0
    drifted: int = 0
    manual: int = 0
    missing: int = 0
    pushed: int = 0
    blocked: int = 0
    errors: int = 0
    messages: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return self.__dict__.copy()


# --------------------------------------------------------------------------
# Réglages et connexion
# --------------------------------------------------------------------------

def get_settings(store_id: int) -> dict:
    row = db.one("SELECT * FROM store_sync_settings WHERE store_id = ?", (store_id,))
    if row is None:
        db.execute("INSERT OR IGNORE INTO store_sync_settings(store_id) VALUES (?)",
                   (store_id,))
        row = db.one("SELECT * FROM store_sync_settings WHERE store_id = ?", (store_id,))
    return dict(row)


def save_settings(store_id: int, data: dict) -> None:
    db.execute(
        """UPDATE store_sync_settings
           SET enabled=?, pull_enabled=?, push_prices=?, push_stock=?,
               auto_apply=?, allow_manual_overwrite=?, interval_minutes=?,
               simulation=?, updated_at=datetime('now')
           WHERE store_id=?""",
        (1 if data.get("enabled") else 0,
         1 if data.get("pull_enabled") else 0,
         1 if data.get("push_prices") else 0,
         1 if data.get("push_stock") else 0,
         1 if data.get("auto_apply") else 0,
         1 if data.get("allow_manual_overwrite") else 0,
         max(5, int(data.get("interval_minutes") or DEFAULT_INTERVAL_MINUTES)),
         1 if data.get("simulation") else 0,
         store_id),
    )


def stores_due() -> list[dict]:
    rows = db.query(
        """SELECT s.*, COALESCE(ss.enabled, 1) AS sync_enabled,
                  COALESCE(ss.interval_minutes, ?) AS interval_minutes,
                  ss.last_run_at
           FROM stores s
           LEFT JOIN store_sync_settings ss ON ss.store_id = s.id
           WHERE COALESCE(ss.enabled, 1) = 1 AND s.channel = 'shopify'""",
        (DEFAULT_INTERVAL_MINUTES,),
    )
    due = []
    for row in rows:
        if _minutes_since(row["last_run_at"]) >= int(row["interval_minutes"] or 30):
            due.append(dict(row))
    return due


def _minutes_since(timestamp: str | None) -> float:
    if not timestamp:
        return 10**9
    row = db.one("SELECT (julianday('now') - julianday(?)) * 1440.0 AS m", (timestamp,))
    return float(row["m"]) if row and row["m"] is not None else 10**9


def build_connector(store_id: int, transport=None):
    from .security import decrypt

    store = db.one("SELECT * FROM stores WHERE id = ?", (store_id,))
    if store is None:
        raise ValueError("boutique inconnue")
    credentials = {}
    for row in db.query("SELECT * FROM store_credentials WHERE store_id = ?", (store_id,)):
        credentials[row["kind"]] = decrypt(row["secret_enc"])
    if "oauth_token" in credentials:
        credentials.setdefault("api_token", credentials["oauth_token"])
    connector = get_store_connector(dict(store), credentials)
    if transport is not None:
        connector.transport = transport
    return dict(store), connector


def repair_connection(store_id: int, transport=None) -> ConnectionResult:
    """Boucle 3 : tester/réparer une connexion après erreur d'authentification."""
    store, connector = build_connector(store_id, transport)
    try:
        result = connector.test_connection()
    except Exception as exc:
        result = ConnectionResult(False, "error", f"{type(exc).__name__}: {exc}")

    status = "connected" if result.ok else (
        "expired" if result.status == "expired" else "error"
    )
    db.execute(
        "UPDATE stores SET status = ?, last_error = ? WHERE id = ?",
        (status, None if result.ok else result.message[:300], store_id),
    )
    db.execute(
        """INSERT INTO sync_logs(store_id, operation, state, message, payload)
           VALUES (?, 'repair_connection', ?, ?, ?)""",
        (store_id, "ok" if result.ok else "error", result.message[:500],
         json.dumps(result.as_dict(), ensure_ascii=False, default=str)),
    )
    if result.ok:
        notifications.notify(
            "connection_repaired", "info", "Connexion réparée",
            f"{store['name']} : connexion rétablie.",
            entity_type="store", entity_id=store_id,
            dedup_key=f"connection_repaired:{store_id}",
            group_key="sync",
        )
    else:
        severity = "critical" if status == "expired" else "warning"
        title = ("Jeton expiré" if status == "expired"
                 else "Connexion boutique en échec")
        notifications.notify(
            "connection_error", severity, title,
            f"{store['name']} : {result.message}",
            entity_type="store", entity_id=store_id,
            dedup_key=f"connection_error:{store_id}:{status}",
            group_key="sync",
        )
    return result


# --------------------------------------------------------------------------
# Pull : lecture boutique et calcul des écarts
# --------------------------------------------------------------------------

def _local_listings(store_id: int) -> list:
    return db.query(
        """SELECT l.*, p.title, p.cost_snapshot,
                  (SELECT v.price FROM product_variants v WHERE v.product_id = p.id
                    ORDER BY v.id LIMIT 1) AS local_price,
                  (SELECT v.stock FROM product_variants v WHERE v.product_id = p.id
                    ORDER BY v.id LIMIT 1) AS local_stock,
                  (SELECT v.id FROM product_variants v WHERE v.product_id = p.id
                    ORDER BY v.id LIMIT 1) AS local_variant_id
           FROM listings l JOIN products p ON p.id = l.product_id
           WHERE l.store_id = ? ORDER BY l.id""",
        (store_id,),
    )


def _variant_map(listing) -> dict:
    try:
        return json.loads(listing["external_variant_map"] or "{}")
    except ValueError:
        return {}


def _remote_variant(listing, remote: dict) -> dict | None:
    variants = remote.get("variants") or []
    if not variants:
        return None
    mapping = _variant_map(listing)
    wanted = mapping.get(str(listing["local_variant_id"]))
    if wanted:
        for variant in variants:
            if str(variant.get("id")) == str(wanted):
                return variant
    return variants[0]


def pull_store(store_id: int, *, dry_run: bool = False, transport=None) -> SyncReport:
    report = SyncReport(store_id=store_id, simulation=dry_run)
    store, connector = build_connector(store_id, transport)
    settings = get_settings(store_id)
    try:
        remote_products = connector.fetch_listings()
    except ConnectorAuthError as exc:
        _handle_auth_error(store["id"], store["name"], exc, dry_run)
        report.ok = False
        report.errors += 1
        report.messages.append(str(exc))
        return report
    except (ConnectorError, NotSupported) as exc:
        _log_sync(store_id, "pull_store", "error", 0, str(exc), report)
        notifications.notify(
            "sync_error", "warning", "Synchronisation en échec",
            f"{store['name']} : {exc}",
            entity_type="store", entity_id=store_id,
            dedup_key=f"sync_error:{store_id}",
            group_key="sync",
        )
        report.ok = False
        report.errors += 1
        report.messages.append(str(exc))
        return report

    index = {str(p.get("id")): p for p in remote_products}
    listings = _local_listings(store_id)
    seen_ids = set()

    for listing in listings:
        remote = index.get(str(listing["external_listing_id"]))
        drift: dict = {}
        if remote is None:
            drift["missing"] = True
            report.missing += 1
            report.messages.append(f"{listing['title']}: annonce absente de la boutique")
            notifications.notify(
                "sync_missing", "warning", "Annonce désynchronisée",
                f"{listing['title']} n'existe plus sur {store['name']}.",
                entity_type="listing", entity_id=listing["id"],
                dedup_key=f"sync_missing:{listing['id']}",
                group_key="sync",
            )
        else:
            seen_ids.add(str(remote.get("id")))
            variant = _remote_variant(listing, remote)
            if variant:
                remote_price = float(variant.get("price") or 0)
                remote_stock = int(variant.get("stock") or 0)
                published = listing["published_price"]
                if (published is not None
                        and abs(remote_price - float(published)) > 0.005
                        and not listing["manual_override"]):
                    drift["manual_change"] = {"published": float(published),
                                              "remote": remote_price}
                    report.manual += 1
                    notifications.notify(
                        "sync_manual_change", "warning",
                        "Modification manuelle détectée",
                        f"{listing['title']} : prix modifié dans {store['name']} "
                        f"({published:.2f} € → {remote_price:.2f} €). "
                        "Aucun écrasement sans autorisation.",
                        entity_type="listing", entity_id=listing["id"],
                        dedup_key=f"sync_manual_change:{listing['id']}",
                        group_key="sync",
                    )
                    if not dry_run:
                        db.execute(
                            """INSERT INTO price_history(product_id, source,
                                                         old_price, new_price, reason)
                               VALUES (?, 'store', ?, ?, 'modification boutique')""",
                            (listing["product_id"], float(published), remote_price),
                        )
                local_price = float(listing["local_price"] or 0)
                local_stock = int(listing["local_stock"] or 0)
                if abs(remote_price - local_price) > 0.005:
                    drift["price"] = {"local": local_price, "remote": remote_price}
                if remote_stock != local_stock:
                    drift["stock"] = {"local": local_stock, "remote": remote_stock}
                if not dry_run:
                    db.execute(
                        """UPDATE listings
                           SET remote_price = ?, remote_stock = ?, drift = ?,
                               last_sync_at = datetime('now'),
                               manual_override = CASE WHEN ? THEN 1 ELSE manual_override END
                           WHERE id = ?""",
                        (remote_price, remote_stock, json.dumps(drift, ensure_ascii=False),
                         1 if "manual_change" in drift else 0, listing["id"]),
                    )
            if drift:
                report.drifted += 1
        if not variant_present(remote) and not dry_run:
            db.execute(
                "UPDATE listings SET drift = ?, last_sync_at = datetime('now') WHERE id = ?",
                (json.dumps(drift, ensure_ascii=False), listing["id"]),
            )
        report.pulled += 1

    # annonces présentes en boutique mais non liées localement
    unlinked = [p for pid, p in index.items() if pid not in seen_ids]
    if unlinked:
        report.messages.append(f"{len(unlinked)} annonce(s) non liée(s) détectée(s)")
        notifications.notify(
            "sync_unlinked", "info", "Annonces non suivies",
            f"{len(unlinked)} produit(s) de {store['name']} ne sont liés à aucune fiche locale.",
            entity_type="store", entity_id=store_id,
            dedup_key=f"sync_unlinked:{store_id}:{len(unlinked)}",
            group_key="sync",
        )

    if not dry_run:
        db.execute("UPDATE stores SET last_sync_at = datetime('now') WHERE id = ?",
                   (store_id,))
        db.execute("UPDATE store_sync_settings SET last_run_at = datetime('now') "
                   "WHERE store_id = ?", (store_id,))
        _log_sync(store_id, "pull_store",
                  "ok" if report.errors == 0 else "partial",
                  report.pulled, f"{report.drifted} écart(s), {report.manual} manuel(le)",
                  report)
    return report


def variant_present(remote: dict | None) -> bool:
    return bool(remote and (remote.get("variants") or []))


# --------------------------------------------------------------------------
# Push : envoi sécurisé des prix/stocks
# --------------------------------------------------------------------------

def push_store(
    store_id: int,
    *,
    dry_run: bool | None = None,
    transport=None,
    only_listing_ids: list[int] | None = None,
) -> SyncReport:
    store, connector = build_connector(store_id, transport)
    settings = get_settings(store_id)
    simulation = bool(settings["simulation"]) if dry_run is None else bool(dry_run)
    report = SyncReport(store_id=store_id, simulation=simulation)

    if not settings["auto_apply"] and not simulation:
        report.ok = False
        report.messages.append("application automatique désactivée pour cette boutique")
        return report

    listings = _local_listings(store_id)
    if only_listing_ids:
        listings = [l for l in listings if l["id"] in set(only_listing_ids)]

    for listing in listings:
        drift = _drift(listing)
        if not drift or drift.get("missing"):
            continue
        if listing["manual_override"] and not settings["allow_manual_overwrite"]:
            report.messages.append(
                f"{listing['title']}: modification manuelle, écrasement refusé"
            )
            notifications.notify(
                "sync_skipped_manual", "info", "Écrasement refusé",
                f"{listing['title']} : prix modifié manuellement dans la boutique. "
                "Activez « écraser les modifications manuelles » pour synchroniser.",
                entity_type="listing", entity_id=listing["id"],
                dedup_key=f"sync_skipped_manual:{listing['id']}",
                group_key="sync",
            )
            continue

        remote_variant = _variant_for_listing(connector, listing)
        if remote_variant is None:
            report.errors += 1
            report.messages.append(f"{listing['title']}: variante distante introuvable")
            continue

        if settings["push_prices"] and "price" in drift:
            _push_price(store, connector, listing, drift, settings, report, simulation)
        if settings["push_stock"] and "stock" in drift:
            _push_stock(store, connector, listing, drift, report, simulation)

    if report.pushed and not simulation:
        notifications.notify(
            "sync_done", "info", "Synchronisation terminée",
            f"{store['name']} : {report.pushed} champ(s) mis à jour, "
            f"{report.blocked} bloqué(s).",
            entity_type="store", entity_id=store_id,
            dedup_key=f"sync_done:{store_id}:{_today()}",
            group_key="sync",
        )
    if not simulation:
        _log_sync(store_id, "push_store",
                  "ok" if report.errors == 0 else "partial",
                  report.pushed,
                  f"{report.pushed} envoyé(s), {report.blocked} bloqué(s), "
                  f"{report.errors} erreur(s)", report)
    return report


def _drift(listing) -> dict:
    try:
        return json.loads(listing["drift"] or "{}")
    except ValueError:
        return {}


def _today() -> str:
    row = db.one("SELECT date('now') AS d")
    return row["d"] if row else ""


def _variant_for_listing(connector, listing) -> dict | None:
    try:
        for remote in connector.fetch_listings():
            if str(remote.get("id")) == str(listing["external_listing_id"]):
                return _remote_variant(listing, remote)
    except ConnectorError as exc:
        log_error("sync", f"lecture variante listing #{listing['id']}: {exc}",
                  code="SYNC_VARIANT")
    return None


def _push_price(store, connector, listing, drift, settings, report, simulation) -> None:
    local_price = float(drift["price"]["local"])
    remote_price = float(drift["price"]["remote"])
    cost = float(listing["cost_snapshot"] or 0)

    blocked_reason = ""
    try:
        _breakdown, rule = resolve_price(cost, product_id=listing["product_id"])
        profit, margin = margin_at_price(local_price, cost, rule)
        minimum = float(rule.get("min_margin_pct") or 0)
        if local_price < cost * 1.15:
            blocked_reason = "prix inférieur à coût × 1,15"
        elif minimum and margin < minimum:
            blocked_reason = f"marge {margin:.1f} % < minimum {minimum:.1f} %"
    except Exception as exc:
        blocked_reason = f"aucune règle de prix exploitable ({exc})"

    if blocked_reason:
        report.blocked += 1
        report.messages.append(f"{listing['title']}: {blocked_reason}")
        if not simulation:
            _log_sync(store["id"], "push_price", "error", 0,
                      f"{listing['title']}: {blocked_reason}",
                      {"listing_id": listing["id"], "blocked": blocked_reason})
            notifications.notify(
                "negative_margin", "critical", "Publication déficitaire bloquée",
                f"{listing['title']} : {blocked_reason}. Prix {local_price:.2f} € "
                f"non publié.",
                entity_type="listing", entity_id=listing["id"],
                dedup_key=f"negative_margin:{listing['product_id']}",
                group_key="margin",
            )
        return

    if simulation:
        report.pushed += 1
        report.messages.append(
            f"[simulation] {listing['title']}: prix {remote_price:.2f} → {local_price:.2f} €"
        )
        _log_sync(store["id"], "push_price", "ok", 1,
                  f"[simulation] {listing['title']}",
                  {"listing_id": listing["id"], "before": remote_price,
                   "after": local_price, "mode": "simulate"})
        return

    try:
        connector.update_price(remote_variant_id(listing), local_price)
    except ConnectorAuthError as exc:
        _handle_auth_error(store["id"], store["name"], exc, False)
        report.ok = False
        report.errors += 1
        return
    except (ConnectorError, NotSupported) as exc:
        report.errors += 1
        _log_sync(store["id"], "push_price", "error", 0,
                  f"{listing['title']}: {exc}",
                  {"listing_id": listing["id"], "before": remote_price,
                   "after": local_price})
        notifications.notify(
            "sync_error", "warning", "Échec d'envoi de prix",
            f"{listing['title']} : {exc}",
            entity_type="listing", entity_id=listing["id"],
            dedup_key=f"sync_error_price:{listing['id']}",
            group_key="sync",
        )
        return

    db.execute(
        """UPDATE listings SET published_price = ?, remote_price = ?,
                  drift = ?, last_sync_at = datetime('now') WHERE id = ?""",
        (local_price, local_price,
         json.dumps(_without(_drift(listing), "price"), ensure_ascii=False),
         listing["id"]),
    )
    report.pushed += 1
    _log_sync(store["id"], "push_price", "ok", 1, f"{listing['title']}",
              {"listing_id": listing["id"], "before": remote_price,
               "after": local_price, "mode": "apply"})


def _push_stock(store, connector, listing, drift, report, simulation) -> None:
    local_stock = int(drift["stock"]["local"])
    remote_stock = int(drift["stock"]["remote"])
    if simulation:
        report.pushed += 1
        report.messages.append(
            f"[simulation] {listing['title']}: stock {remote_stock} → {local_stock}"
        )
        _log_sync(store["id"], "push_stock", "ok", 1,
                  f"[simulation] {listing['title']}",
                  {"listing_id": listing["id"], "before": remote_stock,
                   "after": local_stock, "mode": "simulate"})
        return
    try:
        connector.update_stock(remote_variant_id(listing), local_stock)
    except ConnectorAuthError as exc:
        _handle_auth_error(store["id"], store["name"], exc, False)
        report.ok = False
        report.errors += 1
        return
    except (ConnectorError, NotSupported) as exc:
        report.errors += 1
        _log_sync(store["id"], "push_stock", "error", 0,
                  f"{listing['title']}: {exc}",
                  {"listing_id": listing["id"], "before": remote_stock,
                   "after": local_stock})
        notifications.notify(
            "sync_error", "warning", "Échec d'envoi de stock",
            f"{listing['title']} : {exc}",
            entity_type="listing", entity_id=listing["id"],
            dedup_key=f"sync_error_stock:{listing['id']}",
            group_key="sync",
        )
        return
    db.execute(
        """UPDATE listings SET published_stock = ?, remote_stock = ?,
                  drift = ?, last_sync_at = datetime('now') WHERE id = ?""",
        (local_stock, local_stock,
         json.dumps(_without(_drift(listing), "stock"), ensure_ascii=False),
         listing["id"]),
    )
    report.pushed += 1
    _log_sync(store["id"], "push_stock", "ok", 1, f"{listing['title']}",
              {"listing_id": listing["id"], "before": remote_stock,
               "after": local_stock, "mode": "apply"})


def remote_variant_id(listing) -> str:
    try:
        mapping = json.loads(listing["external_variant_map"] or "{}")
    except ValueError:
        mapping = {}
    return str(mapping.get(str(listing["local_variant_id"]), ""))


def _without(payload: dict, key: str) -> dict:
    return {k: v for k, v in payload.items() if k != key}


# --------------------------------------------------------------------------
# Erreurs / journal
# --------------------------------------------------------------------------

def _handle_auth_error(store_id: int, store_name: str, exc: Exception,
                       dry_run: bool) -> None:
    if dry_run:
        return
    db.execute(
        "UPDATE stores SET status = 'expired', last_error = ? WHERE id = ?",
        (str(exc)[:300], store_id),
    )
    log_error("sync", f"{store_name}: {exc}", code="AUTH_EXPIRED",
              context={"store_id": store_id})
    _log_sync(store_id, "auth_error", "error", 0, str(exc), {"store": store_name})
    notifications.notify(
        "connection_error", "critical", "Jeton expiré",
        f"{store_name} : {exc}. Renouvelez le jeton puis lancez « Réparer la connexion ».",
        entity_type="store", entity_id=store_id,
        dedup_key=f"connection_error:{store_id}:expired",
        group_key="sync",
    )


def _log_sync(store_id: int, operation: str, state: str, items: int,
              message: str, payload: dict | SyncReport) -> None:
    if isinstance(payload, SyncReport):
        payload = payload.as_dict()
    db.execute(
        """INSERT INTO sync_logs(store_id, operation, state, items_count, message, payload)
           VALUES (?,?,?,?,?,?)""",
        (store_id, operation, state, items, message[:500],
         json.dumps(payload, ensure_ascii=False, default=str)),
    )


def create_listing(product_id: int, store_id: int, external_listing_id: str,
                   external_variant_id: str) -> int:
    """Lie une fiche locale à un produit Shopify existant."""
    variant = db.one(
        "SELECT * FROM product_variants WHERE product_id = ? ORDER BY id LIMIT 1",
        (product_id,),
    )
    if variant is None:
        raise ValueError("le produit n'a aucune variante")
    payload = {str(variant["id"]): str(external_variant_id)}
    existing = db.one("SELECT * FROM listings WHERE product_id = ? AND store_id = ?",
                      (product_id, store_id))
    if existing:
        db.execute(
            """UPDATE listings SET external_listing_id = ?, external_variant_map = ?
               WHERE id = ?""",
            (str(external_listing_id), json.dumps(payload), existing["id"]),
        )
        return existing["id"]
    return db.execute(
        """INSERT INTO listings(product_id, store_id, external_listing_id,
                                external_variant_map, published_price, published_stock)
           VALUES (?,?,?,?,?,?)""",
        (product_id, store_id, str(external_listing_id), json.dumps(payload),
         variant["price"], variant["stock"]),
    )
