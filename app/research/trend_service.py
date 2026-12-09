"""Orchestration du Trending Intelligence Engine (Sprint 4.4)."""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone

from .. import db
from app import research
from . import scoring_service
from . import trend_repository as repo
from . import trend_rules as rules


class TrendError(ValueError):
    pass


ADAPTER_CATALOG = (
    {"key": "manual", "name": "Saisie manuelle", "state": "real",
     "detail": "observations saisies et horodatees par l'operateur"},
    {"key": "csv", "name": "Import CSV", "state": "real",
     "detail": "fichier fourni par l'operateur, aucune API distante"},
    {"key": "supplier", "name": "Observations fournisseur locales",
     "state": "real", "detail": "prix et disponibilite deja observes en local"},
    {"key": "search_api", "name": "API de volumes de recherche",
     "state": "not_connected", "detail": "aucun acces autorise ni valide"},
    {"key": "ads_api", "name": "API publicitaire",
     "state": "not_connected", "detail": "aucun acces autorise ni valide"},
    {"key": "marketplace_api", "name": "API marketplace / ventes",
     "state": "not_connected", "detail": "aucune API officielle validee"},
    {"key": "trending", "name": "Source de tendances simulee",
     "state": "simulated", "detail": "donnees de demonstration, jamais presentees comme reelles"},
)


def adapter_catalog() -> list[dict]:
    return [dict(item) for item in ADAPTER_CATALOG]


def sources() -> list[dict]:
    return repo.source_usage()


def _supplier_available(product: dict) -> bool | None:
    research_id = product.get("research_product_id")
    if research_id:
        selection = db.one(
            """SELECT sp.stock, sp.supplier_id, s.status AS supplier_status
               FROM research_supplier_selections sel
               JOIN supplier_products sp ON sp.id = sel.supplier_product_id
               JOIN suppliers s ON s.id = sp.supplier_id
               WHERE sel.research_product_id = ? AND sel.state = 'selected'
               ORDER BY sel.id DESC LIMIT 1""", (research_id,))
        if selection:
            if selection["supplier_status"] == "error":
                return False
            if selection["stock"] is None:
                return None
            return int(selection["stock"]) > 0
    supplier_id = product.get("supplier_id")
    if supplier_id:
        row = db.one(
            "SELECT status FROM suppliers WHERE id = ?", (supplier_id,))
        if row and row["status"] == "error":
            return False
        stocks = [row["stock"] for row in db.query(
            "SELECT stock FROM supplier_products WHERE supplier_id = ?",
            (supplier_id,))]
        known = [int(value) for value in stocks if value is not None]
        if known:
            return any(value > 0 for value in known)
    return None


def analyse(product_id: int, *, persist: bool = True) -> dict:
    product = repo.product(product_id)
    if product is None:
        raise TrendError("produit de tendance introuvable")
    observations = repo.observations(product_id)
    if not observations:
        raise TrendError("aucune observation pour ce produit")
    version = repo.active_version()
    thresholds = version.get("thresholds") or rules.DEFAULT_THRESHOLDS
    research_row = None
    if product.get("research_product_id"):
        row = db.one("SELECT * FROM research_products WHERE id = ?",
                     (product["research_product_id"],))
        research_row = dict(row) if row else None
    result = rules.build_snapshot(
        observations=observations, research=research_row,
        supplier_available=_supplier_available(product),
        thresholds=thresholds, engine_version=rules.ENGINE_VERSION,
        rules_version=version.get("version") or rules.RULES_VERSION)
    result["research_product_id"] = product.get("research_product_id")
    previous = repo.latest_snapshot(product_id)
    candidate = result["classification"]
    pending_state = (None, 0)
    if persist and previous:
        confirmation = int(thresholds.get("hysteresis_snapshots", 2))
        confirmation = max(1, confirmation)
        if candidate != previous.get("classification"):
            candidate_count = (
                int(product.get("pending_confirmation_count") or 0) + 1
                if product.get("pending_classification") == candidate else 1)
            if candidate_count < confirmation:
                pending_state = (candidate, candidate_count)
                result["classification"] = previous["classification"]
                result["classification_reasons"] = (
                    list(result.get("classification_reasons") or [])
                    + [f"Hysteresis: {candidate} en attente de confirmation "
                       f"{confirmation} fois ({candidate_count}/{confirmation})."])
    result["fingerprint"] = repo.snapshot_fingerprint(
        observations, result["rules_version"], result["classification"])
    saved = {"id": None, "created": True, "snapshot": result}
    transition = None
    if persist:
        saved = repo.save_snapshot(product_id, result)
        snapshot = saved["snapshot"]
        snapshot.setdefault("classification_reasons",
                            result.get("classification_reasons", []))
        if saved["created"]:
            transition = repo.record_transition(
                product_id, saved["id"],
                previous.get("classification") if previous else None,
                result["classification"], rules.lifecycle_reason(result))
        repo.save_pending_classification(product_id, *pending_state)
    else:
        snapshot = result
    return {"snapshot": snapshot, "created": saved["created"],
            "transition_id": transition, "product": product,
            "thresholds": thresholds, "version": version}


def run_all(*, persist: bool = True) -> dict:
    products = repo.list_products(limit=5000)
    report = {"products": len(products), "analysed": 0, "insufficient": 0,
              "created": 0, "errors": 0, "messages": []}
    for item in products:
        try:
            result = analyse(item["id"], persist=persist)
            report["analysed"] += 1
            if result["snapshot"].get("classification") == "insufficient":
                report["insufficient"] += 1
            if result["created"]:
                report["created"] += 1
        except Exception as exc:
            report["errors"] += 1
            report["messages"].append(f"#{item['id']}: {exc}")
    return report


def enrich(item: dict) -> dict:
    row = dict(item)
    margin = None
    if row.get("suggested_price") and row.get("research_cost") is not None:
        try:
            price = float(row["suggested_price"])
            cost = float(row["research_cost"])
            if price > 0:
                margin = round((price - cost) / price * 100, 2)
        except (TypeError, ValueError):
            margin = None
    row["margin_pct"] = margin
    row["classification_label"] = rules.CLASSIFICATION_LABELS.get(
        row.get("classification") or "insufficient")
    row["status_label"] = rules.STATUS_LABELS.get(
        row.get("status") or "insufficient")
    row["primary_label"] = rules.metric_label(row.get("primary_metric"))
    row["converted"] = bool(row.get("research_product_id"))
    return row


def dashboard(filters: dict | None = None) -> dict:
    filters = filters or {}
    items = [enrich(item) for item in repo.list_products(**filters)]
    stats = repo.stats()
    stats["categories_progressing"] = len([
        row for row in categories(items)
        if (row.get("avg_growth_30d") or 0) > 0 and row.get("emerging", 0) > 0])
    return {
        "items": items,
        "stats": stats,
        "categories": categories(items),
        "niches": niches(items),
        "sources": repo.source_usage(),
        "latest": repo.latest_observations(12),
        "imports": repo.imports(10),
        "adapters": adapter_catalog(),
        "versions": repo.versions(),
        "filters": filters,
    }


def categories(items: list[dict] | None = None) -> list[dict]:
    items = [enrich(item) for item in (items if items is not None
                                       else repo.list_products(limit=5000))]
    groups: dict[str, dict] = {}
    for item in items:
        key = item.get("category") or "Non classe"
        bucket = groups.setdefault(key, {
            "category": key, "products": 0, "emerging": 0, "growing": 0,
            "peak": 0, "declining": 0, "dormant": 0, "insufficient": 0,
            "growth_values": [], "score_values": [], "observations": 0})
        bucket["products"] += 1
        state = item.get("classification") or "insufficient"
        if state in bucket and isinstance(bucket[state], int):
            bucket[state] += 1
        if item.get("growth_30d") is not None:
            bucket["growth_values"].append(float(item["growth_30d"]))
        if item.get("emerging_score") is not None:
            bucket["score_values"].append(float(item["emerging_score"]))
        bucket["observations"] += int(item.get("observation_count") or 0)
    rows = []
    for bucket in groups.values():
        growth = bucket.pop("growth_values")
        scores = bucket.pop("score_values")
        bucket["avg_growth_30d"] = (round(sum(growth) / len(growth), 2)
                                    if growth else None)
        bucket["avg_emerging_score"] = (round(sum(scores) / len(scores), 2)
                                        if scores else None)
        rows.append(bucket)
    rows.sort(key=lambda row: (row["avg_growth_30d"] is None,
                               -(row["avg_growth_30d"] or 0)))
    return rows


def niches(items: list[dict] | None = None) -> list[dict]:
    items = [enrich(item) for item in (items if items is not None
                                       else repo.list_products(limit=5000))]
    groups: dict[str, dict] = {}
    for item in items:
        key = item.get("niche") or "Non classe"
        bucket = groups.setdefault(key, {"niche": key, "products": 0,
                                         "emerging": 0, "declining": 0,
                                         "growth_values": []})
        bucket["products"] += 1
        if item.get("classification") == "emerging":
            bucket["emerging"] += 1
        if item.get("classification") == "declining":
            bucket["declining"] += 1
        if item.get("growth_30d") is not None:
            bucket["growth_values"].append(float(item["growth_30d"]))
    rows = []
    for bucket in groups.values():
        growth = bucket.pop("growth_values")
        bucket["avg_growth_30d"] = (round(sum(growth) / len(growth), 2)
                                    if growth else None)
        rows.append(bucket)
    rows.sort(key=lambda row: (row["avg_growth_30d"] is None,
                               -(row["avg_growth_30d"] or 0)))
    return rows


def detail(product_id: int) -> dict:
    product = repo.product(product_id)
    if product is None:
        raise TrendError("produit de tendance introuvable")
    observations = repo.observations(product_id)
    snapshot = None
    if observations:
        snapshot = analyse(product_id)["snapshot"]
    research_row = None
    if product.get("research_product_id"):
        row = db.one("SELECT * FROM research_products WHERE id = ?",
                     (product["research_product_id"],))
        research_row = dict(row) if row else None
    scoring = None
    if research_row:
        try:
            scoring = scoring_service.detail(research_row["id"])
        except Exception:
            scoring = None
    return {
        "product": product,
        "enriched": enrich({**product,
                            "classification": (snapshot or {}).get(
                                "classification")}),
        "observations": observations,
        "snapshot": snapshot,
        "history": repo.snapshot_history(product_id, 30),
        "transitions": repo.transitions(product_id, 30),
        "research": research_row,
        "scoring": scoring,
        "supplier_available": _supplier_available(product),
        "watchlists": repo.watchlists(),
        "alerts": repo.alerts(product_id=product_id, limit=50),
    }


# --------------------------------------------------------------------------
# Trend-to-product pipeline
# --------------------------------------------------------------------------
def convert(product_id: int) -> dict:
    product = repo.product(product_id)
    if product is None:
        raise TrendError("produit de tendance introuvable")
    if product.get("research_product_id"):
        return {"research_id": int(product["research_product_id"]),
                "created": False, "already": True}
    source_row = None
    if product.get("source_id"):
        row = db.one("SELECT * FROM data_sources WHERE id = ?",
                     (product["source_id"],))
        source_row = dict(row) if row else None
    source_key = (source_row or {}).get("key")
    if source_key not in ("manual", "csv", "supplier", "url", "trending",
                          "ads"):
        source_key = "manual"
    created = research.create_research_product(
        title=product["title"], source_key=source_key,
        external_id=product.get("external_id"),
        category=product.get("category"), niche=product.get("niche"),
        notes=f"Importe depuis la tendance #{product_id}",
        dedupe=True)
    research_id = created["id"]
    for observation in repo.observations(product_id):
        src = None
        if observation.get("source_id"):
            row = db.one("SELECT * FROM data_sources WHERE id = ?",
                         (observation["source_id"],))
            src = dict(row) if row else None
        src = src or research.source(source_key)
        research.record_observation(
            research_id, src, f"trend_{observation['metric_type']}",
            value_num=observation["value"],
            currency=observation.get("currency"),
            observed_at=observation.get("observed_at"),
            confidence=observation.get("confidence"),
            raw={"trend_product_id": product_id,
                 "trend_observation_id": observation["id"],
                 "metric_type": observation["metric_type"],
                 "unit": observation.get("unit"),
                 "period_start": observation.get("period_start"),
                 "period_end": observation.get("period_end")},
            is_simulated=bool(observation.get("is_simulated")))
    db.execute(
        """UPDATE trend_products
           SET research_product_id = ?, status = 'converted',
               updated_at = datetime('now') WHERE id = ?""",
        (research_id, product_id))
    return {"research_id": research_id, "created": created.get("created", False),
            "already": False}


def analyze_with_scoring(product_id: int) -> dict:
    converted = convert(product_id)
    result = scoring_service.score_research(converted["research_id"])
    return {"research_id": converted["research_id"], "score": result,
            "created_research": converted.get("created", False)}


def ingest_supplier_signals(product_id: int) -> dict:
    product = repo.product(product_id)
    if product is None:
        raise TrendError("produit de tendance introuvable")
    if not product.get("research_product_id"):
        raise TrendError("convertir d'abord la tendance en fiche de recherche")
    research_id = product["research_product_id"]
    selections = db.query(
        """SELECT sp.id AS offer_id, sp.supplier_id, sp.stock,
                  sp.last_checked_at
           FROM research_supplier_selections sel
           JOIN supplier_products sp ON sp.id = sel.supplier_product_id
           WHERE sel.research_product_id = ? AND sel.state = 'selected'""",
        (research_id,))
    offers = [dict(row) for row in selections]
    if not offers:
        offers = [dict(row) for row in db.query(
            """SELECT sp.id AS offer_id, sp.supplier_id, sp.stock,
                      sp.last_checked_at
               FROM supplier_matches m
               JOIN supplier_products sp ON sp.id = m.supplier_product_id
               WHERE m.research_product_id = ? AND m.decision != 'rejected'""",
            (research_id,))]
    report = {"offers": len(offers), "created": 0, "updated": 0,
              "warnings": []}
    for offer in offers:
        observation = db.one(
            """SELECT * FROM supplier_price_observations
               WHERE supplier_product_id = ?
               ORDER BY observed_at DESC, id DESC LIMIT 1""",
            (offer["offer_id"],))
        if observation is None:
            report["warnings"].append(
                f"offre #{offer['offer_id']} sans observation fournisseur")
            continue
        observed_at = observation["observed_at"]
        if observation.get("cost") is not None:
            result = repo.record_observation(
                product_id, metric="price", value=observation["cost"],
                unit=observation.get("currency") or "EUR",
                currency=observation.get("currency") or "EUR",
                source_key="supplier", observed_at=observed_at,
                confidence=observation.get("confidence"),
                is_simulated=bool(observation.get("is_simulated")),
                raw={"supplier_product_id": offer["offer_id"],
                     "kind": "supplier_price"})
            report["created" if result["created"] else "updated"] += 1
        available = None if offer.get("stock") is None else int(offer["stock"]) > 0
        if available is not None:
            result = repo.record_observation(
                product_id, metric="supplier_availability",
                value=1 if available else 0, unit="ratio",
                source_key="supplier", observed_at=observed_at,
                confidence=observation.get("confidence"),
                is_simulated=bool(observation.get("is_simulated")),
                raw={"supplier_product_id": offer["offer_id"],
                     "kind": "supplier_availability"})
            report["created" if result["created"] else "updated"] += 1
    return report


# --------------------------------------------------------------------------
# Watchlists et alertes
# --------------------------------------------------------------------------
def watchlists_data() -> dict:
    lists = repo.watchlists()
    return {
        "lists": lists,
        "items": repo.watchlist_items(),
        "alerts": repo.alerts(limit=100),
        "products": [enrich(row) for row in repo.list_products(limit=500)],
        "versions": repo.versions(),
    }


def add_to_watchlist(watchlist_id: int, product_id: int, notes: str = "",
                     thresholds=None) -> int:
    return repo.add_watch_item(watchlist_id, product_id, notes, thresholds)


def remove_from_watchlist(item_id: int) -> None:
    repo.remove_watch_item(item_id)


def scan_watchlists() -> dict:
    version = repo.active_version()
    thresholds = version.get("thresholds") or rules.DEFAULT_THRESHOLDS
    alert_rules = thresholds.get("alerts") or {}
    items = repo.all_watch_items()
    report = {"items": len(items), "alerts": 0, "messages": []}
    for item in items:
        product_id = item["trend_product_id"]
        snapshot = repo.latest_snapshot(product_id)
        previous = repo.previous_snapshot(product_id)
        if snapshot is None:
            report["messages"].append(
                f"#{product_id}: aucune analyse disponible")
            continue
        merged = dict(thresholds)
        overrides = item.get("thresholds")
        if overrides:
            try:
                import json
                merged.update(json.loads(overrides))
            except (TypeError, ValueError):
                pass
        alerts = []

        accel = snapshot.get("acceleration")
        old_accel = previous.get("acceleration") if previous else None
        min_accel = (merged.get("alerts") or alert_rules).get(
            "acceleration_delta", 10)
        if accel is not None and accel >= float(min_accel) and (
                old_accel is None or accel > float(old_accel)):
            alerts.append((
                "acceleration", "warning",
                f"{item['title']} : acceleration {accel:+.1f} points.",
                f"acceleration:{snapshot['id']}",
                {"acceleration": accel, "previous": old_accel}))

        if snapshot.get("classification") == "declining" and (
                previous is None or previous.get("classification") != "declining"):
            alerts.append((
                "decline", "critical",
                f"{item['title']} passe en declin.",
                f"decline:{snapshot['id']}",
                {"classification": snapshot.get("classification")}))

        if snapshot.get("status") == "stale" or snapshot.get("freshness") == 0:
            alerts.append((
                "stale", "warning",
                f"{item['title']} : observations obsoletes.",
                f"stale:{snapshot['id']}",
                {"freshness": snapshot.get("freshness")}))

        old_competition = previous.get("competition") if previous else None
        if (merged.get("alerts") or alert_rules).get(
                "competition_saturated", True) \
                and snapshot.get("competition") == "saturated" \
                and old_competition != "saturated":
            alerts.append((
                "competition", "warning",
                f"{item['title']} : concurrence saturee.",
                f"competition:{snapshot['id']}",
                {"competition": "saturated"}))

        scores = db.query(
            """SELECT score FROM research_scores
               WHERE research_product_id = ? AND score IS NOT NULL
               ORDER BY id DESC LIMIT 2""",
            (item["research_product_id"],)) if item.get("research_product_id") else []
        if len(scores) >= 2:
            latest_score = float(scores[0]["score"])
            previous_score = float(scores[1]["score"])
            drop = previous_score - latest_score
            limit = (merged.get("alerts") or alert_rules).get("score_drop", 5)
            if drop >= float(limit):
                alerts.append((
                    "score_drop", "warning",
                    f"{item['title']} : score produit {previous_score:.1f} -> "
                    f"{latest_score:.1f}.",
                    f"score_drop:{snapshot['id']}:{latest_score}",
                    {"before": previous_score, "after": latest_score}))

        if item.get("research_product_id"):
            selection = db.one(
                """SELECT sp.stock, s.status AS supplier_status
                   FROM research_supplier_selections sel
                   JOIN supplier_products sp ON sp.id = sel.supplier_product_id
                   JOIN suppliers s ON s.id = sp.supplier_id
                   WHERE sel.research_product_id = ? AND sel.state='selected'
                   ORDER BY sel.id DESC LIMIT 1""",
                (item["research_product_id"],))
            unavailable = False
            if selection:
                unavailable = (selection["supplier_status"] == "error"
                               or (selection["stock"] is not None
                                   and int(selection["stock"]) <= 0))
            if unavailable:
                alerts.append((
                    "supplier_unavailable", "critical",
                    f"{item['title']} : fournisseur selectionne indisponible.",
                    f"supplier:{snapshot['id']}",
                    {"supplier_status": (selection or {}).get("supplier_status")}))

        for kind, severity, message, fingerprint, payload in alerts:
            dedup = f"trend:{kind}:{item['id']}:{fingerprint}"
            alert_id = repo.record_alert(
                product_id, kind, severity, message, dedup,
                item_id=item["id"], payload=payload)
            if alert_id:
                report["alerts"] += 1
    return report


def acknowledge(alert_id: int) -> None:
    repo.acknowledge_alert(alert_id)


def stats() -> dict:
    data = repo.stats()
    data["adapters"] = adapter_catalog()
    return data
