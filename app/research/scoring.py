"""Moteur de scoring pur : sous-scores, couverture, confiance, fraîcheur.

Ce module ne lit ni n'écrit en base. Il reçoit des valeurs et leur provenance,
et produit un résultat explicable. ``None`` signifie toujours « non vérifié ».
"""
from __future__ import annotations

from . import scoring_rules as rules


def _confidence_rows(rows: list[dict], now) -> tuple[float, float, float | None]:
    """Confiance de base, fraîcheur et âge maximal pour un critère."""
    if not rows:
        return 0.5, 0.0, None
    bases = []
    ages = []
    for row in rows:
        base = row.get("confidence")
        if base is None:
            base = row.get("reliability")
        base = 0.5 if base is None else float(base)
        bases.append(max(0.0, min(1.0, base)))
        age = rules.age_days(row.get("observed_at"), now)
        ages.append(age if age is not None else 9999.0)
    base_conf = sum(bases) / len(bases)
    max_age = max(ages)
    fresh = rules.freshness_factor(max_age)
    return round(base_conf, 4), fresh, max_age


def evaluate(data: dict, provenance: dict[str, list[dict]] | None = None,
             weights: dict | None = None, now=None,
             engine_version: str = rules.ENGINE_VERSION) -> dict:
    weights = weights or rules.WEIGHTS
    provenance = provenance or {}
    subscores = rules.compute_subscores(data)
    aggregate = rules.aggregate(subscores, weights)

    criterion_confidence: dict[str, float | None] = {}
    criterion_freshness: dict[str, float | None] = {}
    used_ages: list[float] = []
    for name in rules.CRITERIA:
        if subscores.get(name) is None:
            criterion_confidence[name] = None
            criterion_freshness[name] = None
            continue
        base, fresh, age = _confidence_rows(provenance.get(name) or [], now)
        criterion_confidence[name] = round(base * fresh, 4)
        criterion_freshness[name] = fresh
        if age is not None:
            used_ages.append(age)

    available = [name for name in rules.CRITERIA
                 if criterion_confidence.get(name) is not None]
    if available:
        available_weight = sum(weights[name] for name in available)
        confidence = sum(criterion_confidence[name] * weights[name]
                         for name in available) / available_weight
        freshness = min(criterion_freshness[name] or 0.0
                        for name in available)
        freshness_days = max(used_ages) if used_ages else None
    else:
        confidence = None
        freshness = None
        freshness_days = None

    stale = (aggregate["score"] is not None
             and freshness is not None
             and freshness < rules.STALE_FRESHNESS)

    if aggregate["score"] is None:
        status = "insufficient"
    elif stale:
        status = "stale"
    else:
        status = "scored"

    missing = []
    for name in aggregate["missing"]:
        missing.append({
            "criterion": name,
            "label": rules.CRITERIA_LABELS.get(name, name),
            "fields": list(rules.CRITERIA_FIELDS.get(name, ())),
            "weight": weights.get(name, 0.0),
        })

    reasons = []
    reasons.append(
        f"Couverture pondérée : {aggregate['coverage'] * 100:.0f} % "
        f"(seuil minimal {rules.MIN_COVERAGE * 100:.0f} %).")
    if aggregate["score"] is None:
        reasons.append(
            "Aucun score numérique : les données disponibles ne couvrent pas "
            "au moins 50 % des pondérations.")
    else:
        reasons.append(
            f"Score global {aggregate['score']:.2f}/100, calculé sur "
            f"{len(available)} critère(s) disponible(s) avec pondérations "
            "renormalisées.")
        for item in aggregate["contributions"]:
            reasons.append(
                f"{item['label']} : {item['sub_score']:.2f}/100, "
                f"poids {item['normalized_weight'] * 100:.1f} %, "
                f"contribution {item['contribution']:.2f} points.")
    for item in missing:
        reasons.append(
            f"{item['label']} : non vérifié ({', '.join(item['fields'])}).")
    if confidence is not None:
        reasons.append(
            f"Confiance des données : {confidence * 100:.0f} % ; "
            f"fraîcheur {freshness * 100:.0f} %"
            + (f" ({freshness_days:.1f} jour(s))" if freshness_days is not None
               else "") + ".")
    if stale:
        reasons.append(
            "Score marqué obsolète : la donnée utilisée date de plus de 90 jours.")
    reasons.append(
        "Ce score est un indicateur de recherche, pas une garantie de ventes.")

    return {
        "engine_version": engine_version,
        "weights": dict(weights),
        "score": aggregate["score"],
        "label": rules.label_for(aggregate["score"]),
        "review_flag": rules.review_flag(aggregate["score"],
                                         aggregate["coverage"], confidence),
        "coverage": aggregate["coverage"],
        "confidence": None if confidence is None else round(confidence, 4),
        "freshness": None if freshness is None else round(freshness, 4),
        "freshness_days": freshness_days,
        "status": status,
        "sub_scores": subscores,
        "criterion_confidence": criterion_confidence,
        "criterion_freshness": criterion_freshness,
        "contributions": aggregate["contributions"],
        "missing": missing,
        "reasons": reasons,
        "disclaimer": "Indicateur de recherche, pas une garantie de ventes.",
    }


def explain_change(previous: dict | None, current: dict) -> dict:
    """Explique les écarts entre deux snapshots (ou l'absence d'historique)."""
    if previous is None:
        return {
            "first_score": True,
            "overall_delta": None,
            "coverage_delta": None,
            "confidence_delta": None,
            "criteria": [],
            "reasons": ["Premier score enregistré pour ce produit."],
        }
    before = previous.get("sub_scores") or {}
    after = current.get("sub_scores") or {}
    criteria = []
    reasons = []
    for name in rules.CRITERIA:
        old = before.get(name)
        new = after.get(name)
        if old is None and new is None:
            continue
        delta = None if (old is None or new is None) else round(new - old, 2)
        criteria.append({
            "criterion": name,
            "label": rules.CRITERIA_LABELS.get(name, name),
            "before": old,
            "after": new,
            "delta": delta,
        })
        if delta is None:
            reasons.append(
                f"{rules.CRITERIA_LABELS.get(name, name)} : donnée "
                f"{'ajoutée' if old is None else 'perdue'}.")
        elif abs(delta) >= 0.01:
            reasons.append(
                f"{rules.CRITERIA_LABELS.get(name, name)} : "
                f"{old:.2f} → {new:.2f} ({delta:+.2f}).")
    old_score = previous.get("score")
    new_score = current.get("score")
    overall = None if (old_score is None or new_score is None) \
        else round(new_score - old_score, 2)
    if overall is not None and abs(overall) >= 0.01:
        reasons.append(f"Score global : {old_score:.2f} → {new_score:.2f} "
                       f"({overall:+.2f}).")
    coverage = round((current.get("coverage") or 0)
                     - (previous.get("coverage") or 0), 4)
    confidence = None
    if (previous.get("confidence") is not None
            and current.get("confidence") is not None):
        confidence = round(current["confidence"] - previous["confidence"], 4)
    if not reasons:
        reasons.append("Aucune variation significative depuis le dernier score.")
    return {
        "first_score": False,
        "overall_delta": overall,
        "coverage_delta": coverage,
        "confidence_delta": confidence,
        "criteria": criteria,
        "reasons": reasons,
        "previous_created_at": previous.get("created_at"),
    }
