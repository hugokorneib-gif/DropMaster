"""Ads Intelligence : uniquement des imports fournis par l'opérateur.

Aucune bibliothèque publicitaire n'est scrapée. Les statistiques absentes
restent vides.
"""
from __future__ import annotations

import csv
import io
import json

from . import db


def list_records(platform: str | None = None) -> list:
    if platform:
        return db.query(
            "SELECT * FROM ads_records WHERE platform = ? ORDER BY id DESC LIMIT 200",
            (platform,),
        )
    return db.query("SELECT * FROM ads_records ORDER BY id DESC LIMIT 200")


def import_csv(content: str, platform: str, filename: str = "") -> dict:
    platform = (platform or "").strip().lower()
    if not platform:
        raise ValueError("plateforme publicitaire requise")
    try:
        dialect = csv.Sniffer().sniff(content[:4096], delimiters=";,\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.DictReader(io.StringIO(content), dialect=dialect)
    created = 0
    errors = 0
    for row in reader or []:
        title = (row.get("product_title") or row.get("title") or "").strip()
        if not title:
            errors += 1
            continue
        spend = row.get("spend") or row.get("amount")
        try:
            spend_n = float(str(spend).replace(",", ".")) if spend else None
        except ValueError:
            errors += 1
            continue
        impressions_raw = str(row.get("impressions") or "").strip()
        if impressions_raw and not impressions_raw.isdigit():
            errors += 1
            continue
        db.execute(
            """INSERT INTO ads_records(platform, product_title, advertiser, creative_url,
                                       spend, impressions, observed_at, is_simulated,
                                       notes, raw_json)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (platform, title, (row.get("advertiser") or "").strip() or None,
             (row.get("creative_url") or row.get("url") or "").strip() or None,
             spend_n,
            int(impressions_raw) if impressions_raw else None,
             (row.get("observed_at") or "").strip() or None, 0,
             f"import {filename}" if filename else None,
             json.dumps(row, ensure_ascii=False)[:2000]),
        )
        created += 1
    if created:
        db.execute(
            """UPDATE data_sources SET status = 'available', is_simulated = 0
               WHERE key = 'ads'"""
        )
    return {"created": created, "errors": errors, "platform": platform}


def stats() -> dict:
    row = db.one("SELECT COUNT(*) n, SUM(spend) spend FROM ads_records")
    source = db.one("SELECT status, is_simulated FROM data_sources WHERE key = 'ads'")
    return {
        "records": int(row["n"] or 0) if row else 0,
        "spend": float(row["spend"] or 0) if row else 0.0,
        "status": source["status"] if source else "not_connected",
        "is_simulated": int(source["is_simulated"]) if source else 1,
    }
