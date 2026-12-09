"""Acces base du Trending Intelligence Engine (Sprint 4.4)."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

from .. import db
from ..errors import redact
from ..importer import parse_csv
from . import trend_rules as rules


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _json(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _load(value, default):
    if not value:
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _safe_raw(raw) -> str | None:
    if raw is None:
        return None
    text = _json(raw) or ""
    return redact(text)[:20_000]


def _num(value):
    if value is None or value == "":
        return None
    text = str(value).strip().replace(" ", "").replace("\u202f", "")
    text = text.replace(",", ".")
    try:
        return float(text)
    except ValueError:
        return None


def source(key: str) -> dict | None:
    row = db.one("SELECT * FROM data_sources WHERE key = ?", (key,))
    return dict(row) if row else None


def sources() -> list[dict]:
    return [dict(row) for row in db.query(
        "SELECT * FROM data_sources ORDER BY key")]


def source_usage() -> list[dict]:
    rows = db.query(
        """SELECT s.key, s.name, s.kind, s.reliability, s.is_simulated,
                  s.status, COUNT(o.id) AS observations,
                  MAX(o.observed_at) AS last_observed_at
           FROM data_sources s
           LEFT JOIN trend_observations o ON o.source_id = s.id
           GROUP BY s.id ORDER BY observations DESC, s.key""")
    return [dict(row) for row in rows]


def product(product_id: int) -> dict | None:
    row = db.one("SELECT * FROM trend_products WHERE id = ?", (product_id,))
    return dict(row) if row else None


def product_by_title(title: str) -> dict | None:
    from app import research

    row = db.one("SELECT * FROM trend_products WHERE title_key = ?",
                 (research.title_key(title),))
    return dict(row) if row else None


def create_or_get_product(title: str, *, category=None, niche=None,
                          country=None, supplier_id=None, external_id=None,
                          source_key="manual", notes=None) -> tuple[int, bool]:
    from app import research

    title = (title or "").strip()
    if not title:
        raise ValueError("titre obligatoire")
    key = research.title_key(title)
    existing = db.one("SELECT * FROM trend_products WHERE title_key = ?", (key,))
    if existing:
        updates = []
        params = []
        for column, value in (("category", category), ("niche", niche),
                              ("country", country),
                              ("external_id", external_id),
                              ("notes", notes)):
            if value and not existing[column]:
                updates.append(f"{column} = ?")
                params.append(value)
        if supplier_id and not existing["supplier_id"]:
            updates.append("supplier_id = ?")
            params.append(int(supplier_id))
        if updates:
            updates.append("updated_at = ?")
            params.append(_now())
            params.append(existing["id"])
            db.execute(
                f"UPDATE trend_products SET {', '.join(updates)} WHERE id = ?",
                tuple(params))
        return int(existing["id"]), False
    src = source(source_key)
    product_id = db.execute(
        """INSERT INTO trend_products
               (title, title_key, external_id, category, niche, country,
                supplier_id, source_id, notes)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (title[:300], key, (external_id or "").strip() or None,
         (category or "").strip() or None, (niche or "").strip() or None,
         (country or "").strip() or None,
         int(supplier_id) if supplier_id else None,
         (src or {}).get("id"), (notes or "").strip() or None))
    return product_id, True


def record_observation(product_id: int, *, metric, value, unit=None,
                       currency=None, source_key="manual", observed_at=None,
                       period_start=None, period_end=None,
                       confidence=None, is_simulated=None, raw=None) -> dict:
    item = product(product_id)
    if item is None:
        raise ValueError("produit de tendance introuvable")
    metric = rules.metric_type(metric)
    if metric is None:
        raise ValueError("type de metrique non documente")
    number = _num(value)
    if number is None:
        raise ValueError("valeur numerique obligatoire")
    observed_at = rules.utc_iso(observed_at or _now())
    if observed_at is None:
        raise ValueError("date d'observation invalide")
    period_start = rules.utc_iso(period_start) if period_start else None
    period_end = rules.utc_iso(period_end) if period_end else None
    if period_start and period_end and period_start > period_end:
        raise ValueError("periode incoherente : debut apres fin")
    unit = (unit or rules.default_unit(metric)).strip()[:40]
    currency = (currency or "").strip().upper() or None
    if metric in ("gmv", "price") and not currency:
        currency = "EUR"
    if currency and metric not in ("gmv", "price", "other"):
        currency = None
    src = source(source_key)
    if src is None:
        raise ValueError("source inconnue")
    confidence = (float(src.get("reliability") or 0.5)
                  if confidence is None else float(confidence))
    confidence = max(0.0, min(1.0, confidence))
    simulated = (int(src.get("is_simulated") or 0)
                 if is_simulated is None else int(bool(is_simulated)))
    fingerprint = hashlib.sha1(json.dumps({
        "metric": metric, "value": number, "unit": unit, "currency": currency,
        "source": src.get("key"), "observed_at": observed_at,
        "period_start": period_start, "period_end": period_end,
    }, sort_keys=True).encode("utf-8")).hexdigest()
    existing = db.one(
        """SELECT id FROM trend_observations
           WHERE trend_product_id = ? AND fingerprint = ? LIMIT 1""",
        (product_id, fingerprint))
    if existing:
        return {"id": int(existing["id"]), "created": False,
                "metric_type": metric}
    observation_id = db.execute(
        """INSERT INTO trend_observations
               (trend_product_id, metric_type, value, unit, currency,
                source_id, observed_at, period_start, period_end, confidence,
                is_simulated, raw_json, fingerprint)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (product_id, metric, number, unit, currency, src.get("id"),
         observed_at, period_start, period_end, confidence, simulated,
         _safe_raw(raw if raw is not None else {
             "metric": metric, "value": number, "unit": unit,
             "currency": currency, "source": src.get("key")}),
         fingerprint))
    return {"id": observation_id, "created": True, "metric_type": metric}


def observations(product_id: int, metric: str | None = None,
                 limit: int = 500) -> list[dict]:
    clause = "AND o.metric_type = ?" if metric else ""
    params: list = [product_id]
    if metric:
        params.append(metric)
    params.append(limit)
    rows = db.query(
        f"""SELECT o.*, s.key AS source_key, s.name AS source_name,
                   s.reliability AS source_reliability
            FROM trend_observations o
            LEFT JOIN data_sources s ON s.id = o.source_id
            WHERE o.trend_product_id = ? {clause}
            ORDER BY o.observed_at ASC, o.id ASC LIMIT ?""",
        tuple(params))
    return [dict(row) for row in rows]


def latest_observations(limit: int = 20) -> list[dict]:
    rows = db.query(
        """SELECT o.*, s.key AS source_key, s.name AS source_name,
                  t.title, t.category
           FROM trend_observations o
           JOIN trend_products t ON t.id = o.trend_product_id
           LEFT JOIN data_sources s ON s.id = o.source_id
           ORDER BY o.observed_at DESC, o.id DESC LIMIT ?""", (limit,))
    return [dict(row) for row in rows]


def _open_import(kind: str, filename: str | None, total: int,
                 mapping=None) -> int:
    return db.execute(
        """INSERT INTO trend_imports(kind, filename, total, state, mapping)
           VALUES (?,?,?, 'running', ?)""",
        (kind, filename, total, _json(mapping)))


def _close_import(import_id: int, report: dict) -> None:
    db.execute(
        """UPDATE trend_imports
           SET created=?, updated=?, errors=?, state=?, message=?
           WHERE id=?""",
        (report["created"], report["updated"], report["errors"],
         report["state"], "; ".join(report["messages"][:5])[:1000],
         import_id))


def import_manual(values: dict) -> dict:
    import_id = _open_import("manual", None, 1)
    report = {"import_id": import_id, "total": 1, "created": 0,
              "updated": 0, "errors": 0, "messages": []}
    try:
        product_id, created = create_or_get_product(
            values.get("title"), category=values.get("category"),
            niche=values.get("niche"), country=values.get("country"),
            supplier_id=values.get("supplier_id"),
            external_id=values.get("external_id"),
            source_key=values.get("source_key") or "manual",
            notes=values.get("notes"))
        result = record_observation(
            product_id, metric=values.get("metric_type"),
            value=values.get("value"), unit=values.get("unit"),
            currency=values.get("currency"),
            source_key=values.get("source_key") or "manual",
            observed_at=values.get("observed_at"),
            period_start=values.get("period_start"),
            period_end=values.get("period_end"),
            confidence=values.get("confidence"),
            is_simulated=values.get("is_simulated"), raw=values)
        report["created" if result["created"] else "updated"] += 1
        report["product_id"] = product_id
        report["observation_id"] = result["id"]
        report["state"] = "done"
    except Exception as exc:
        report["errors"] = 1
        report["messages"].append(str(exc))
        report["state"] = "failed"
    _close_import(import_id, report)
    return report


TREND_SYNONYMS = {
    "title": ["title", "name", "nom", "produit", "product", "libelle"],
    "external_id": ["external_id", "id", "sku", "product_id", "item_id", "ref"],
    "category": ["category", "categorie", "catégorie", "type"],
    "niche": ["niche", "segment"],
    "country": ["country", "pays", "pays_cible", "market"],
    "metric_type": ["metric_type", "metric", "metrique", "métrique",
                    "indicator", "indicateur", "type_mesure"],
    "value": ["value", "valeur", "count", "nombre", "score"],
    "unit": ["unit", "unite", "unité"],
    "currency": ["currency", "devise"],
    "observed_at": ["observed_at", "date", "date_observation", "observed"],
    "period_start": ["period_start", "debut", "début", "start"],
    "period_end": ["period_end", "fin", "end", "periode_fin"],
    "confidence": ["confidence", "confiance", "fiabilite", "fiabilité"],
    "is_simulated": ["is_simulated", "simule", "simulé", "simulated"],
    "source_key": ["source", "source_key"],
    "supplier_id": ["supplier_id", "fournisseur_id"],
}


def _norm_header(value: str) -> str:
    return (value or "").strip().lower().replace("-", "_").replace(" ", "_")


def auto_map_trends(headers: list[str]) -> dict[str, str]:
    normed = {_norm_header(header): header for header in headers}
    mapping: dict[str, str] = {}
    for logical, aliases in TREND_SYNONYMS.items():
        for alias in aliases:
            if alias in normed:
                mapping[logical] = normed[alias]
                break
    return mapping


def import_csv(filename: str, data: bytes, mapping: dict | None = None,
               default_source: str = "csv") -> dict:
    headers, rows, delimiter = parse_csv(data)
    mapping = mapping or auto_map_trends(headers)
    missing = [field for field in ("title", "metric_type", "value")
               if field not in mapping]
    if missing:
        raise ValueError("colonnes obligatoires non mappees : "
                         + ", ".join(missing))
    import_id = _open_import("csv", filename, len(rows), mapping)
    report = {"import_id": import_id, "total": len(rows), "created": 0,
              "updated": 0, "errors": 0, "messages": []}
    for number, row in enumerate(rows, start=2):
        try:
            values = {}
            for logical, header in mapping.items():
                raw = row.get(header)
                values[logical] = raw.strip() if isinstance(raw, str) else raw
            source_key = values.get("source_key") or default_source
            if source_key not in ("manual", "csv", "supplier", "url",
                                  "trending", "ads"):
                raise ValueError("source non autorisee")
            simulated = values.get("is_simulated")
            if simulated in ("", None):
                simulated = None
            else:
                simulated = str(simulated).strip().lower() in (
                    "1", "true", "oui", "yes", "simule", "simulé")
            product_id, _ = create_or_get_product(
                values.get("title"), category=values.get("category"),
                niche=values.get("niche"), country=values.get("country"),
                supplier_id=values.get("supplier_id"),
                external_id=values.get("external_id"),
                source_key=source_key)
            result = record_observation(
                product_id, metric=values.get("metric_type"),
                value=values.get("value"), unit=values.get("unit"),
                currency=values.get("currency"), source_key=source_key,
                observed_at=values.get("observed_at"),
                period_start=values.get("period_start"),
                period_end=values.get("period_end"),
                confidence=_num(values.get("confidence")),
                is_simulated=simulated, raw=row)
            report["created" if result["created"] else "updated"] += 1
        except Exception as exc:
            report["errors"] += 1
            report["messages"].append(f"ligne {number}: {exc}")
    report["state"] = ("done" if report["errors"] == 0
                       else ("partial" if report["created"] or report["updated"]
                             else "failed"))
    _close_import(import_id, report)
    report["mapping"] = mapping
    report["delimiter"] = delimiter
    return report


def imports(limit: int = 50) -> list[dict]:
    return [dict(row) for row in db.query(
        "SELECT * FROM trend_imports ORDER BY id DESC LIMIT ?", (limit,))]


def versions() -> list[dict]:
    return [dict(row) for row in db.query(
        "SELECT * FROM trend_versions ORDER BY id DESC")]


def active_version() -> dict:
    row = db.one(
        "SELECT * FROM trend_versions WHERE is_active = 1 ORDER BY id DESC LIMIT 1")
    if row is None:
        row = db.one("SELECT * FROM trend_versions ORDER BY id DESC LIMIT 1")
    if row is None:
        return {"version": rules.RULES_VERSION,
                "thresholds": rules.DEFAULT_THRESHOLDS}
    item = dict(row)
    item["thresholds"] = _load(item.get("thresholds"), rules.DEFAULT_THRESHOLDS)
    return item


def latest_snapshot(product_id: int) -> dict | None:
    row = db.one(
        """SELECT * FROM trend_snapshots WHERE trend_product_id = ?
           ORDER BY id DESC LIMIT 1""", (product_id,))
    return _expand_snapshot(dict(row)) if row else None


def snapshot_history(product_id: int, limit: int = 50) -> list[dict]:
    rows = db.query(
        """SELECT * FROM trend_snapshots WHERE trend_product_id = ?
           ORDER BY id DESC LIMIT ?""", (product_id, limit))
    return [_expand_snapshot(dict(row)) for row in rows]


def _expand_snapshot(item: dict) -> dict:
    item["metrics"] = _load(item.get("metrics_json"), {})
    item["evidence"] = _load(item.get("evidence_json"), [])
    item["warnings"] = _load(item.get("warnings_json"), [])
    return item


def snapshot_fingerprint(observations: list[dict], rules_version: str,
                         classification: str | None = None) -> str:
    payload = {
        "rules": rules_version,
        "ids": [row.get("id") for row in observations],
        "values": [(row.get("metric_type"), row.get("value"),
                    row.get("unit"), row.get("currency"),
                    row.get("observed_at")) for row in observations],
        "classification": classification,
    }
    return hashlib.sha1(json.dumps(payload, sort_keys=True, default=str)
                        .encode("utf-8")).hexdigest()


def save_pending_classification(product_id: int, classification: str | None,
                                confirmations: int = 0) -> None:
    db.execute(
        """UPDATE trend_products
           SET pending_classification = ?, pending_confirmation_count = ?,
               updated_at = datetime('now')
           WHERE id = ?
             AND (pending_classification IS NOT ?
                  OR pending_confirmation_count != ?)""",
        (classification, max(0, confirmations), product_id,
         classification, max(0, confirmations)))


def previous_snapshot(product_id: int) -> dict | None:
    row = db.one(
        """SELECT * FROM trend_snapshots WHERE trend_product_id = ?
           ORDER BY id DESC LIMIT 1 OFFSET 1""", (product_id,))
    return _expand_snapshot(dict(row)) if row else None


def save_snapshot(product_id: int, result: dict) -> dict:
    fingerprint = result["fingerprint"]
    existing = db.one(
        """SELECT * FROM trend_snapshots
           WHERE trend_product_id = ? AND fingerprint = ? LIMIT 1""",
        (product_id, fingerprint))
    if existing:
        return {"id": int(existing["id"]), "created": False,
                "snapshot": _expand_snapshot(dict(existing))}
    snapshot_id = db.execute(
        """INSERT INTO trend_snapshots
               (trend_product_id, research_product_id, engine_version,
                rules_version, classification, status, confidence, freshness,
                coverage, observations_count, primary_metric, competition,
                growth_24h,
                growth_7d, growth_30d, growth_90d, acceleration, volatility,
                emerging_score, opportunity_score, metrics_json,
                evidence_json, warnings_json, fingerprint)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (product_id, result.get("research_product_id"),
         result["engine_version"], result["rules_version"],
         result["classification"], result["status"], result.get("confidence"),
         result.get("freshness"), result.get("coverage", 0),
         result.get("observations_count", 0), result.get("primary_metric"),
         result.get("competition"),
         result.get("growth_24h"), result.get("growth_7d"),
         result.get("growth_30d"), result.get("growth_90d"),
         result.get("acceleration"), result.get("volatility"),
         result.get("emerging_score"), result.get("opportunity_score"),
         _json(result.get("metrics")), _json(result.get("evidence")),
         _json(result.get("warnings")), fingerprint))
    result["id"] = snapshot_id
    return {"id": snapshot_id, "created": True, "snapshot": result}


def record_transition(product_id: int, snapshot_id: int, from_state,
                      to_state: str, reason: str) -> int | None:
    if from_state == to_state:
        return None
    existing = db.one(
        """SELECT id FROM trend_transitions
           WHERE trend_product_id = ? AND snapshot_id = ? LIMIT 1""",
        (product_id, snapshot_id))
    if existing:
        return None
    return db.execute(
        """INSERT INTO trend_transitions
               (trend_product_id, snapshot_id, from_state, to_state, reason)
           VALUES (?,?,?,?,?)""",
        (product_id, snapshot_id, from_state, to_state, (reason or "")[:600]))


def transitions(product_id: int, limit: int = 50) -> list[dict]:
    return [dict(row) for row in db.query(
        """SELECT * FROM trend_transitions WHERE trend_product_id = ?
           ORDER BY id DESC LIMIT ?""", (product_id, limit))]


def list_products(*, q: str = "", category: str = "", niche: str = "",
                  country: str = "", supplier_id: int | None = None,
                  min_price=None, max_price=None, min_score=None,
                  max_score=None, competition: str = "",
                  classification: str = "", limit: int = 500) -> list[dict]:
    clauses: list[str] = []
    params: list = []
    if (q or "").strip():
        like = f"%{q.strip()}%"
        clauses.append("(t.title LIKE ? OR t.category LIKE ? OR t.niche LIKE ?)")
        params.extend([like, like, like])
    for column, value in (("t.category", category), ("t.niche", niche),
                          ("t.country", country),
                          ("rp.competition", competition)):
        if (value or "").strip():
            clauses.append(f"{column} = ?")
            params.append(value.strip())
    if supplier_id:
        clauses.append("t.supplier_id = ?")
        params.append(int(supplier_id))
    if classification:
        clauses.append("COALESCE(s.classification,'insufficient') = ?")
        params.append(classification)
    if min_price is not None:
        clauses.append("latest_price.price >= ?")
        params.append(float(min_price))
    if max_price is not None:
        clauses.append("latest_price.price <= ?")
        params.append(float(max_price))
    if min_score is not None:
        clauses.append("rp.score >= ?")
        params.append(float(min_score))
    if max_score is not None:
        clauses.append("rp.score <= ?")
        params.append(float(max_score))
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = db.query(
        f"""SELECT t.*, rp.score AS research_score, rp.competition,
                   rp.suggested_price, rp.cost AS research_cost,
                   rp.status AS research_status,
                   s.id AS snapshot_id, s.classification, s.status,
                   s.confidence, s.freshness, s.coverage,
                   s.observations_count, s.primary_metric,
                   s.growth_24h, s.growth_7d, s.growth_30d, s.growth_90d,
                   s.acceleration, s.volatility, s.emerging_score,
                   s.opportunity_score, s.computed_at,
                   (SELECT o.value FROM trend_observations o
                     WHERE o.trend_product_id = t.id
                       AND o.metric_type = 'price'
                     ORDER BY o.observed_at DESC, o.id DESC LIMIT 1)
                     AS last_price_value,
                   (SELECT MAX(o.observed_at) FROM trend_observations o
                     WHERE o.trend_product_id = t.id) AS last_observed_at,
                   (SELECT COUNT(*) FROM trend_observations o
                     WHERE o.trend_product_id = t.id) AS observation_count,
                   latest_price.price AS filtered_price
            FROM trend_products t
            LEFT JOIN research_products rp ON rp.id = t.research_product_id
            LEFT JOIN trend_snapshots s ON s.id = (
                SELECT MAX(id) FROM trend_snapshots
                WHERE trend_product_id = t.id)
            LEFT JOIN (
                SELECT trend_product_id, value AS price
                FROM trend_observations o1
                WHERE o1.metric_type = 'price'
                  AND o1.id = (SELECT o2.id FROM trend_observations o2
                               WHERE o2.trend_product_id = o1.trend_product_id
                                 AND o2.metric_type = 'price'
                               ORDER BY o2.observed_at DESC, o2.id DESC
                               LIMIT 1)
            ) latest_price ON latest_price.trend_product_id = t.id
            {where}
            ORDER BY CASE COALESCE(s.classification,'insufficient')
                       WHEN 'emerging' THEN 0 WHEN 'growing' THEN 1
                       WHEN 'peak' THEN 2 WHEN 'declining' THEN 3
                       WHEN 'dormant' THEN 4 ELSE 5 END,
                     s.emerging_score DESC, s.growth_30d DESC, t.id DESC
            LIMIT ?""",
        tuple(params + [limit]))
    return [dict(row) for row in rows]


def stats() -> dict:
    items = list_products(limit=1000)
    counts: dict[str, int] = {}
    for item in items:
        key = item.get("classification") or "insufficient"
        counts[key] = counts.get(key, 0) + 1
    last = db.one("SELECT MAX(observed_at) AS t FROM trend_observations")
    return {
        "total": len(items),
        "emerging": counts.get("emerging", 0),
        "growing": counts.get("growing", 0),
        "peak": counts.get("peak", 0),
        "declining": counts.get("declining", 0),
        "dormant": counts.get("dormant", 0),
        "insufficient": counts.get("insufficient", 0),
        "progressing": counts.get("emerging", 0) + counts.get("growing", 0),
        "observations": int((db.one(
            "SELECT COUNT(*) n FROM trend_observations") or {"n": 0})["n"]),
        "last_observed_at": last["t"] if last else None,
        "snapshots": int((db.one(
            "SELECT COUNT(*) n FROM trend_snapshots") or {"n": 0})["n"]),
        "watchlist_items": int((db.one(
            "SELECT COUNT(*) n FROM trend_watchlist_items "
            "WHERE state='watching'") or {"n": 0})["n"]),
        "open_alerts": int((db.one(
            "SELECT COUNT(*) n FROM trend_alerts "
            "WHERE state='open'") or {"n": 0})["n"]),
    }


# --------------------------------------------------------------------------
# Watchlists
# --------------------------------------------------------------------------
def watchlists() -> list[dict]:
    return [dict(row) for row in db.query(
        """SELECT w.*, (SELECT COUNT(*) FROM trend_watchlist_items i
                         WHERE i.watchlist_id = w.id AND i.state='watching')
                    AS item_count
           FROM trend_watchlists w ORDER BY w.id""")]


def create_watchlist(name: str, notes: str = "") -> int:
    name = (name or "").strip()
    if not name:
        raise ValueError("nom de watchlist obligatoire")
    existing = db.one("SELECT id FROM trend_watchlists WHERE name = ?", (name,))
    if existing:
        return int(existing["id"])
    return db.execute(
        "INSERT INTO trend_watchlists(name, notes) VALUES (?,?)",
        (name[:120], (notes or "").strip() or None))


def watchlist_items(watchlist_id: int | None = None) -> list[dict]:
    clause = "AND i.watchlist_id = ?" if watchlist_id else ""
    params: list = [watchlist_id] if watchlist_id else []
    rows = db.query(
        f"""SELECT i.*, w.name AS watchlist_name, t.title, t.category,
                   t.niche, t.research_product_id,
                   s.classification, s.growth_7d, s.growth_30d,
                   s.acceleration, s.confidence, s.freshness,
                   s.emerging_score
            FROM trend_watchlist_items i
            JOIN trend_watchlists w ON w.id = i.watchlist_id
            JOIN trend_products t ON t.id = i.trend_product_id
            LEFT JOIN trend_snapshots s ON s.id = (
                SELECT MAX(id) FROM trend_snapshots
                WHERE trend_product_id = t.id)
            WHERE i.state = 'watching' {clause}
            ORDER BY i.id DESC""", tuple(params))
    return [dict(row) for row in rows]


def watchlist_item(watchlist_id: int, product_id: int) -> dict | None:
    row = db.one(
        """SELECT * FROM trend_watchlist_items
           WHERE watchlist_id = ? AND trend_product_id = ?""",
        (watchlist_id, product_id))
    return dict(row) if row else None


def add_watch_item(watchlist_id: int, product_id: int, notes: str = "",
                   thresholds=None) -> int:
    if watchlist_item(watchlist_id, product_id):
        db.execute(
            """UPDATE trend_watchlist_items
               SET state='watching', notes=?, thresholds=?, updated_at=datetime('now')
               WHERE watchlist_id=? AND trend_product_id=?""",
            ((notes or "").strip() or None, _json(thresholds),
             watchlist_id, product_id))
        return int(watchlist_item(watchlist_id, product_id)["id"])
    return db.execute(
        """INSERT INTO trend_watchlist_items
               (watchlist_id, trend_product_id, notes, thresholds)
           VALUES (?,?,?,?)""",
        (watchlist_id, product_id, (notes or "").strip() or None,
         _json(thresholds)))


def remove_watch_item(item_id: int) -> None:
    db.execute("DELETE FROM trend_watchlist_items WHERE id = ?", (item_id,))


def all_watch_items() -> list[dict]:
    rows = db.query(
        """SELECT i.*, t.title, t.category, t.niche, t.research_product_id,
                  t.supplier_id
           FROM trend_watchlist_items i
           JOIN trend_products t ON t.id = i.trend_product_id
           WHERE i.state = 'watching' ORDER BY i.id""")
    return [dict(row) for row in rows]


def record_alert(product_id: int, kind: str, severity: str, message: str,
                 dedup_key: str, *, item_id: int | None = None,
                 payload=None) -> int | None:
    existing = db.one("SELECT id FROM trend_alerts WHERE dedup_key = ?",
                      (dedup_key,))
    if existing:
        return None
    alert_id = db.execute(
        """INSERT INTO trend_alerts
               (trend_product_id, watchlist_item_id, kind, severity, message,
                dedup_key, payload)
           VALUES (?,?,?,?,?,?,?)""",
        (product_id, item_id, kind, severity, message[:600], dedup_key,
         _json(payload)))
    from .. import notifications
    notifications.notify(
        f"trend_{kind}", severity, "Alerte de tendance", message,
        entity_type="trend_product", entity_id=product_id,
        dedup_key=dedup_key, group_key="trend_watchlist")
    return alert_id


def alerts(state: str = "open", product_id: int | None = None,
           limit: int = 100) -> list[dict]:
    clauses = ["a.state = ?"]
    params: list = [state]
    if product_id:
        clauses.append("a.trend_product_id = ?")
        params.append(product_id)
    rows = db.query(
        f"""SELECT a.*, t.title, t.category
            FROM trend_alerts a
            JOIN trend_products t ON t.id = a.trend_product_id
            WHERE {' AND '.join(clauses)}
            ORDER BY a.detected_at DESC, a.id DESC LIMIT ?""",
        tuple(params + [limit]))
    return [dict(row) for row in rows]


def acknowledge_alert(alert_id: int) -> None:
    db.execute(
        """UPDATE trend_alerts SET state='acknowledged',
                  acknowledged_at=datetime('now') WHERE id=?""", (alert_id,))
