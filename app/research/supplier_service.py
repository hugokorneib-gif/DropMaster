"""Orchestration du Supplier Intelligence Engine (Sprint 4.3)."""
from __future__ import annotations

import json
from datetime import datetime

from .. import db
from . import supplier_repository as repo
from . import supplier_rules as rules


class SupplierError(ValueError):
    pass


ADAPTER_CATALOG = (
    {"key": "manual", "name": "Saisie manuelle", "state": "real",
     "detail": "offres saisies par l'opérateur, observation horodatée"},
    {"key": "csv", "name": "Import CSV / catalogue local", "state": "real",
     "detail": "fichier fourni par l'opérateur, aucune API distante"},
    {"key": "supplier", "name": "Catalogue fournisseurs existant", "state": "real",
     "detail": "table supplier_products et snapshots locaux"},
    {"key": "aliexpress", "name": "AliExpress", "state": "assisted",
     "detail": "extension navigateur non connectée ; aucun scraping automatique"},
    {"key": "cj", "name": "CJ Dropshipping", "state": "not_connected",
     "detail": "accès partenaire non implémenté, aucun identifiant validé"},
    {"key": "amazon", "name": "Amazon", "state": "not_connected",
     "detail": "SP-API non configurée pour la recherche fournisseur"},
    {"key": "alibaba", "name": "Alibaba", "state": "not_connected",
     "detail": "aucune API officielle autorisée configurée"},
    {"key": "api", "name": "Fournisseur personnalisé (API)", "state": "not_connected",
     "detail": "connecteur générique présent, aucune API validée"},
)


def adapter_catalog() -> list[dict]:
    return [dict(item) for item in ADAPTER_CATALOG]


def enrich_offer(item: dict) -> dict:
    row = dict(item)
    landed = rules.landed_cost(row)
    currency = row.get("currency") or "EUR"
    fx = repo.convert(landed["known_total"], currency) if landed["complete"] \
        else {"known": False, "amount": None, "rate": None, "source": None,
              "observed_at": None, "reason": "coût livré incomplet"}
    freshness = rules.staleness(row.get("last_checked_at"))
    reliability = repo.latest_reliability(
        row["supplier_id"], row["id"]) if row.get("id") else None
    row.update({
        "product_cost": landed["product_cost"],
        "known_shipping": landed["shipping_cost"],
        "known_fees": landed["mandatory_fees"],
        "known_total": landed["known_total"],
        "cost_complete": landed["complete"],
        "cost_flags": landed["flags"],
        "fx_known": bool(fx.get("known")),
        "fx_rate": fx.get("rate"),
        "fx_source": fx.get("source"),
        "fx_observed_at": fx.get("observed_at"),
        "fx_reason": fx.get("reason"),
        "landed_cost_eur": fx.get("amount") if landed["complete"] else None,
        "stock_available": rules.stock_available(row),
        "age_days": freshness["age_days"],
        "freshness": freshness["freshness"],
        "stale": freshness["stale"],
        "reliability_score": (reliability or {}).get("score"),
    })
    return row


def discover(**filters) -> dict:
    offers = [enrich_offer(item) for item in repo.list_offers(**filters)]
    return {"offers": offers, "count": len(offers),
            "filters": filters, "adapters": adapter_catalog()}


def offer_detail_data(offer_id: int) -> dict | None:
    item = repo.offer(offer_id)
    if item is None:
        return None
    return {
        "offer": enrich_offer(item),
        "observations": repo.observations(offer_id),
        "risk_events": repo.risk_events(offer_id=offer_id, limit=50),
        "reliability": repo.latest_reliability(item["supplier_id"], offer_id),
        "raw": item,
    }


def supplier_detail_data(supplier_id: int) -> dict | None:
    item = repo.supplier(supplier_id)
    if item is None:
        return None
    offers = [enrich_offer(row) for row in repo.list_offers(supplier_id=supplier_id)]
    return {
        "supplier": item,
        "offers": offers,
        "reliability": repo.latest_reliability(supplier_id),
        "risk_events": repo.risk_events(supplier_id=supplier_id, limit=50),
        "imports": repo.offer_imports(supplier_id, limit=20),
    }


# --------------------------------------------------------------------------
# Matching
# --------------------------------------------------------------------------
def _research(research_id: int) -> dict:
    row = db.one("SELECT * FROM research_products WHERE id = ?", (research_id,))
    if row is None:
        raise SupplierError("produit de recherche introuvable")
    return dict(row)


def match_candidates(research_id: int, *, offer_ids: list[int] | None = None) -> list[dict]:
    research = _research(research_id)
    if offer_ids:
        offers = [repo.offer(offer_id) for offer_id in offer_ids]
        offers = [item for item in offers if item]
    else:
        offers = repo.list_offers(limit=500)
    results = []
    for item in offers:
        result = rules.match_offers(research, item)
        result["offer"] = item
        results.append(result)
    results.sort(key=lambda row: row["match_confidence"], reverse=True)
    return results


def run_matching(research_id: int, *, offer_ids: list[int] | None = None,
                 persist: bool = True) -> dict:
    results = match_candidates(research_id, offer_ids=offer_ids)
    report = {"research_id": research_id, "total": len(results), "auto": 0,
              "suggested": 0, "rejected": 0, "saved": 0, "matches": []}
    for result in results:
        decision = result["decision"]
        if decision == "rejected" and result["match_confidence"] < 0.35:
            report["rejected"] += 1
            continue
        report[decision] += 1
        if persist:
            match_id = repo.upsert_match(research_id, result["offer"]["id"], result)
            result["match_id"] = match_id
            report["saved"] += 1
        result["offer"] = enrich_offer(result["offer"])
        report["matches"].append(result)
    return report


def confirm_match(match_id: int) -> dict:
    return repo.set_match_decision(match_id, "confirmed")


def reject_match(match_id: int) -> dict:
    return repo.set_match_decision(match_id, "rejected")


# --------------------------------------------------------------------------
# Comparaison
# --------------------------------------------------------------------------
def comparison(research_id: int) -> dict:
    research = _research(research_id)
    matches = repo.matches(research_id)
    rows = []
    for match in matches:
        item = repo.offer(match["supplier_product_id"])
        if item is None:
            continue
        row = enrich_offer(item)
        row.update({
            "match_id": match["id"],
            "match_confidence": match["match_confidence"],
            "match_decision": match["decision"],
            "match_reasons": _json_list(match.get("reasons")),
            "match_conflicts": _json_list(match.get("conflicts")),
        })
        rows.append(row)
    rows.sort(key=lambda row: (
        row.get("landed_cost_eur") is None,
        row.get("landed_cost_eur") if row.get("landed_cost_eur") is not None else 10**9,
        -(row.get("match_confidence") or 0),
    ))
    best = rules.best_offer(rows)
    eligible = [row for row in rows if row.get("landed_cost_eur") is not None
                and row.get("cost_complete") and row.get("fx_known")
                and row.get("stock_available") is not False]
    alternatives = [row for row in eligible if best is None or row["id"] != best["id"]]
    selected = repo.selection(research_id)
    return {
        "research": research,
        "rows": rows,
        "best": best,
        "alternatives": alternatives,
        "selected": selected,
        "selection_history": repo.selection_history(research_id),
        "counts": {
            "total": len(rows),
            "complete": len(eligible),
            "incomplete": len([r for r in rows if not r.get("cost_complete")]),
            "fx_missing": len([r for r in rows if not r.get("fx_known")]),
            "stale": len([r for r in rows if r.get("stale")]),
            "pending": len([r for r in rows if r.get("match_decision") == "suggested"]),
            "out_of_stock": len([r for r in rows if r.get("stock_available") is False]),
        },
    }


def _json_list(value) -> list:
    if not value:
        return []
    try:
        data = json.loads(value)
        return data if isinstance(data, list) else [str(data)]
    except (TypeError, ValueError):
        return [str(value)]


def alternative_finder(research_id: int) -> dict:
    data = comparison(research_id)
    selected = data.get("selected")
    rows = [row for row in data["rows"]
            if selected is None or row["id"] != selected["supplier_product_id"]]
    eligible = [row for row in rows
                if row.get("landed_cost_eur") is not None
                and row.get("cost_complete") and row.get("fx_known")
                and row.get("stock_available") is not False]
    eligible.sort(key=lambda row: row["landed_cost_eur"])
    reason = None
    if selected is not None:
        current = next((row for row in data["rows"]
                        if row["id"] == selected["supplier_product_id"]), None)
        if current is None:
            reason = "offre sélectionnée introuvable"
        elif current.get("stock_available") is False:
            reason = "offre sélectionnée en rupture"
        elif current.get("stale"):
            reason = "offre sélectionnée obsolète"
        elif current.get("reliability_score") is not None \
                and current["reliability_score"] < 50:
            reason = "fiabilité faible"
    return {"research": data["research"], "selected": selected,
            "current": current if selected is not None else None,
            "alternatives": eligible, "reason": reason}


# --------------------------------------------------------------------------
# Sélection
# --------------------------------------------------------------------------
def select_offer(research_id: int, offer_id: int, *,
                 variant_map=None, notes: str = "") -> dict:
    research = _research(research_id)
    item = repo.offer(offer_id)
    if item is None:
        raise SupplierError("offre fournisseur introuvable")
    match_row = db.one(
        """SELECT * FROM supplier_matches
           WHERE research_product_id = ? AND supplier_product_id = ?""",
        (research_id, offer_id))
    if match_row is None:
        result = rules.match_offers(research, item)
        repo.upsert_match(research_id, offer_id, result)
        match_row = db.one(
            """SELECT * FROM supplier_matches
               WHERE research_product_id = ? AND supplier_product_id = ?""",
            (research_id, offer_id))
    if match_row is None:
        raise SupplierError("correspondance fournisseur introuvable")
    if match_row["decision"] == "suggested":
        raise SupplierError(
            "correspondance incertaine : valide-la manuellement avant sélection")
    if match_row["decision"] == "rejected":
        raise SupplierError("correspondance rejetée : sélection refusée")

    row = enrich_offer(item)
    selection_id = repo.insert_selection(research_id, offer_id, {
        "currency": row.get("currency"),
        "product_cost": row.get("product_cost"),
        "shipping_cost": row.get("known_shipping"),
        "mandatory_fees": row.get("known_fees"),
        "landed_cost": row.get("known_total"),
        "normalized_currency": "EUR",
        "landed_cost_eur": row.get("landed_cost_eur"),
        "fx_rate": row.get("fx_rate"),
        "fx_source": row.get("fx_source"),
        "fx_observed_at": row.get("fx_observed_at"),
        "match_confidence": match_row["match_confidence"],
        "variant_map": variant_map,
        "notes": notes,
    })
    observed_at = item.get("last_checked_at") or datetime.now().strftime(
        "%Y-%m-%d %H:%M:%S")
    db.execute(
        """UPDATE research_products
           SET supplier_id = ?, supplier_product_id = ?, updated_at = ?,
               last_observed_at = ?
           WHERE id = ?""",
        (item["supplier_id"], offer_id, observed_at, observed_at, research_id))
    _record_selection_observations(research_id, row, item, selection_id,
                                   observed_at)
    return {"selection_id": selection_id, "offer": row,
            "selection": repo.selection(research_id),
            "warnings": row.get("cost_flags") or []}


def _record_selection_observations(research_id: int, row: dict, item: dict,
                                   selection_id: int, observed_at: str) -> None:
    from . import record_observation, source

    src = source("supplier")
    raw = {
        "selection_id": selection_id,
        "supplier_id": item["supplier_id"],
        "supplier_product_id": item["id"],
        "product_cost": row.get("product_cost"),
        "shipping_cost": row.get("known_shipping"),
        "mandatory_fees": row.get("known_fees"),
        "landed_cost": row.get("known_total"),
        "landed_cost_eur": row.get("landed_cost_eur"),
        "currency": row.get("currency"),
        "complete": row.get("cost_complete"),
    }
    for field, value in (
        ("supplier_cost", row.get("product_cost")),
        ("supplier_shipping", row.get("known_shipping")),
        ("supplier_fees", row.get("known_fees")),
        ("landed_cost", row.get("known_total")),
        ("landed_cost_eur", row.get("landed_cost_eur")),
        ("delivery_days_max", item.get("delivery_days_max")),
    ):
        if value is not None:
            record_observation(research_id, src, field, value_num=float(value),
                               observed_at=observed_at, raw=raw)
    if row.get("currency"):
        record_observation(research_id, src, "supplier_currency",
                           value_text=row["currency"], observed_at=observed_at,
                           raw=raw)
    record_observation(
        research_id, src, "supplier_selected",
        value_text=f"{item.get('supplier_name') or 'fournisseur'} · "
                   f"{item.get('external_id')}",
        observed_at=observed_at, raw=raw)
    # Le scoring consomme « cost » ; on ne l'écrit que si le coût livré est complet.
    if row.get("cost_complete") and row.get("known_total") is not None:
        if (row.get("currency") or "EUR").upper() == "EUR" or row.get("fx_known"):
            value = (row["known_total"] if (row.get("currency") or "EUR").upper()
                     == "EUR" else row.get("landed_cost_eur"))
            if value is not None:
                record_observation(research_id, src, "cost", value_num=float(value),
                                   currency="EUR", observed_at=observed_at, raw=raw)


def selection_history(research_id: int) -> list[dict]:
    return repo.selection_history(research_id)


# --------------------------------------------------------------------------
# Risques
# --------------------------------------------------------------------------
def _total_from_observation(obs: dict, offer: dict) -> float | None:
    cost = obs.get("cost")
    if cost is None:
        return None
    total = float(cost)
    if obs.get("shipping_cost") is not None:
        total += float(obs["shipping_cost"])
    if int(offer.get("fees_known") or 0) and obs.get("mandatory_fees") is not None:
        total += float(obs["mandatory_fees"])
    return round(total, 4)


def scan_offer(offer_id: int, *, now=None) -> dict:
    item = repo.offer(offer_id)
    if item is None:
        return {"offer_id": offer_id, "events": 0, "kinds": []}
    observations = repo.observations(offer_id, limit=20)
    latest = observations[0] if observations else None
    previous = observations[1] if len(observations) > 1 else None
    events = []
    supplier = repo.supplier(item["supplier_id"]) or {}

    def add(kind, severity, message, fingerprint, payload=None):
        event_id = repo.record_risk_event(
            item["supplier_id"], offer_id, kind, severity, message,
            fingerprint=fingerprint, payload=payload)
        if event_id:
            events.append({"id": event_id, "kind": kind, "message": message})

    if latest and previous:
        current_total = _total_from_observation(latest, item)
        old_total = _total_from_observation(previous, item)
        pct = rules.price_variation(old_total, current_total)
        if pct is not None and pct >= rules.PRICE_ALERT_PCT:
            add("price_increase", "warning",
                f"{item['title']} : coût livré {old_total:.2f} → "
                f"{current_total:.2f} ({pct:+.1f} %).",
                f"{latest['observed_at']}:{pct:.1f}",
                {"previous": old_total, "current": current_total, "pct": pct})

        if latest.get("available") == 0 and previous.get("available") == 1:
            add("out_of_stock", "critical",
                f"{item['title']} passe en rupture de stock.",
                latest["observed_at"])
        elif latest.get("available") == 0:
            stockouts = sum(1 for obs in observations[:5]
                            if obs.get("available") == 0)
            if stockouts >= rules.REPEATED_STOCKOUTS:
                add("repeated_stockouts", "warning",
                    f"{item['title']} : {stockouts} observations en rupture récente.",
                    f"{stockouts}:{latest['observed_at']}")

        old_max = previous.get("delivery_days_max")
        new_max = latest.get("delivery_days_max")
        if old_max is not None and new_max is not None \
                and int(new_max) - int(old_max) >= rules.DELIVERY_ALERT_DAYS:
            add("delivery_increase", "warning",
                f"{item['title']} : délai maximum {old_max} → {new_max} jours.",
                f"{latest['observed_at']}:{old_max}:{new_max}")

        old_rating = previous.get("rating")
        new_rating = latest.get("rating")
        if old_rating is not None and new_rating is not None \
                and float(old_rating) - float(new_rating) >= rules.RATING_ALERT_DROP:
            add("rating_drop", "warning",
                f"{item['title']} : note {old_rating:.1f} → {new_rating:.1f}.",
                f"{latest['observed_at']}:{old_rating}:{new_rating}")

    freshness = rules.staleness(item.get("last_checked_at"), now)
    if freshness["age_days"] is None or freshness["stale"]:
        add("stale_data", "warning",
            f"{item['title']} : données trop anciennes ou date non vérifiée.",
            f"{item.get('last_checked_at') or 'never'}")

    supplier_age = rules.staleness(supplier.get("last_checked_at"), now)
    if supplier.get("status") == "error" or (
            supplier_age["age_days"] is not None and supplier_age["stale"]):
        add("supplier_inactive", "warning",
            f"Fournisseur {supplier.get('name') or item['supplier_id']} "
            "inactif ou sans contrôle récent.",
            f"{supplier.get('last_checked_at') or 'never'}")
    return {"offer_id": offer_id, "events": len(events), "kinds": events}


def risk_scan(*, offer_ids: list[int] | None = None) -> dict:
    if offer_ids:
        ids = offer_ids
    else:
        ids = [row["id"] for row in repo.offers_with_observations()]
    report = {"offers": len(ids), "events": 0, "messages": []}
    for offer_id in ids:
        try:
            result = scan_offer(offer_id)
            report["events"] += result["events"]
            if result["events"]:
                report["messages"].append(
                    f"#{offer_id}: {len(result['kinds'])} alerte(s)")
        except Exception as exc:
            report["messages"].append(f"#{offer_id}: {exc}")
    return report


def acknowledge(event_id: int) -> None:
    repo.acknowledge_risk(event_id)


# --------------------------------------------------------------------------
# Fiabilité
# --------------------------------------------------------------------------
def _mean(values):
    clean = [float(v) for v in values if v is not None]
    return sum(clean) / len(clean) if clean else None


def compute_reliability(supplier_id: int, offer_id: int | None = None,
                        *, persist: bool = True) -> dict:
    supplier = repo.supplier(supplier_id)
    if supplier is None:
        raise SupplierError("fournisseur introuvable")
    if offer_id is not None:
        offers = [repo.offer(offer_id)]
        if offers[0] is None:
            raise SupplierError("offre fournisseur introuvable")
    else:
        offers = repo.list_offers(supplier_id=supplier_id, limit=500)
    offers = [row for row in offers if row]
    observations = []
    for row in offers:
        observations.extend(repo.observations(row["id"], limit=50))

    ratings = [row.get("rating") for row in offers if row.get("rating") is not None]
    reviews = [row.get("reviews_count") for row in offers
               if row.get("reviews_count") is not None]
    available_values = [obs.get("available") for obs in observations
                        if obs.get("available") is not None]
    if available_values:
        stock_ratio = sum(1 for value in available_values if int(value) == 1) \
            / len(available_values)
    else:
        current = [row.get("stock") for row in offers
                   if row.get("stock") is not None]
        stock_ratio = (sum(1 for value in current if int(value) > 0) / len(current)
                       if current else None)

    cvs = []
    for row in offers:
        totals = []
        for obs in repo.observations(row["id"], limit=50):
            cost = obs.get("cost")
            shipping = obs.get("shipping_cost")
            if cost is None or shipping is None:
                continue
            totals.append(float(cost) + float(shipping)
                          + (float(obs["mandatory_fees"])
                             if int(row.get("fees_known") or 0)
                             and obs.get("mandatory_fees") is not None else 0))
        cv = rules.coefficient_of_variation(totals)
        if cv is not None:
            cvs.append(cv)
    price_cv = _mean(cvs)

    fields = ("cost", "shipping_known", "currency", "stock",
              "delivery_days_max", "rating")
    completeness = []
    for row in offers:
        present = 0
        for field in fields:
            if field == "shipping_known":
                if int(row.get("shipping_known") or 0):
                    present += 1
            elif row.get(field) is not None:
                present += 1
        completeness.append(present / len(fields))
    data_completeness = _mean(completeness)

    ages = [rules.staleness(row.get("last_checked_at"))["age_days"] for row in offers]
    valid_ages = [age for age in ages if age is not None]
    freshness_value = None
    if valid_ages:
        from . import scoring_rules
        freshness_value = scoring_rules.freshness_factor(max(valid_ages))

    actual = [obs.get("delivery_observed_days") for obs in observations
              if obs.get("delivery_observed_days") is not None]
    promised = [row.get("delivery_days_max") for row in offers
                if row.get("delivery_days_max") is not None]
    delivery_actual = _mean(actual)
    delivery_promised = _mean(promised)

    subs = rules.reliability_subscores(
        rating=_mean(ratings), reviews=sum(reviews) if reviews else None,
        stock_ratio=stock_ratio, price_cv=price_cv,
        completeness=data_completeness, freshness=freshness_value,
        delivery_actual=delivery_actual, delivery_promised=delivery_promised)
    aggregate = rules.aggregate_reliability(subs)

    confidences = [obs.get("confidence") for obs in observations
                   if obs.get("confidence") is not None]
    confidence = _mean(confidences)
    if confidence is not None and freshness_value is not None:
        confidence = round(confidence * freshness_value, 4)

    reasons = []
    reasons.append(
        f"Couverture des critères de fiabilité : "
        f"{aggregate['coverage'] * 100:.0f} %.")
    if aggregate["score"] is None:
        reasons.append("Aucun score numérique : moins de 50 % des critères "
                       "sont vérifiés.")
    else:
        reasons.append(f"Score de fiabilité {aggregate['score']:.2f}/100, "
                       "calculé sur les critères disponibles.")
    for name in aggregate["missing"]:
        reasons.append(f"{rules.RELIABILITY_LABELS[name]} : non vérifié.")
    if delivery_actual is None:
        reasons.append("Aucun délai réellement observé : le critère livraison "
                       "reste non vérifié.")
    reasons.append("Ce score évalue le fournisseur, pas la demande du produit.")

    missing = [{"criterion": name, "label": rules.RELIABILITY_LABELS[name]}
               for name in aggregate["missing"]]
    result = {
        "engine_version": rules.ENGINE_VERSION,
        "supplier_id": supplier_id,
        "supplier_product_id": offer_id,
        "score": aggregate["score"],
        "label": rules.label_for(aggregate["score"]),
        "coverage": aggregate["coverage"],
        "confidence": confidence,
        "freshness": freshness_value,
        "sub_scores": subs,
        "missing": missing,
        "reasons": reasons,
        "observed_at": max((row.get("last_checked_at") or "")
                           for row in offers) if offers else None,
    }
    if persist:
        repo.save_reliability(supplier_id, offer_id, result)
    return result


def reliability_for(supplier_id: int, offer_id: int | None = None) -> dict:
    return compute_reliability(supplier_id, offer_id, persist=True)


# --------------------------------------------------------------------------
# Prix / devises / watchlist
# --------------------------------------------------------------------------
def add_fx_rate(currency: str, rate, source: str, observed_at: str,
                notes: str = "", is_simulated: bool = False) -> int:
    return repo.save_fx_rate(currency, rate, source, observed_at,
                             notes=notes, is_simulated=is_simulated)


def stats() -> dict:
    data = repo.stats()
    data["adapters"] = adapter_catalog()
    return data


def watch_offer(offer_id: int, research_id: int | None = None,
                reason: str = "") -> int:
    return repo.watch(offer_id, research_id, reason)


def unwatch_offer(offer_id: int, research_id: int | None = None) -> None:
    repo.unwatch(offer_id, research_id)


def watchlist() -> list[dict]:
    return [enrich_offer(row) for row in repo.watchlist()]
