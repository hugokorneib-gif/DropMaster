"""Regles pures du Trending Intelligence Engine (Sprint 4.4).

Aucun acces base, aucune invention : un `None` signifie « non comparable »
ou « non verifie ». Les metriques de nature differente ne sont jamais
additionnees ni comparees entre elles.
"""
from __future__ import annotations

import math
import re
import unicodedata
from datetime import datetime, timedelta, timezone

from . import scoring_rules

ENGINE_VERSION = "1.0.0"
RULES_VERSION = "1.0.0"

METRIC_TYPES: dict[str, dict] = {
    "sold_count": {"label": "Ventes declarees", "unit": "unites",
                   "higher_is_better": True},
    "search_volume": {"label": "Volume de recherches", "unit": "recherches",
                      "higher_is_better": True},
    "engagement": {"label": "Engagement", "unit": "interactions",
                   "higher_is_better": True},
    "advertising_activity": {"label": "Activite publicitaire",
                             "unit": "annonces", "higher_is_better": True},
    "gmv": {"label": "GMV", "unit": "EUR", "higher_is_better": True},
    "price": {"label": "Prix", "unit": "EUR", "higher_is_better": False},
    "supplier_availability": {"label": "Disponibilite fournisseur",
                              "unit": "ratio", "higher_is_better": True},
    "other": {"label": "Autre metrique documentee", "unit": "unite",
              "higher_is_better": True},
}
METRIC_PRIORITY = ("search_volume", "sold_count", "engagement",
                   "advertising_activity", "gmv", "price",
                   "supplier_availability", "other")

METRIC_ALIASES = {
    "sales": "sold_count", "sold": "sold_count", "ventes": "sold_count",
    "orders": "sold_count", "commandes": "sold_count",
    "searches": "search_volume", "search": "search_volume",
    "recherches": "search_volume", "search_interest": "search_volume",
    "interactions": "engagement", "engagement_rate": "engagement",
    "ads": "advertising_activity", "advertising": "advertising_activity",
    "annonces": "advertising_activity", "creative_count": "advertising_activity",
    "revenue": "gmv", "chiffre_affaires": "gmv", "ca": "gmv",
    "selling_price": "price", "prix": "price",
    "availability": "supplier_availability", "stock": "supplier_availability",
    "disponibilite": "supplier_availability",
}

CLASSIFICATIONS = ("emerging", "growing", "peak", "declining", "dormant",
                   "insufficient")
CLASSIFICATION_LABELS = {
    "emerging": "Emergente",
    "growing": "En progression",
    "peak": "Populaire / pic",
    "declining": "En declin",
    "dormant": "Dormante",
    "insufficient": "Donnees insuffisantes",
}
STATUS_LABELS = {
    "ok": "Fiable",
    "provisional": "Provisoire",
    "insufficient": "Insuffisant",
    "stale": "Obsolete",
}

DEFAULT_THRESHOLDS: dict = {
    "min_observations": 3,
    "min_confidence": 0.50,
    "hysteresis_snapshots": 2,
    "stale_days": 90,
    "inactive_days": 30,
    "windows": {"24h": 1, "7d": 7, "30d": 30, "90d": 90},
    "emerging": {"min_growth_7d": 15.0, "min_acceleration": 5.0,
                 "min_growth_30d": 0.0},
    "growing": {"min_growth_30d": 10.0, "min_growth_7d": 10.0},
    "peak": {"min_growth_30d": 25.0, "max_growth_7d": 5.0},
    "declining": {"max_growth_30d": -10.0, "max_growth_7d": -10.0},
    "dormant": {"max_abs_growth_30d": 5.0},
    "alerts": {"acceleration_delta": 10.0, "score_drop": 5.0,
               "competition_saturated": True},
}

EMERGING_WEIGHTS = {
    "growth": 0.35,
    "acceleration": 0.20,
    "confidence": 0.15,
    "competition": 0.10,
    "margin": 0.10,
    "supplier": 0.10,
}
EMERGING_LABELS = {
    "growth": "Progression 7 jours",
    "acceleration": "Acceleration",
    "confidence": "Confiance des donnees",
    "competition": "Concurrence",
    "margin": "Marge potentielle",
    "supplier": "Fournisseur disponible",
}
MIN_COVERAGE = 0.50


def clamp(value, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, float(value)))


def norm(value) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(char for char in text if not unicodedata.combining(char))
    text = text.lower()
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def metric_type(value) -> str | None:
    key = norm(value).replace(" ", "_")
    if key in METRIC_TYPES:
        return key
    return METRIC_ALIASES.get(key)


def metric_label(value: str | None) -> str:
    return METRIC_TYPES.get(value or "", {}).get("label", "Metrique inconnue")


def default_unit(value: str) -> str:
    return METRIC_TYPES.get(value, {}).get("unit", "unite")


def utc_datetime(value) -> datetime | None:
    """Normalise en UTC aware. Une date seule est interpretee comme UTC."""
    parsed = scoring_rules.parse_timestamp(value)
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def utc_iso(value) -> str | None:
    parsed = utc_datetime(value)
    if parsed is None:
        return None
    return parsed.strftime("%Y-%m-%d %H:%M:%S")


def growth_pct(current, previous) -> float | None:
    if current is None or previous is None:
        return None
    try:
        current = float(current)
        previous = float(previous)
    except (TypeError, ValueError):
        return None
    if previous == 0:
        return None
    return round((current - previous) / previous * 100, 2)


def growth_reason(current, previous) -> str:
    if previous is None:
        return "comparaison impossible : aucune observation de reference"
    if float(previous) == 0:
        return "comparaison impossible : valeur de reference nulle"
    return ""


def coefficient_of_variation(values: list) -> float | None:
    clean = [float(value) for value in values if value is not None]
    if len(clean) < 2:
        return None
    mean = sum(clean) / len(clean)
    if mean <= 0:
        return None
    variance = sum((value - mean) ** 2 for value in clean) / len(clean)
    return round(math.sqrt(variance) / mean, 4)


def volatility_of(observations: list[dict]) -> float | None:
    values = [row.get("value") for row in observations]
    return coefficient_of_variation(values)


def _windows(thresholds: dict) -> dict[str, int]:
    return dict(thresholds.get("windows") or DEFAULT_THRESHOLDS["windows"])


def primary_metric(observations: list[dict]) -> str | None:
    counts: dict[str, int] = {}
    for row in observations:
        counts[row["metric_type"]] = counts.get(row["metric_type"], 0) + 1
    for metric in METRIC_PRIORITY:
        if counts.get(metric):
            return metric
    return next(iter(counts), None)


def comparable_series(observations: list[dict], metric: str) -> tuple[list[dict], list[str]]:
    """Filtre une serie sur la derniere unite/devise connue.

    Des observations de meme metrique mais d'unite ou devise differente ne sont
    jamais comparees entre elles.
    """
    rows = [row for row in observations if row.get("metric_type") == metric]
    rows.sort(key=lambda row: (utc_datetime(row.get("observed_at"))
                               or datetime.min.replace(tzinfo=timezone.utc),
                               row.get("id") or 0))
    warnings: list[str] = []
    if not rows:
        return [], warnings
    latest = rows[-1]
    unit = latest.get("unit")
    currency = latest.get("currency")
    kept = []
    for row in rows:
        if (row.get("unit") or None) != (unit or None):
            warnings.append("Observation ignoree : unite differente.")
            continue
        if (row.get("currency") or None) != (currency or None):
            warnings.append("Observation ignoree : devise differente.")
            continue
        kept.append(row)
    return kept, warnings


def analyse_series(observations: list[dict], metric: str,
                   thresholds: dict | None = None) -> dict:
    thresholds = thresholds or DEFAULT_THRESHOLDS
    rows, warnings = comparable_series(observations, metric)
    if not rows:
        return {"metric_type": metric, "series": [], "warnings": warnings}
    latest = rows[-1]
    latest_at = utc_datetime(latest.get("observed_at"))
    result = {
        "metric_type": metric,
        "label": metric_label(metric),
        "unit": latest.get("unit"),
        "currency": latest.get("currency"),
        "series": rows,
        "current": latest.get("value"),
        "current_at": utc_iso(latest.get("observed_at")),
        "count": len(rows),
        "warnings": warnings,
        "windows": {},
        "growth": {},
        "reasons": {},
    }
    for name, days in _windows(thresholds).items():
        reference = None
        if latest_at is not None:
            cutoff = latest_at - timedelta(days=days)
            for row in rows:
                observed = utc_datetime(row.get("observed_at"))
                if observed is not None and observed <= cutoff:
                    reference = row
        if reference is None:
            result["growth"][name] = None
            result["reasons"][name] = growth_reason(
                latest.get("value"), None)
        else:
            result["growth"][name] = growth_pct(
                latest.get("value"), reference.get("value"))
            result["reasons"][name] = growth_reason(
                latest.get("value"), reference.get("value"))
        result["windows"][name] = {
            "days": days,
            "reference_value": None if reference is None else reference.get("value"),
            "reference_at": None if reference is None else utc_iso(
                reference.get("observed_at")),
            "growth_pct": result["growth"][name],
            "reason": result["reasons"][name],
        }
    result["acceleration"] = acceleration(
        result["growth"].get("7d"), result["growth"].get("30d"))
    result["volatility"] = volatility_of(rows)
    result["source_confidence"] = _mean(
        [row.get("confidence") if row.get("confidence") is not None
         else row.get("source_reliability") for row in rows])
    result["freshness"] = scoring_rules.freshness_factor(
        scoring_rules.age_days(latest.get("observed_at")))
    result["age_days"] = scoring_rules.age_days(latest.get("observed_at"))
    return result


def acceleration(short_growth, long_growth) -> float | None:
    if short_growth is None or long_growth is None:
        return None
    return round(float(short_growth) - float(long_growth), 2)


def _mean(values) -> float | None:
    clean = [float(value) for value in values if value is not None]
    if not clean:
        return None
    return sum(clean) / len(clean)


def confidence(series: dict, thresholds: dict | None = None) -> dict:
    thresholds = thresholds or DEFAULT_THRESHOLDS
    source = series.get("source_confidence")
    freshness = series.get("freshness") or 0.0
    count = int(series.get("count") or 0)
    available = len([name for name, value in (series.get("growth") or {}).items()
                     if value is not None])
    windows = len(_windows(thresholds))
    count_factor = min(1.0, count / 5)
    comparability = available / windows if windows else 0.0
    if source is None:
        return {"confidence": None, "source": None, "freshness": freshness,
                "count_factor": round(count_factor, 4),
                "comparability": round(comparability, 4),
                "provisional": True,
                "reason": "Aucune fiabilite de source verifiee."}
    value = (float(source) * float(freshness)
             * (0.4 + 0.6 * count_factor)
             * (0.5 + 0.5 * comparability))
    value = round(max(0.0, min(1.0, value)), 4)
    reasons = []
    if value < thresholds.get("min_confidence", 0.5):
        reasons.append("Confiance provisoire : donnees ou comparabilite limitees.")
    if comparability < 0.5:
        reasons.append(f"{available} fenetre(s) comparable(s) sur {windows}.")
    if count < thresholds.get("min_observations", 3):
        reasons.append("Trop peu d'observations pour une tendance stable.")
    return {"confidence": value, "source": round(float(source), 4),
            "freshness": round(float(freshness), 4),
            "count_factor": round(count_factor, 4),
            "comparability": round(comparability, 4),
            "provisional": value < thresholds.get("min_confidence", 0.5),
            "reasons": reasons}


def classify(*, observations_count: int, growth: dict, acceleration_value,
             confidence_value, age_days, competition: str | None,
             thresholds: dict | None = None) -> dict:
    thresholds = thresholds or DEFAULT_THRESHOLDS
    min_obs = int(thresholds.get("min_observations", 3))
    emerging = thresholds.get("emerging") or {}
    growing = thresholds.get("growing") or {}
    peak = thresholds.get("peak") or {}
    declining = thresholds.get("declining") or {}
    dormant = thresholds.get("dormant") or {}
    g7 = growth.get("7d")
    g30 = growth.get("30d")
    reasons: list[str] = []
    if observations_count < min_obs:
        return {"state": "insufficient", "reasons": [
            f"{observations_count} observation(s) : minimum {min_obs}."]}
    if age_days is not None and age_days > thresholds.get("stale_days", 90):
        return {"state": "dormant", "reasons": [
            f"Derniere observation vieille de {age_days:.0f} jours."]}
    if g30 is None and g7 is None:
        return {"state": "insufficient", "reasons": [
            "Aucune fenetre de comparaison exploitable."]}
    if g30 is not None and g30 >= peak.get("min_growth_30d", 25) \
            and g7 is not None and g7 <= peak.get("max_growth_7d", 5):
        return {"state": "peak", "reasons": [
            f"Forte croissance 30 j ({g30:+.1f} %) mais essoufflement 7 j "
            f"({g7:+.1f} %)."]}
    if (g7 is not None and g7 >= emerging.get("min_growth_7d", 15)
            and acceleration_value is not None
            and acceleration_value >= emerging.get("min_acceleration", 5)
            and (g30 is None or g30 >= emerging.get("min_growth_30d", 0))
            and competition != "saturated"
            and (confidence_value or 0) >= thresholds.get("min_confidence", 0.5)):
        reasons.append(f"Progression 7 j {g7:+.1f} %.")
        reasons.append(f"Acceleration {acceleration_value:+.1f} points.")
        return {"state": "emerging", "reasons": reasons}
    if ((g30 is not None and g30 >= growing.get("min_growth_30d", 10))
            or (g7 is not None and g7 >= growing.get("min_growth_7d", 10))
            or (g30 is not None and g30 > 0)
            or (g7 is not None and g7 > 0)):
        return {"state": "growing", "reasons": [
            f"Progression documentee (7 j {g7 if g7 is None else format(g7, '+.1f')} %, "
            f"30 j {g30 if g30 is None else format(g30, '+.1f')} %)."]}
    if ((g30 is not None and g30 <= declining.get("max_growth_30d", -10))
            or (g7 is not None and g7 <= declining.get("max_growth_7d", -10))):
        return {"state": "declining", "reasons": [
            f"Baisse documentee (7 j {g7 if g7 is None else format(g7, '+.1f')} %, "
            f"30 j {g30 if g30 is None else format(g30, '+.1f')} %)."]}
    flat = g30 if g30 is not None else g7
    if flat is not None and abs(flat) <= dormant.get("max_abs_growth_30d", 5):
        return {"state": "dormant", "reasons": [
            f"Variation plate ({flat:+.1f} %) et pas d'acceleration."]}
    return {"state": "growing", "reasons": ["Progression moderee."]}


def emerging_subscores(*, growth_7d, acceleration_value, confidence_value,
                       competition, margin_pct, supplier_available) -> dict:
    scores: dict[str, float | None] = {}
    scores["growth"] = None if growth_7d is None else round(
        clamp(50 + float(growth_7d) * 1.5), 2)
    scores["acceleration"] = None if acceleration_value is None else round(
        clamp(50 + float(acceleration_value) * 2), 2)
    scores["confidence"] = (None if confidence_value is None
                            else round(clamp(float(confidence_value) * 100), 2))
    if competition is None:
        scores["competition"] = None
    elif competition == "saturated":
        scores["competition"] = 20.0
    else:
        scores["competition"] = 100.0
    scores["margin"] = (None if margin_pct is None
                        else round(clamp(float(margin_pct) / 50 * 100), 2))
    if supplier_available is None:
        scores["supplier"] = None
    else:
        scores["supplier"] = 100.0 if supplier_available else 0.0
    return scores


def aggregate_emerging(subs: dict) -> dict:
    available = {name: float(value) for name, value in subs.items()
                 if value is not None}
    total = sum(EMERGING_WEIGHTS.values())
    coverage = sum(EMERGING_WEIGHTS[name] for name in available) / total \
        if total else 0.0
    score = None
    if coverage >= MIN_COVERAGE and available:
        weight = sum(EMERGING_WEIGHTS[name] for name in available)
        score = round(sum(available[name] * EMERGING_WEIGHTS[name]
                          for name in available) / weight, 2)
    return {"score": score, "coverage": round(coverage, 4),
            "missing": [name for name in EMERGING_WEIGHTS
                        if name not in available]}


def trend_quality(series_list: list[dict], thresholds: dict | None = None) -> dict:
    thresholds = thresholds or DEFAULT_THRESHOLDS
    windows = len(_windows(thresholds))
    available = 0
    total = 0
    for series in series_list:
        total += 1
        available += len([value for value in (series.get("growth") or {}).values()
                          if value is not None])
    maximum = total * windows if total else 0
    return {"series": total, "comparable_windows": available,
            "maximum_windows": maximum,
            "ratio": round(available / maximum, 4) if maximum else 0.0}


def build_snapshot(*, observations: list[dict], research: dict | None,
                   supplier_available: bool | None,
                   thresholds: dict, engine_version: str = ENGINE_VERSION,
                   rules_version: str = RULES_VERSION) -> dict:
    """Construit un snapshot complet a partir d'observations brutes."""
    primary = primary_metric(observations)
    if primary is None:
        return {
            "engine_version": engine_version, "rules_version": rules_version,
            "classification": "insufficient", "status": "insufficient",
            "confidence": None, "freshness": 0.0, "coverage": 0.0,
            "observations_count": 0, "primary_metric": None,
            "growth_24h": None, "growth_7d": None, "growth_30d": None,
            "growth_90d": None, "acceleration": None, "volatility": None,
            "emerging_score": None, "opportunity_score": None,
            "metrics": {}, "evidence": [], "warnings": ["Aucune observation."],
            "reasons": ["Aucune observation de tendance."],
        }
    analysed = []
    for metric in METRIC_PRIORITY:
        if any(row.get("metric_type") == metric for row in observations):
            analysed.append(analyse_series(observations, metric, thresholds))
    primary_series = next(
        (series for series in analysed
         if series.get("metric_type") == primary), None)
    if primary_series is None:
        primary_series = analyse_series(observations, primary, thresholds)
    confidence_data = confidence(primary_series, thresholds)
    growth = primary_series.get("growth") or {}
    accel = primary_series.get("acceleration")
    age_days = primary_series.get("age_days")
    competition = (research or {}).get("competition")
    margin_pct = None
    if research and research.get("suggested_price") and research.get("cost") is not None:
        try:
            price = float(research["suggested_price"])
            cost = float(research["cost"])
            if price > 0:
                margin_pct = round((price - cost) / price * 100, 2)
        except (TypeError, ValueError):
            margin_pct = None
    classification = classify(
        observations_count=len(observations), growth=growth,
        acceleration_value=accel,
        confidence_value=confidence_data.get("confidence"),
        age_days=age_days, competition=competition, thresholds=thresholds)
    subs = emerging_subscores(
        growth_7d=growth.get("7d"), acceleration_value=accel,
        confidence_value=confidence_data.get("confidence"),
        competition=competition, margin_pct=margin_pct,
        supplier_available=supplier_available)
    emerging = aggregate_emerging(subs)
    quality = trend_quality(analysed, thresholds)
    max_obs = max((series.get("count") or 0) for series in analysed) if analysed else 0
    coverage = min(1.0, max_obs / 5) * 0.5 + quality["ratio"] * 0.5
    stale = age_days is None or age_days > thresholds.get("stale_days", 90)
    if len(observations) < thresholds.get("min_observations", 3):
        status = "insufficient"
    elif stale:
        status = "stale"
    elif confidence_data.get("provisional"):
        status = "provisional"
    else:
        status = "ok"
    warnings = list(primary_series.get("warnings") or [])
    if growth.get("7d") is None:
        warnings.append("Croissance 7 j non comparable.")
    if growth.get("30d") is None:
        warnings.append("Croissance 30 j non comparable.")
    if margin_pct is None:
        warnings.append("Marge potentielle non verifiee.")
    if supplier_available is None:
        warnings.append("Disponibilite fournisseur non verifiee.")
    if competition is None:
        warnings.append("Niveau de concurrence non verifie.")
    evidence = []
    for series in analysed:
        evidence.append({
            "metric_type": series["metric_type"],
            "label": series.get("label"),
            "unit": series.get("unit"),
            "currency": series.get("currency"),
            "current": series.get("current"),
            "current_at": series.get("current_at"),
            "count": series.get("count"),
            "growth": series.get("growth"),
            "acceleration": series.get("acceleration"),
            "volatility": series.get("volatility"),
            "source_confidence": series.get("source_confidence"),
            "freshness": series.get("freshness"),
        })
    return {
        "engine_version": engine_version,
        "rules_version": rules_version,
        "classification": classification["state"],
        "classification_reasons": classification["reasons"],
        "status": status,
        "confidence": confidence_data.get("confidence"),
        "confidence_detail": confidence_data,
        "freshness": primary_series.get("freshness"),
        "coverage": round(max(0.0, min(1.0, coverage)), 4),
        "observations_count": len(observations),
        "primary_metric": primary,
        "growth_24h": growth.get("24h"),
        "growth_7d": growth.get("7d"),
        "growth_30d": growth.get("30d"),
        "growth_90d": growth.get("90d"),
        "acceleration": accel,
        "volatility": primary_series.get("volatility"),
        "emerging_score": emerging["score"],
        "emerging_coverage": emerging["coverage"],
        "emerging_missing": emerging["missing"],
        "emerging_subscores": subs,
        "opportunity_score": (
            (research or {}).get("score")
            if (research or {}).get("score") is not None
            else emerging["score"]),
        "margin_pct": margin_pct,
        "supplier_available": supplier_available,
        "competition": competition,
        "metrics": {series["metric_type"]: series for series in analysed},
        "evidence": evidence,
        "warnings": warnings,
        "reasons": classification["reasons"],
        "quality": quality,
        "age_days": age_days,
        "is_emerging": classification["state"] == "emerging",
    }


def lifecycle_reason(snapshot: dict) -> str:
    reasons = snapshot.get("classification_reasons") or []
    return " ".join(reasons)[:600] or "Transition de cycle."
