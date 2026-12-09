"""Accès base du scoring : collecte des observations, historique, filtres."""
from __future__ import annotations

import json

from .. import db
from . import scoring_rules as rules


def _json_load(text, default):
    if not text:
        return default
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return default


def _num(value):
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def version_info() -> dict:
    row = db.one(
        """SELECT * FROM scoring_versions WHERE is_active = 1
           ORDER BY id DESC LIMIT 1""")
    if row is None:
        return {"version": rules.ENGINE_VERSION, "weights": dict(rules.WEIGHTS),
                "description": "version par défaut"}
    weights = _json_load(row["weights"], dict(rules.WEIGHTS))
    return {"version": row["version"], "weights": weights,
            "description": row["description"], "id": row["id"],
            "created_at": row["created_at"]}


def list_versions() -> list[dict]:
    return [dict(r) for r in db.query(
        "SELECT * FROM scoring_versions ORDER BY id DESC")]


def _pseudo_row(research: dict, value) -> dict:
    return {
        "field": "record",
        "value_num": value,
        "observed_at": research.get("last_observed_at")
        or research.get("updated_at") or research.get("created_at"),
        "confidence": research.get("confidence"),
        "reliability": research.get("source_reliability"),
        "is_simulated": research.get("source_simulated"),
        "source_name": research.get("source_name"),
        "source_key": research.get("source_key"),
    }


def research_row(research_id: int) -> dict | None:
    row = db.one(
        """SELECT rp.*, s.key AS source_key, s.name AS source_name,
                  s.reliability AS source_reliability,
                  s.is_simulated AS source_simulated
           FROM research_products rp
           LEFT JOIN data_sources s ON s.id = rp.source_id
           WHERE rp.id = ?""",
        (research_id,))
    return dict(row) if row else None


def latest_observation_map(research_id: int) -> dict[str, dict]:
    rows = db.query(
        """SELECT o.*, s.key AS source_key, s.name AS source_name,
                  s.reliability AS source_reliability
           FROM research_observations o
           LEFT JOIN data_sources s ON s.id = o.source_id
           WHERE o.research_product_id = ?
           ORDER BY o.observed_at DESC, o.id DESC""",
        (research_id,))
    latest: dict[str, dict] = {}
    for row in rows:
        if row["field"] not in latest:
            latest[row["field"]] = dict(row)
    return latest


FIELD_OBS_NAMES = {
    "sold": ("sold", "sales", "sold_count"),
    "price": ("suggested_price", "price", "retail_price"),
    "cost": ("cost", "purchase_price", "supplier_price"),
    "advertisers": ("advertisers", "advertiser_count"),
    "rating": ("rating", "note"),
    "reviews": ("reviews", "reviews_count"),
    "delivery_days": ("delivery_days", "delivery_days_max", "delivery_max"),
    "creative_sources": ("creative_sources", "active_sources"),
}

FIELD_FALLBACK_COLUMNS = {
    "sold": "sold",
    "price": "suggested_price",
    "cost": "cost",
    "rating": "rating",
    "reviews": "reviews",
}


def gather(research_id: int) -> dict:
    """Valeurs disponibles + provenance, sans jamais inventer une valeur."""
    research = research_row(research_id)
    if research is None:
        raise ValueError("produit de recherche introuvable")
    latest = latest_observation_map(research_id)
    provenance: dict[str, list[dict]] = {name: [] for name in rules.CRITERIA}
    data: dict = {}

    def take_logical(logical: str):
        for field in FIELD_OBS_NAMES.get(logical, (logical,)):
            row = latest.get(field)
            if row is None:
                continue
            value = _num(row.get("value_num"))
            if value is None:
                value = _num(row.get("value_text"))
            if value is not None:
                return value, row
        column = FIELD_FALLBACK_COLUMNS.get(logical)
        fallback = research.get(column) if column else None
        value = _num(fallback)
        if value is None:
            return None, None
        return value, _pseudo_row(research, value)

    for criterion, fields in rules.CRITERIA_FIELDS.items():
        for logical in fields:
            value, row = take_logical(logical)
            if value is not None:
                data[logical] = value
                provenance[criterion].append(row or _pseudo_row(research, value))

    # Coût livré = coût + port, si le port est explicitement observé.
    shipping, ship_row = take_logical("shipping")
    if shipping is not None and data.get("cost") is not None:
        data["cost"] = round(data["cost"] + shipping, 4)
        provenance["profitability"].append(ship_row)

    # Données publicitaires optionnelles : le champ explicite prime.
    if "advertisers" not in data:
        signal = _json_load(research.get("ads_signal"), {})
        if isinstance(signal, dict):
            count = signal.get("advertisers")
            if count is None and signal:
                values = [v for v in signal.values()
                          if isinstance(v, (int, float))]
                count = sum(values) if values else None
            if count is not None:
                data["advertisers"] = float(count)
                provenance["competition"].append(
                    _pseudo_row(research, float(count)))
    if "creative_sources" not in data:
        signal = _json_load(research.get("ads_signal"), {})
        if isinstance(signal, dict):
            count = signal.get("creative_sources")
            if count is None and signal:
                count = len([v for v in signal.values()
                             if isinstance(v, (int, float)) and v > 0])
            if count is not None:
                data["creative_sources"] = float(count)
                provenance["advertising"].append(
                    _pseudo_row(research, float(count)))

    return {"research": research, "data": data, "provenance": provenance,
            "version": version_info()}


def _row_to_score(row) -> dict | None:
    if row is None:
        return None
    item = dict(row)
    item["sub_scores"] = _json_load(item.get("sub_scores"), {})
    item["contributions"] = _json_load(item.get("contributions"), [])
    item["missing"] = _json_load(item.get("missing"), [])
    item["explanation"] = _json_load(item.get("explanation"), {})
    item["weights"] = _json_load(item.get("weights"), {})
    return item


def get_latest(research_id: int) -> dict | None:
    return _row_to_score(db.one(
        """SELECT * FROM research_scores WHERE research_product_id = ?
           ORDER BY id DESC LIMIT 1""", (research_id,)))


def history(research_id: int, limit: int = 50) -> list[dict]:
    rows = db.query(
        """SELECT * FROM research_scores WHERE research_product_id = ?
           ORDER BY id DESC LIMIT ?""", (research_id, limit))
    return [item for item in (_row_to_score(r) for r in rows) if item]


def _material_change(previous: dict | None, result: dict) -> bool:
    if previous is None:
        return True
    for key in ("score", "coverage", "confidence", "freshness", "status",
                "engine_version"):
        if previous.get(key) != result.get(key):
            return True
    if (previous.get("sub_scores") or {}) != (result.get("sub_scores") or {}):
        return True
    if (previous.get("missing") or []) != (result.get("missing") or []):
        return True
    return False


def save_score(research_id: int, result: dict, explanation: dict) -> dict:
    previous = get_latest(research_id)
    if not _material_change(previous, result):
        return {"saved": False, "previous": previous, "score": previous}
    score_id = db.execute(
        """INSERT INTO research_scores
               (research_product_id, engine_version, weights, score, coverage,
                confidence, freshness, freshness_days, sub_scores,
                contributions, missing, explanation, status, observed_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (research_id, result["engine_version"],
         json.dumps(result["weights"], sort_keys=True),
         result["score"], result["coverage"], result["confidence"],
         result["freshness"], result["freshness_days"],
         json.dumps(result["sub_scores"], sort_keys=True),
         json.dumps(result["contributions"], sort_keys=True),
         json.dumps(result["missing"], sort_keys=True),
         json.dumps({"reasons": result.get("reasons", []),
                     "change": explanation,
                     "disclaimer": result.get("disclaimer")},
                    ensure_ascii=False),
         result["status"], result.get("observed_at")))
    score = get_latest(research_id)
    return {"saved": True, "previous": previous, "score": score,
            "score_id": score_id}


def latest_scores() -> list[dict]:
    rows = db.query(
        """SELECT rs.*, rp.title, rp.status AS research_status,
                  rp.cost, rp.suggested_price, rp.url,
                  s.name AS source_name, s.is_simulated AS source_simulated
           FROM research_scores rs
           JOIN (SELECT research_product_id, MAX(id) AS mid
                 FROM research_scores GROUP BY research_product_id) latest
             ON latest.mid = rs.id
           JOIN research_products rp ON rp.id = rs.research_product_id
           LEFT JOIN data_sources s ON s.id = rp.source_id
           ORDER BY (rs.score IS NULL), rs.score DESC, rs.id DESC""")
    return [item for item in (_row_to_score(r) for r in rows) if item]


def list_scored(*, q: str = "", min_score=None, max_score=None,
                min_confidence=None, stale: bool = False,
                insufficient: bool = False, limit: int = 300) -> list[dict]:
    items = latest_scores()
    result = []
    needle = (q or "").strip().lower()
    for item in items:
        if needle and needle not in (item.get("title") or "").lower():
            continue
        if min_score is not None and (item.get("score") is None
                                      or item["score"] < float(min_score)):
            continue
        if max_score is not None and (item.get("score") is None
                                      or item["score"] > float(max_score)):
            continue
        if min_confidence is not None:
            if (item.get("confidence") is None
                    or item["confidence"] < float(min_confidence)):
                continue
        if stale and item.get("status") != "stale":
            continue
        if insufficient and item.get("status") != "insufficient":
            continue
        result.append(item)
        if len(result) >= limit:
            break
    return result


def compare(research_ids: list[int]) -> list[dict]:
    items = []
    for rid in research_ids:
        research = research_row(rid)
        if research is None:
            continue
        score = get_latest(rid) or {}
        items.append({
            "research_id": rid,
            "title": research.get("title"),
            "source_name": research.get("source_name"),
            "status": score.get("status"),
            "score": score.get("score"),
            "coverage": score.get("coverage"),
            "confidence": score.get("confidence"),
            "freshness_days": score.get("freshness_days"),
            "sub_scores": score.get("sub_scores") or {},
            "engine_version": score.get("engine_version"),
            "created_at": score.get("created_at"),
        })
    return items


def all_research_ids() -> list[int]:
    return [int(r["id"]) for r in db.query(
        "SELECT id FROM research_products ORDER BY id")]


def unscored_ids() -> list[int]:
    rows = db.query(
        """SELECT rp.id FROM research_products rp
           WHERE NOT EXISTS (SELECT 1 FROM research_scores rs
                             WHERE rs.research_product_id = rp.id)
           ORDER BY rp.id""")
    return [int(r["id"]) for r in rows]
