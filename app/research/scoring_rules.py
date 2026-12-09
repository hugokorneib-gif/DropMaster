"""Règles de scoring DROPMASTER — formules pures et versionnées.

Aucune dépendance base : ce module est déterministe et testable isolément.
Un sous-score vaut ``None`` quand la donnée nécessaire est absente.
"""
from __future__ import annotations

import math
from datetime import datetime

ENGINE_VERSION = "1.0.0"

WEIGHTS: dict[str, float] = {
    "demand": 0.25,
    "profitability": 0.25,
    "competition": 0.15,
    "supplier": 0.15,
    "delivery": 0.10,
    "advertising": 0.10,
}

CRITERIA = tuple(WEIGHTS.keys())

CRITERIA_LABELS = {
    "demand": "Demande",
    "profitability": "Rentabilité",
    "competition": "Concurrence",
    "supplier": "Qualité fournisseur",
    "delivery": "Livraison",
    "advertising": "Potentiel publicitaire",
}

CRITERIA_FIELDS = {
    "demand": ("sold",),
    "profitability": ("price", "cost"),
    "competition": ("advertisers",),
    "supplier": ("rating", "reviews"),
    "delivery": ("delivery_days",),
    "advertising": ("creative_sources",),
}

MIN_COVERAGE = 0.50
STALE_FRESHNESS = 0.5          # <= 90 jours
ALERT_DELTA = 5.0              # points de score
ANALYSIS_SCORE = 70.0
ANALYSIS_CONFIDENCE = 0.5

# <= 7 j : 1.0 ; <= 30 j : 0.8 ; <= 90 j : 0.5 ; <= 180 j : 0.2 ; au-delà : 0
FRESHNESS_BANDS = (
    (7, 1.0),
    (30, 0.8),
    (90, 0.5),
    (180, 0.2),
)


def clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


def score_demand(sold) -> float | None:
    """min(100, log10(sold + 1) / 4 * 100)."""
    if sold is None:
        return None
    value = float(sold)
    if value < 0:
        return None
    return round(clamp(math.log10(value + 1) / 4 * 100), 2)


def score_profitability(price, cost) -> float | None:
    """ratio = prix suggéré / coût livré ; (ratio - 1) / 2 * 100."""
    if price is None or cost is None:
        return None
    price = float(price)
    cost = float(cost)
    if cost <= 0:
        return None
    ratio = price / cost
    return round(clamp((ratio - 1) / 2 * 100), 2)


def score_competition(advertisers) -> float | None:
    """0 annonceur = 0 ; 2 à 10 = 100 ; > 20 = 20 ; interpolation."""
    if advertisers is None:
        return None
    count = float(advertisers)
    if count < 0:
        return None
    if count <= 0:
        return 0.0
    if count < 2:
        return round(count / 2 * 100, 2)
    if count <= 10:
        return 100.0
    if count <= 20:
        return round(100 - (count - 10) / 10 * 80, 2)
    return 20.0


def score_supplier(rating, reviews) -> float | None:
    """note / 5 * 70 + min(30, avis / 100 * 30)."""
    if rating is None or reviews is None:
        return None
    rating = float(rating)
    reviews = float(reviews)
    if rating < 0 or reviews < 0:
        return None
    base = clamp(rating, 0, 5) / 5 * 70
    volume = min(30.0, reviews / 100 * 30)
    return round(clamp(base + volume), 2)


def score_delivery(days) -> float | None:
    """<= 7 j = 100 ; <= 12 = 70 ; <= 20 = 30 ; > 20 = 0."""
    if days is None:
        return None
    days = float(days)
    if days < 0:
        return None
    if days <= 7:
        return 100.0
    if days <= 12:
        return 70.0
    if days <= 20:
        return 30.0
    return 0.0


def score_advertising(creative_sources) -> float | None:
    """Nombre de sources créatives actives (0 à 3) normalisé sur 100."""
    if creative_sources is None:
        return None
    sources = float(creative_sources)
    if sources < 0:
        return None
    return round(clamp(sources / 3 * 100), 2)


def compute_subscores(data: dict) -> dict[str, float | None]:
    return {
        "demand": score_demand(data.get("sold")),
        "profitability": score_profitability(data.get("price"), data.get("cost")),
        "competition": score_competition(data.get("advertisers")),
        "supplier": score_supplier(data.get("rating"), data.get("reviews")),
        "delivery": score_delivery(data.get("delivery_days")),
        "advertising": score_advertising(data.get("creative_sources")),
    }


def coverage_of(subscores: dict, weights: dict | None = None) -> float:
    weights = weights or WEIGHTS
    total = sum(float(w) for w in weights.values())
    available = sum(float(weights[name]) for name, value in subscores.items()
                    if value is not None and name in weights)
    return round(available / total, 4) if total else 0.0


def normalize_weights(weights: dict | None = None) -> dict[str, float]:
    weights = weights or WEIGHTS
    total = sum(float(w) for w in weights.values())
    if not total:
        return {}
    return {name: float(weight) / total for name, weight in weights.items()}


def aggregate(subscores: dict, weights: dict | None = None) -> dict:
    """Score pondéré avec renormalisation sur les seuls critères disponibles."""
    weights = weights or WEIGHTS
    available = {name: float(value) for name, value in subscores.items()
                 if value is not None and name in weights}
    coverage = coverage_of(subscores, weights)
    contributions = []
    score = None
    if coverage >= MIN_COVERAGE and available:
        available_weight = sum(weights[name] for name in available)
        score = sum(available[name] * weights[name] for name in available) \
            / available_weight
        score = round(score, 2)
        for name in CRITERIA:
            if name not in available:
                continue
            normalized = weights[name] / available_weight
            contributions.append({
                "criterion": name,
                "label": CRITERIA_LABELS.get(name, name),
                "sub_score": round(available[name], 2),
                "weight": round(weights[name], 4),
                "normalized_weight": round(normalized, 4),
                "contribution": round(available[name] * normalized, 2),
            })
    missing = [name for name in CRITERIA if subscores.get(name) is None]
    return {
        "score": score,
        "coverage": round(coverage, 4),
        "available": list(available.keys()),
        "missing": missing,
        "contributions": contributions,
    }


def freshness_factor(age_days: float | None) -> float:
    if age_days is None:
        return 0.0
    age = max(0.0, float(age_days))
    for limit, factor in FRESHNESS_BANDS:
        if age <= limit:
            return factor
    return 0.0


def parse_timestamp(value) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=None)
    text = str(value).strip()
    if not text:
        return None
    text = text.replace("Z", "+00:00")
    for parser in (
        lambda t: datetime.fromisoformat(t),
        lambda t: datetime.strptime(t, "%Y-%m-%d %H:%M:%S"),
        lambda t: datetime.strptime(t, "%Y-%m-%d"),
    ):
        try:
            parsed = parser(text)
        except ValueError:
            continue
        return parsed if parsed.tzinfo else parsed
    return None


def age_days(observed_at, now: datetime | None = None) -> float | None:
    observed = parse_timestamp(observed_at)
    if observed is None:
        return None
    if now is None:
        now = datetime.now(observed.tzinfo) if observed.tzinfo else datetime.now()
    if (now.tzinfo is None) != (observed.tzinfo is None):
        now = now.replace(tzinfo=None)
        observed = observed.replace(tzinfo=None)
    delta = now - observed
    return round(max(0.0, delta.total_seconds() / 86400), 2)


def label_for(score: float | None) -> str:
    if score is None:
        return "Score indisponible"
    if score >= 80:
        return "Potentiel élevé"
    if score >= 60:
        return "Potentiel intéressant"
    if score >= 40:
        return "Potentiel moyen"
    return "Potentiel faible"


def review_flag(score, coverage, confidence) -> str:
    """Priorisation explicite : ne remplace pas une décision humaine."""
    if score is None:
        return "Données insuffisantes"
    if score >= ANALYSIS_SCORE and (coverage or 0) >= MIN_COVERAGE \
            and (confidence or 0) >= ANALYSIS_CONFIDENCE:
        return "Mérite une analyse approfondie"
    if score >= ANALYSIS_SCORE:
        return "Score élevé, confiance à renforcer"
    if score < 40:
        return "Priorité faible"
    return "À surveiller"
