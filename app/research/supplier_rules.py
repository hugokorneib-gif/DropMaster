"""Règles pures du Supplier Intelligence Engine (Sprint 4.3).

Déterministe, sans base de données. Un ``None`` signifie « non vérifié ».
Aucun taux de change, prix ou délai n'est inventé ici.
"""
from __future__ import annotations

import json
import math
import re
import unicodedata
from difflib import SequenceMatcher

ENGINE_VERSION = "1.0.0"

RELIABILITY_WEIGHTS: dict[str, float] = {
    "rating": 0.25,
    "volume": 0.15,
    "availability": 0.15,
    "price_stability": 0.15,
    "data_quality": 0.15,
    "delivery": 0.15,
}
RELIABILITY_LABELS = {
    "rating": "Note fournisseur",
    "volume": "Volume d'avis",
    "availability": "Disponibilité observée",
    "price_stability": "Stabilité des prix",
    "data_quality": "Qualité des données",
    "delivery": "Fiabilité des délais",
}
MIN_COVERAGE = 0.50
AMBIGUOUS_MAX = 0.85          # en dessous : validation humaine obligatoire
AUTO_MIN = 0.85
STALE_DAYS = 90
INACTIVE_DAYS = 60

PRICE_ALERT_PCT = 8.0
DELIVERY_ALERT_DAYS = 3
RATING_ALERT_DROP = 0.3
REPEATED_STOCKOUTS = 2

CRITERIA_ORDER = tuple(RELIABILITY_WEIGHTS)


def num(value) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def norm(value) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.lower()
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def similarity(left, right) -> float:
    a, b = norm(left), norm(right)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return SequenceMatcher(None, a, b).ratio()


def _variants_set(value) -> set[str]:
    if value is None or value == "":
        return set()
    data = value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return set()
        try:
            data = json.loads(text)
        except (TypeError, ValueError):
            data = [part.strip() for part in re.split(r"[,;|]", text) if part.strip()]
    tokens: set[str] = set()
    if isinstance(data, dict):
        for key, values in data.items():
            key_text = norm(key)
            if isinstance(values, (list, tuple, set)):
                for item in values:
                    token = f"{key_text}:{norm(item)}"
                    if token.strip(": "):
                        tokens.add(token)
            else:
                token = f"{key_text}:{norm(values)}"
                if token.strip(": "):
                    tokens.add(token)
    elif isinstance(data, (list, tuple, set)):
        for item in data:
            token = norm(item)
            if token:
                tokens.add(token)
    else:
        token = norm(data)
        if token:
            tokens.add(token)
    return tokens


def variants_compatible(left, right) -> tuple[bool | None, list[str]]:
    """None = indéterminé (une des deux listes absente)."""
    a, b = _variants_set(left), _variants_set(right)
    if not a or not b:
        return None, []
    common = sorted(a & b)
    if common:
        return True, common
    return False, sorted((a | b))[:12]


def _feature_tokens(value) -> set[str]:
    if not value:
        return set()
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            parsed = re.split(r"[,;|]", value)
    elif isinstance(value, dict):
        parsed = [f"{k} {v}" for k, v in value.items()]
    elif isinstance(value, (list, tuple, set)):
        parsed = list(value)
    else:
        parsed = [value]
    tokens = set()
    for item in parsed:
        text = norm(item)
        if text:
            tokens.update(token for token in text.split() if len(token) > 2)
    return tokens


def match_offers(research: dict, offer: dict) -> dict:
    """Compare une fiche de recherche à une offre fournisseur.

    Retourne une confiance 0..1, une décision et des raisons lisibles.
    Un titre identique seul ne suffit jamais à une fusion automatique.
    """
    reasons: list[str] = []
    matched: list[str] = []
    conflicts: list[str] = []
    confidence = 0.0

    title_sim = similarity(research.get("title"), offer.get("title"))
    if title_sim:
        confidence += 0.55 * title_sim
        matched.append("titre")
    reasons.append(f"Similarité de titre : {title_sim * 100:.0f} %.")

    for field, label, weight in (
        ("brand", "marque", 0.10),
        ("category", "catégorie", 0.07),
        ("dimensions", "dimensions", 0.06),
    ):
        left = research.get(field)
        right = offer.get(field)
        if left and right:
            if norm(left) == norm(right):
                confidence += weight
                matched.append(label)
                reasons.append(f"{label.capitalize()} identique.")
            elif field in ("brand", "category"):
                conflicts.append(f"{label} différente")
                reasons.append(f"{label.capitalize()} différente : "
                               f"« {left} » vs « {right} ».")

    if research.get("image_url") and offer.get("image_url") \
            and str(research["image_url"]).strip() == str(offer["image_url"]).strip():
        confidence += 0.10
        matched.append("image")
        reasons.append("Image identique.")

    research_features = _feature_tokens(research.get("features") or research.get("description"))
    offer_features = _feature_tokens(offer.get("features") or offer.get("raw"))
    if research_features and offer_features:
        common = research_features & offer_features
        if common:
            union = research_features | offer_features
            jaccard = len(common) / len(union)
            confidence += 0.12 * jaccard
            matched.append("caractéristiques")
            reasons.append(f"Caractéristiques communes : {len(common)}.")

    # Identifiants globaux : un GTIN identique est une preuve forte.
    research_gtin = norm(research.get("gtin"))
    offer_gtin = norm(offer.get("gtin"))
    if research_gtin and offer_gtin:
        if research_gtin == offer_gtin:
            confidence = max(confidence, 0.97)
            matched.append("GTIN")
            reasons.append("GTIN/EAN identique.")
        else:
            conflicts.append("GTIN différent")
            reasons.append("GTIN/EAN différent : produits probablement distincts.")
            confidence = min(confidence, 0.20)

    for field, label in (("sku", "SKU"), ("external_id", "identifiant source")):
        left = norm(research.get(field))
        right = norm(offer.get(field))
        if left and right and left == right:
            confidence = max(confidence, 0.92)
            matched.append(label)
            reasons.append(f"{label} identique.")

    research_barcode = norm(research.get("external_id"))
    if research_barcode and offer_gtin and research_barcode == offer_gtin:
        confidence = max(confidence, 0.94)
        matched.append("code-barres")

    compatible, variant_values = variants_compatible(
        research.get("variants"), offer.get("variants"))
    if compatible is True:
        confidence += 0.05
        matched.append("variantes")
        reasons.append("Variantes compatibles : "
                       + ", ".join(variant_values[:6]) + ".")
    elif compatible is False:
        conflicts.append("variantes incompatibles")
        reasons.append("Aucune variante commune : "
                       + ", ".join(variant_values[:8]) + ".")
        confidence = min(confidence, 0.45)

    confidence = round(max(0.0, min(1.0, confidence)), 4)
    if conflicts:
        decision = "suggested" if confidence >= 0.35 else "rejected"
        reasons.append("Correspondance incertaine : validation humaine requise.")
    elif confidence >= AUTO_MIN:
        decision = "auto"
        reasons.append("Correspondance automatique : identifiants et attributs concordants.")
    elif confidence >= 0.50:
        decision = "suggested"
        reasons.append("Correspondance probable : validation humaine requise.")
    else:
        decision = "rejected"
        reasons.append("Similarité insuffisante : aucune fusion automatique.")

    return {
        "match_confidence": confidence,
        "decision": decision,
        "reasons": reasons,
        "matched_fields": sorted(set(matched)),
        "conflicts": sorted(set(conflicts)),
    }


def landed_cost(offer: dict) -> dict:
    """Coût livré : uniquement les frais réellement connus.

    ``complete`` est faux si le port ou les frais obligatoires sont inconnus.
    """
    cost = num(offer.get("cost"))
    shipping = num(offer.get("shipping_cost")) \
        if int(offer.get("shipping_known") or 0) else None
    fees = num(offer.get("mandatory_fees")) \
        if int(offer.get("fees_known") or 0) else None
    flags: list[str] = []
    if cost is None:
        flags.append("prix produit inconnu")
    if shipping is None:
        flags.append("frais de livraison non vérifiés")
    if fees is None:
        flags.append("frais obligatoires non vérifiés")
    complete = cost is not None and shipping is not None and fees is not None
    known = None
    if cost is not None:
        known = cost
        if shipping is not None:
            known += shipping
        if fees is not None:
            known += fees
    return {
        "product_cost": cost,
        "shipping_cost": shipping,
        "mandatory_fees": fees,
        "known_total": None if known is None else round(known, 4),
        "complete": complete,
        "flags": flags,
    }


def stock_available(offer: dict) -> bool | None:
    stock = num(offer.get("stock"))
    if stock is None:
        return None
    return stock > 0


def staleness(observed_at, now=None) -> dict:
    from . import scoring_rules

    age = scoring_rules.age_days(observed_at, now)
    if age is None:
        return {"age_days": None, "freshness": 0.0, "stale": True}
    return {
        "age_days": age,
        "freshness": scoring_rules.freshness_factor(age),
        "stale": age > STALE_DAYS,
    }


# --------------------------------------------------------------------------
# Supplier Reliability Score
# --------------------------------------------------------------------------
def reliability_subscores(*, rating=None, reviews=None, stock_ratio=None,
                          price_cv=None, completeness=None, freshness=None,
                          delivery_actual=None, delivery_promised=None):
    subs: dict[str, float | None] = {}
    rating = num(rating)
    subs["rating"] = None if rating is None else round(
        max(0.0, min(5.0, rating)) / 5 * 100, 2)

    reviews = num(reviews)
    subs["volume"] = None if reviews is None else round(
        max(0.0, min(100.0, reviews / 100 * 100)), 2)

    subs["availability"] = None if stock_ratio is None else round(
        max(0.0, min(1.0, stock_ratio)) * 100, 2)

    if price_cv is None:
        subs["price_stability"] = None
    else:
        subs["price_stability"] = round(
            max(0.0, min(100.0, 100 - max(0.0, price_cv) * 250)), 2)

    if completeness is None:
        subs["data_quality"] = None
    else:
        factor = 1.0 if freshness is None else max(0.0, min(1.0, freshness))
        subs["data_quality"] = round(
            max(0.0, min(1.0, completeness)) * 100 * factor, 2)

    if delivery_actual is None:
        subs["delivery"] = None
    else:
        actual = max(0.0, float(delivery_actual))
        promised = num(delivery_promised)
        if promised and promised > 0:
            if actual <= promised:
                subs["delivery"] = 100.0
            else:
                late_pct = (actual - promised) / promised * 100
                subs["delivery"] = round(max(0.0, 100 - late_pct * 2), 2)
        else:
            # Sans délai annoncé, on note seulement la performance absolue.
            subs["delivery"] = round(max(0.0, 100 - max(0.0, actual - 7) * 5), 2)
    return subs


def coverage_of(subs: dict, weights=None) -> float:
    weights = weights or RELIABILITY_WEIGHTS
    total = sum(weights.values())
    available = sum(weights[name] for name, value in subs.items()
                    if value is not None and name in weights)
    return round(available / total, 4) if total else 0.0


def aggregate_reliability(subs: dict, weights=None) -> dict:
    weights = weights or RELIABILITY_WEIGHTS
    available = {name: float(value) for name, value in subs.items()
                 if value is not None and name in weights}
    coverage = coverage_of(subs, weights)
    score = None
    if coverage >= MIN_COVERAGE and available:
        total_weight = sum(weights[name] for name in available)
        score = round(sum(available[name] * weights[name]
                          for name in available) / total_weight, 2)
    missing = [name for name in CRITERIA_ORDER if subs.get(name) is None]
    return {"score": score, "coverage": coverage, "available": available,
            "missing": missing}


def label_for(score) -> str:
    if score is None:
        return "Fiabilité indisponible"
    if score >= 80:
        return "Fournisseur fiable"
    if score >= 60:
        return "Fiabilité correcte"
    if score >= 40:
        return "Fiabilité moyenne"
    return "Fiabilité faible"


def price_variation(previous_total, current_total) -> float | None:
    if previous_total is None or current_total is None:
        return None
    previous_total = float(previous_total)
    if previous_total <= 0:
        return None
    return round((float(current_total) - previous_total) / previous_total * 100, 2)


def coefficient_of_variation(values: list[float]) -> float | None:
    clean = [float(v) for v in values if v is not None]
    if len(clean) < 2:
        return None
    mean = sum(clean) / len(clean)
    if mean <= 0:
        return None
    variance = sum((value - mean) ** 2 for value in clean) / len(clean)
    return round(math.sqrt(variance) / mean, 4)


def best_offer(rows: list[dict]) -> dict | None:
    """Meilleure offre uniquement parmi les coûts livrés et devises complets."""
    eligible = [row for row in rows
                if row.get("landed_cost_eur") is not None
                and row.get("cost_complete")
                and row.get("fx_known")
                and row.get("stock_available") is not False]
    if not eligible:
        return None
    return min(eligible, key=lambda row: row["landed_cost_eur"])
