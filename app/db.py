"""Accès base SQLite + initialisation du schéma DROPMASTER."""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("DROPMASTER_DATA", ROOT / "data"))
DB_PATH = Path(os.environ.get("DROPMASTER_DB", DATA_DIR / "dropmaster.db"))
SCHEMA_PATH = ROOT / "schema.sql"
SCHEMA_VERSION = 2


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    (DATA_DIR / "backups").mkdir(parents=True, exist_ok=True)
    (DATA_DIR / "images").mkdir(parents=True, exist_ok=True)
    (DATA_DIR / "supplier_snapshots").mkdir(parents=True, exist_ok=True)
    (DATA_DIR / "ads_imports").mkdir(parents=True, exist_ok=True)


def connect() -> sqlite3.Connection:
    ensure_dirs()
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, ddl: str) -> None:
    cols = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {ddl}")


def _migrate(conn: sqlite3.Connection) -> None:
    """Colonnes ajoutées en Sprint 2, compatibles avec une base Sprint 1."""
    _ensure_column(conn, "notifications", "dedup_key", "dedup_key TEXT")
    _ensure_column(conn, "notifications", "group_key", "group_key TEXT")
    _ensure_column(conn, "listings", "remote_price", "remote_price REAL")
    _ensure_column(conn, "listings", "remote_stock", "remote_stock INTEGER")
    _ensure_column(conn, "listings", "published_stock", "published_stock INTEGER")
    _ensure_column(conn, "listings", "manual_override",
                   "manual_override INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "suppliers", "last_checked_at", "last_checked_at TEXT")
    _ensure_column(conn, "suppliers", "last_error", "last_error TEXT")
    _ensure_column(conn, "tasks", "lease_until", "lease_until TEXT")
    _ensure_column(conn, "tasks", "result_status", "result_status TEXT")
    _ensure_column(conn, "task_runs", "result_status", "result_status TEXT")
    # Sprint 3 — commandes / fulfillment
    _ensure_column(conn, "orders", "financial_status", "financial_status TEXT")
    _ensure_column(conn, "orders", "fulfillment_status", "fulfillment_status TEXT")
    _ensure_column(conn, "orders", "cancel_reason", "cancel_reason TEXT")
    _ensure_column(conn, "orders", "cancelled_at", "cancelled_at TEXT")
    _ensure_column(conn, "orders", "refunded_total", "refunded_total REAL NOT NULL DEFAULT 0")
    _ensure_column(conn, "orders", "shipping_address_enc", "shipping_address_enc TEXT")
    _ensure_column(conn, "orders", "review_required",
                   "review_required INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "orders", "review_reason", "review_reason TEXT")
    _ensure_column(conn, "orders", "last_synced_at", "last_synced_at TEXT")
    _ensure_column(conn, "orders", "note", "note TEXT")
    _ensure_column(conn, "orders", "total_tax",
                   "total_tax REAL NOT NULL DEFAULT 0")
    _ensure_column(conn, "orders", "total_discounts",
                   "total_discounts REAL NOT NULL DEFAULT 0")
    _ensure_column(conn, "order_items", "sku", "sku TEXT")
    _ensure_column(conn, "order_items", "variant_title", "variant_title TEXT")
    _ensure_column(conn, "order_items", "external_item_id", "external_item_id TEXT")
    _ensure_column(conn, "order_items", "discount_amount",
                   "discount_amount REAL NOT NULL DEFAULT 0")
    _ensure_column(conn, "order_items", "tax_amount",
                   "tax_amount REAL NOT NULL DEFAULT 0")
    _ensure_column(conn, "order_items", "mapping_id", "mapping_id INTEGER")
    _ensure_column(conn, "order_items", "item_state",
                   "item_state TEXT NOT NULL DEFAULT 'unmapped'")
    _ensure_column(conn, "order_items", "issue", "issue TEXT")
    _ensure_column(conn, "fulfillments", "idempotency_key", "idempotency_key TEXT")
    _ensure_column(conn, "fulfillments", "tracking_no", "tracking_no TEXT")
    _ensure_column(conn, "fulfillments", "carrier", "carrier TEXT")
    _ensure_column(conn, "fulfillments", "tracking_url", "tracking_url TEXT")
    _ensure_column(conn, "fulfillments", "shopify_fulfillment_id",
                   "shopify_fulfillment_id TEXT")
    _ensure_column(conn, "fulfillments", "tracking_synced_at", "tracking_synced_at TEXT")
    _ensure_column(conn, "fulfillments", "created_at",
                   "created_at TEXT")
    _ensure_column(conn, "fulfillments", "updated_at", "updated_at TEXT")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_notif_dedup ON notifications(dedup_key)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_tasks_target ON tasks(kind, target_type, target_id, state)"
    )
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_fulfil_idem "
        "ON fulfillments(idempotency_key) WHERE idempotency_key IS NOT NULL"
    )
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_order_item_external "
        "ON order_items(order_id, external_item_id) "
        "WHERE external_item_id IS NOT NULL"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS external_operations ("
        " id INTEGER PRIMARY KEY,"
        " store_id INTEGER REFERENCES stores(id) ON DELETE SET NULL,"
        " provider TEXT NOT NULL DEFAULT 'shopify',"
        " operation TEXT NOT NULL,"
        " idempotency_key TEXT NOT NULL UNIQUE,"
        " fingerprint TEXT NOT NULL,"
        " state TEXT NOT NULL DEFAULT 'pending'"
        "   CHECK (state IN ('pending','sent','confirmed','failed','uncertain')),"
        " attempts INTEGER NOT NULL DEFAULT 0,"
        " external_id TEXT, response TEXT, last_error TEXT, lease_until TEXT,"
        " created_at TEXT NOT NULL DEFAULT (datetime('now')),"
        " updated_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_external_ops_key "
        "ON external_operations(idempotency_key)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_external_ops_state "
        "ON external_operations(state)"
    )
    # Sprint 4.1 — Product Finder : provenance, observations, imports
    for column, ddl in (
        ("url", "url TEXT"),
        ("url_key", "url_key TEXT"),
        ("title_key", "title_key TEXT"),
        ("external_id", "external_id TEXT"),
        ("description", "description TEXT"),
        ("image_url", "image_url TEXT"),
        ("currency", "currency TEXT"),
        ("stock", "stock INTEGER"),
        ("sold", "sold INTEGER"),
        ("rating", "rating REAL"),
        ("reviews", "reviews INTEGER"),
        ("source_id", "source_id INTEGER"),
        ("confidence", "confidence REAL"),
        ("last_observed_at", "last_observed_at TEXT"),
        ("draft_product_id", "draft_product_id INTEGER"),
        ("notes", "notes TEXT"),
        ("updated_at", "updated_at TEXT"),
    ):
        _ensure_column(conn, "research_products", column, ddl)
    _ensure_column(conn, "trend_products", "pending_classification",
                   "pending_classification TEXT")
    _ensure_column(conn, "trend_products", "pending_confirmation_count",
                   "pending_confirmation_count INTEGER NOT NULL DEFAULT 0")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_research_url_key "
        "ON research_products(url_key)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_research_title_key "
        "ON research_products(title_key)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_research_status "
        "ON research_products(status)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS data_sources ("
        " id INTEGER PRIMARY KEY, key TEXT NOT NULL UNIQUE,"
        " name TEXT NOT NULL,"
        " kind TEXT NOT NULL CHECK (kind IN ('manual','csv','url','supplier','api','simulated')),"
        " base_url TEXT, reliability REAL,"
        " is_simulated INTEGER NOT NULL DEFAULT 0,"
        " status TEXT NOT NULL DEFAULT 'available'"
        "   CHECK (status IN ('available','not_connected','error')),"
        " notes TEXT, created_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS research_observations ("
        " id INTEGER PRIMARY KEY,"
        " research_product_id INTEGER NOT NULL"
        "   REFERENCES research_products(id) ON DELETE CASCADE,"
        " source_id INTEGER REFERENCES data_sources(id),"
        " field TEXT NOT NULL, value_text TEXT, value_num REAL, currency TEXT,"
        " observed_at TEXT NOT NULL, confidence REAL, raw_json TEXT,"
        " is_simulated INTEGER NOT NULL DEFAULT 0, fingerprint TEXT,"
        " created_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_obs_research "
        "ON research_observations(research_product_id, observed_at)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_obs_source "
        "ON research_observations(source_id)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS research_imports ("
        " id INTEGER PRIMARY KEY, source_id INTEGER REFERENCES data_sources(id),"
        " kind TEXT NOT NULL CHECK (kind IN ('manual','csv','url')),"
        " filename TEXT, url TEXT, total INTEGER NOT NULL DEFAULT 0,"
        " created INTEGER NOT NULL DEFAULT 0, updated INTEGER NOT NULL DEFAULT 0,"
        " skipped INTEGER NOT NULL DEFAULT 0, errors INTEGER NOT NULL DEFAULT 0,"
        " state TEXT NOT NULL DEFAULT 'running'"
        "   CHECK (state IN ('running','done','partial','failed')),"
        " message TEXT, payload TEXT,"
        " created_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_research_imports_date "
        "ON research_imports(created_at)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS research_import_rows ("
        " id INTEGER PRIMARY KEY,"
        " import_id INTEGER NOT NULL"
        "   REFERENCES research_imports(id) ON DELETE CASCADE,"
        " row_number INTEGER, title TEXT,"
        " action TEXT NOT NULL CHECK (action IN ('created','updated','duplicate','error')),"
        " research_product_id INTEGER REFERENCES research_products(id), error TEXT)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_research_import_rows "
        "ON research_import_rows(import_id)"
    )
    # Sprint 4.2 — scoring versionné et historique
    conn.execute(
        "CREATE TABLE IF NOT EXISTS scoring_versions ("
        " id INTEGER PRIMARY KEY, version TEXT NOT NULL UNIQUE,"
        " weights TEXT NOT NULL, description TEXT,"
        " is_active INTEGER NOT NULL DEFAULT 1,"
        " created_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS research_scores ("
        " id INTEGER PRIMARY KEY,"
        " research_product_id INTEGER NOT NULL"
        "   REFERENCES research_products(id) ON DELETE CASCADE,"
        " engine_version TEXT NOT NULL, weights TEXT NOT NULL,"
        " score REAL, coverage REAL NOT NULL DEFAULT 0,"
        " confidence REAL, freshness REAL, freshness_days INTEGER,"
        " sub_scores TEXT NOT NULL, contributions TEXT, missing TEXT,"
        " explanation TEXT,"
        " status TEXT NOT NULL DEFAULT 'scored'"
        "   CHECK (status IN ('scored','insufficient','stale')),"
        " observed_at TEXT,"
        " created_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_research_scores_product "
        "ON research_scores(research_product_id, id DESC)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_research_scores_score "
        "ON research_scores(score DESC)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_research_scores_status "
        "ON research_scores(status)"
    )
    # Sprint 4.3 - Supplier Intelligence
    for column, ddl in (
        ("sku", "sku TEXT"),
        ("gtin", "gtin TEXT"),
        ("brand", "brand TEXT"),
        ("category", "category TEXT"),
        ("image_url", "image_url TEXT"),
        ("dimensions", "dimensions TEXT"),
        ("features", "features TEXT"),
        ("variants", "variants TEXT"),
        ("mandatory_fees", "mandatory_fees REAL"),
        ("shipping_known", "shipping_known INTEGER NOT NULL DEFAULT 0"),
        ("fees_known", "fees_known INTEGER NOT NULL DEFAULT 0"),
        ("data_source", "data_source TEXT"),
        ("updated_at", "updated_at TEXT"),
    ):
        _ensure_column(conn, "supplier_products", column, ddl)
    for column, ddl in (
        ("sku", "sku TEXT"),
        ("gtin", "gtin TEXT"),
        ("brand", "brand TEXT"),
        ("dimensions", "dimensions TEXT"),
        ("features", "features TEXT"),
        ("variants", "variants TEXT"),
    ):
        _ensure_column(conn, "research_products", column, ddl)
    conn.execute(
        "UPDATE supplier_products SET shipping_known = 1 "
        "WHERE shipping_known = 0 AND COALESCE(shipping_cost, 0) > 0"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS supplier_price_observations ("
        " id INTEGER PRIMARY KEY,"
        " supplier_id INTEGER NOT NULL REFERENCES suppliers(id) ON DELETE CASCADE,"
        " supplier_product_id INTEGER NOT NULL"
        "   REFERENCES supplier_products(id) ON DELETE CASCADE,"
        " cost REAL, shipping_cost REAL, mandatory_fees REAL, currency TEXT,"
        " stock INTEGER, available INTEGER, delivery_days_min INTEGER,"
        " delivery_days_max INTEGER, delivery_observed_days REAL,"
        " rating REAL, reviews_count INTEGER, observed_at TEXT NOT NULL,"
        " confidence REAL, is_simulated INTEGER NOT NULL DEFAULT 0,"
        " raw_json TEXT, fingerprint TEXT,"
        " created_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_supplier_obs_offer "
        "ON supplier_price_observations(supplier_product_id, observed_at DESC)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_supplier_obs_supplier "
        "ON supplier_price_observations(supplier_id, observed_at DESC)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS supplier_offer_imports ("
        " id INTEGER PRIMARY KEY,"
        " supplier_id INTEGER NOT NULL REFERENCES suppliers(id) ON DELETE CASCADE,"
        " filename TEXT, total INTEGER NOT NULL DEFAULT 0,"
        " created INTEGER NOT NULL DEFAULT 0, updated INTEGER NOT NULL DEFAULT 0,"
        " errors INTEGER NOT NULL DEFAULT 0,"
        " state TEXT NOT NULL DEFAULT 'running'"
        "   CHECK (state IN ('running','done','partial','failed')),"
        " message TEXT, mapping TEXT,"
        " created_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_supplier_imports_date "
        "ON supplier_offer_imports(created_at DESC)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS supplier_matches ("
        " id INTEGER PRIMARY KEY,"
        " research_product_id INTEGER NOT NULL"
        "   REFERENCES research_products(id) ON DELETE CASCADE,"
        " supplier_id INTEGER NOT NULL REFERENCES suppliers(id) ON DELETE CASCADE,"
        " supplier_product_id INTEGER NOT NULL"
        "   REFERENCES supplier_products(id) ON DELETE CASCADE,"
        " match_confidence REAL NOT NULL DEFAULT 0,"
        " decision TEXT NOT NULL DEFAULT 'suggested'"
        "   CHECK (decision IN ('auto','suggested','confirmed','rejected')),"
        " reasons TEXT, matched_fields TEXT, conflicts TEXT,"
        " created_at TEXT NOT NULL DEFAULT (datetime('now')),"
        " updated_at TEXT NOT NULL DEFAULT (datetime('now')),"
        " UNIQUE (research_product_id, supplier_product_id))"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_supplier_matches_research "
        "ON supplier_matches(research_product_id, match_confidence DESC)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_supplier_matches_offer "
        "ON supplier_matches(supplier_product_id)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS supplier_fx_rates ("
        " id INTEGER PRIMARY KEY, currency TEXT NOT NULL,"
        " base_currency TEXT NOT NULL DEFAULT 'EUR', rate REAL NOT NULL,"
        " source TEXT NOT NULL, observed_at TEXT NOT NULL,"
        " is_simulated INTEGER NOT NULL DEFAULT 0, notes TEXT,"
        " created_at TEXT NOT NULL DEFAULT (datetime('now')),"
        " UNIQUE (currency, base_currency, observed_at))"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_supplier_fx_lookup "
        "ON supplier_fx_rates(currency, base_currency, observed_at DESC)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS research_supplier_selections ("
        " id INTEGER PRIMARY KEY,"
        " research_product_id INTEGER NOT NULL"
        "   REFERENCES research_products(id) ON DELETE CASCADE,"
        " supplier_id INTEGER NOT NULL REFERENCES suppliers(id),"
        " supplier_product_id INTEGER NOT NULL REFERENCES supplier_products(id),"
        " currency TEXT, product_cost REAL, shipping_cost REAL,"
        " mandatory_fees REAL, landed_cost REAL,"
        " normalized_currency TEXT DEFAULT 'EUR', landed_cost_eur REAL,"
        " fx_rate REAL, fx_source TEXT, fx_observed_at TEXT,"
        " match_confidence REAL, variant_map TEXT, notes TEXT,"
        " state TEXT NOT NULL DEFAULT 'selected'"
        "   CHECK (state IN ('selected','superseded','cancelled')),"
        " selected_at TEXT NOT NULL DEFAULT (datetime('now')),"
        " superseded_at TEXT)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_supplier_selection_research "
        "ON research_supplier_selections(research_product_id, id DESC)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS supplier_watchlist ("
        " id INTEGER PRIMARY KEY,"
        " supplier_id INTEGER NOT NULL REFERENCES suppliers(id) ON DELETE CASCADE,"
        " supplier_product_id INTEGER NOT NULL"
        "   REFERENCES supplier_products(id) ON DELETE CASCADE,"
        " research_product_id INTEGER REFERENCES research_products(id)"
        "   ON DELETE SET NULL,"
        " reason TEXT, state TEXT NOT NULL DEFAULT 'watching'"
        "   CHECK (state IN ('watching','resolved')),"
        " created_at TEXT NOT NULL DEFAULT (datetime('now')),"
        " updated_at TEXT NOT NULL DEFAULT (datetime('now')),"
        " UNIQUE (supplier_product_id, research_product_id))"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_supplier_watchlist_state "
        "ON supplier_watchlist(state, created_at DESC)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS supplier_risk_events ("
        " id INTEGER PRIMARY KEY,"
        " supplier_id INTEGER NOT NULL REFERENCES suppliers(id) ON DELETE CASCADE,"
        " supplier_product_id INTEGER REFERENCES supplier_products(id)"
        "   ON DELETE CASCADE,"
        " research_product_id INTEGER REFERENCES research_products(id)"
        "   ON DELETE SET NULL,"
        " kind TEXT NOT NULL, severity TEXT NOT NULL DEFAULT 'warning'"
        "   CHECK (severity IN ('info','warning','critical')),"
        " message TEXT NOT NULL, dedup_key TEXT NOT NULL UNIQUE,"
        " state TEXT NOT NULL DEFAULT 'open'"
        "   CHECK (state IN ('open','acknowledged','resolved')),"
        " detected_at TEXT NOT NULL DEFAULT (datetime('now')),"
        " acknowledged_at TEXT, payload TEXT)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_supplier_risk_open "
        "ON supplier_risk_events(state, detected_at DESC)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_supplier_risk_offer "
        "ON supplier_risk_events(supplier_product_id, detected_at DESC)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS supplier_reliability_scores ("
        " id INTEGER PRIMARY KEY,"
        " supplier_id INTEGER NOT NULL REFERENCES suppliers(id) ON DELETE CASCADE,"
        " supplier_product_id INTEGER REFERENCES supplier_products(id)"
        "   ON DELETE CASCADE,"
        " engine_version TEXT NOT NULL, score REAL,"
        " coverage REAL NOT NULL DEFAULT 0, confidence REAL, freshness REAL,"
        " sub_scores TEXT NOT NULL, missing TEXT, explanation TEXT,"
        " observed_at TEXT, created_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_supplier_reliability_lookup "
        "ON supplier_reliability_scores(supplier_id, supplier_product_id, id DESC)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS support_tickets ("
        " id INTEGER PRIMARY KEY,"
        " store_id INTEGER REFERENCES stores(id) ON DELETE SET NULL,"
        " order_id INTEGER REFERENCES orders(id) ON DELETE SET NULL,"
        " channel TEXT, subject TEXT NOT NULL, customer_name TEXT,"
        " status TEXT NOT NULL DEFAULT 'open'"
        "   CHECK (status IN ('open','pending','waiting','resolved','closed')),"
        " priority TEXT NOT NULL DEFAULT 'normal'"
        "   CHECK (priority IN ('low','normal','high','urgent')),"
        " assignee TEXT, tags TEXT, notes TEXT,"
        " created_at TEXT NOT NULL DEFAULT (datetime('now')),"
        " updated_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS support_messages ("
        " id INTEGER PRIMARY KEY,"
        " ticket_id INTEGER NOT NULL REFERENCES support_tickets(id) ON DELETE CASCADE,"
        " direction TEXT NOT NULL CHECK (direction IN ('in','out','note')),"
        " body TEXT NOT NULL, language TEXT, is_template INTEGER NOT NULL DEFAULT 0,"
        " created_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS canned_replies ("
        " id INTEGER PRIMARY KEY, title TEXT NOT NULL, body TEXT NOT NULL,"
        " language TEXT NOT NULL DEFAULT 'fr',"
        " created_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS finance_expenses ("
        " id INTEGER PRIMARY KEY, store_id INTEGER REFERENCES stores(id),"
        " kind TEXT NOT NULL, amount REAL NOT NULL, currency TEXT NOT NULL DEFAULT 'EUR',"
        " occurred_at TEXT NOT NULL, notes TEXT, source TEXT NOT NULL DEFAULT 'manual',"
        " created_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS automation_rules ("
        " id INTEGER PRIMARY KEY, name TEXT NOT NULL,"
        " trigger_kind TEXT NOT NULL, conditions TEXT NOT NULL DEFAULT '{}',"
        " actions TEXT NOT NULL DEFAULT '[]',"
        " scope_type TEXT, scope_id INTEGER,"
        " enabled INTEGER NOT NULL DEFAULT 1,"
        " last_run_at TEXT, created_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    for column, ddl in (
        ("trigger_kind", "trigger_kind TEXT"),
        ("conditions", "conditions TEXT NOT NULL DEFAULT '{}'"),
        ("actions", "actions TEXT NOT NULL DEFAULT '[]'"),
        ("scope_type", "scope_type TEXT"),
        ("scope_id", "scope_id INTEGER"),
        ("enabled", "enabled INTEGER NOT NULL DEFAULT 1"),
    ):
        _ensure_column(conn, "automation_rules", column, ddl)
    if "is_active" in {
        row[1] for row in conn.execute("PRAGMA table_info(automation_rules)")
    }:
        conn.execute(
            "UPDATE automation_rules SET enabled = 0 WHERE is_active = 0"
        )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS automation_runs ("
        " id INTEGER PRIMARY KEY,"
        " rule_id INTEGER NOT NULL REFERENCES automation_rules(id) ON DELETE CASCADE,"
        " state TEXT NOT NULL, message TEXT, payload TEXT,"
        " created_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS ads_records ("
        " id INTEGER PRIMARY KEY, platform TEXT NOT NULL,"
        " product_title TEXT, advertiser TEXT, creative_url TEXT,"
        " spend REAL, impressions INTEGER, engagement REAL,"
        " observed_at TEXT, source_id INTEGER REFERENCES data_sources(id),"
        " is_simulated INTEGER NOT NULL DEFAULT 0, notes TEXT,"
        " raw_json TEXT, created_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS ai_jobs ("
        " id INTEGER PRIMARY KEY, kind TEXT NOT NULL, prompt TEXT,"
        " input_json TEXT, output_text TEXT, provider TEXT,"
        " state TEXT NOT NULL DEFAULT 'done'"
        "   CHECK (state IN ('queued','running','done','failed')),"
        " is_simulated INTEGER NOT NULL DEFAULT 0, error TEXT,"
        " created_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS audit_log ("
        " id INTEGER PRIMARY KEY, actor TEXT NOT NULL DEFAULT 'local',"
        " action TEXT NOT NULL, entity_type TEXT, entity_id INTEGER,"
        " detail TEXT, created_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS user_sessions ("
        " id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),"
        " token_hash TEXT NOT NULL UNIQUE, expires_at TEXT NOT NULL,"
        " created_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS product_collections ("
        " id INTEGER PRIMARY KEY, store_id INTEGER REFERENCES stores(id),"
        " name TEXT NOT NULL, handle TEXT, created_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS scheduled_publications ("
        " id INTEGER PRIMARY KEY, product_id INTEGER NOT NULL REFERENCES products(id),"
        " store_id INTEGER REFERENCES stores(id),"
        " run_at TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'queued'"
        "   CHECK (state IN ('queued','done','cancelled','failed')),"
        " last_error TEXT, created_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    for source in (
        ("manual", "Saisie manuelle", "manual", 1.0, 0, "available",
         "données saisies par l'opérateur"),
        ("csv", "Import CSV", "csv", 0.8, 0, "available",
         "fichier fourni par l'opérateur"),
        ("url", "Import URL", "url", 0.6, 0, "available",
         "page publique lue avec protection SSRF"),
        ("supplier", "Catalogue fournisseur", "supplier", 0.9, 0, "available",
         "catalogue interne des fournisseurs"),
        ("trending", "Signaux tendance", "api", 0.5, 1, "not_connected",
         "aucune source autorisée connectée"),
        ("ads", "Signaux publicitaires", "api", 0.5, 1, "not_connected",
         "aucune source autorisée connectée"),
        ("simulated", "Jeu de démonstration", "simulated", 0.3, 1,
         "available", "données explicitement simulées"),
    ):
        conn.execute(
            """INSERT OR IGNORE INTO data_sources
                   (key, name, kind, reliability, is_simulated, status, notes)
               VALUES (?,?,?,?,?,?,?)""",
            source,
        )


def init_db() -> None:
    ensure_dirs()
    sql = SCHEMA_PATH.read_text(encoding="utf-8")
    with closing(connect()) as conn, conn:
        current_version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if current_version > SCHEMA_VERSION:
            raise RuntimeError(
                f"base SQLite version {current_version} plus récente que "
                f"l'application ({SCHEMA_VERSION})")
        conn.executescript(sql)
        if current_version < SCHEMA_VERSION:
            _migrate(conn)
        # règle de prix globale par défaut (une seule fois)
        n = conn.execute("SELECT COUNT(*) FROM pricing_rules").fetchone()[0]
        if n == 0:
            conn.execute(
                """INSERT INTO pricing_rules
                   (name, scope, margin_pct, profit_fixed, fee_pct, fee_fixed,
                    min_margin_pct, round_mode, priority)
                   VALUES ('Règle globale', 'global', 0.30, 3.0, 0.029, 0.25, 25.0, 'up_99', 100)"""
            )
        # version de scoring par défaut (une seule fois)
        v = conn.execute("SELECT COUNT(*) FROM scoring_versions").fetchone()[0]
        if v == 0:
            conn.execute(
                """INSERT INTO scoring_versions(version, weights, description)
                   VALUES (?, ?, ?)""",
                ("1.0.0",
                 json.dumps({"demand": 0.25, "profitability": 0.25,
                             "competition": 0.15, "supplier": 0.15,
                             "delivery": 0.10, "advertising": 0.10},
                            sort_keys=True),
                 "Pondérations de l'audit initial Sprint 4.2"),
            )
        # version de tendances par defaut (une seule fois)
        v = conn.execute("SELECT COUNT(*) FROM trend_versions").fetchone()[0]
        if v == 0:
            conn.execute(
                """INSERT INTO trend_versions(version, thresholds, description)
                   VALUES (?, ?, ?)""",
                ("1.0.0",
                 json.dumps({
                     "min_observations": 3,
                     "min_confidence": 0.50,
                     "hysteresis_snapshots": 2,
                     "stale_days": 90,
                     "inactive_days": 30,
                     "windows": {"24h": 1, "7d": 7, "30d": 30, "90d": 90},
                     "emerging": {"min_growth_7d": 15.0,
                                  "min_acceleration": 5.0,
                                  "min_growth_30d": 0.0},
                     "growing": {"min_growth_30d": 10.0,
                                 "min_growth_7d": 10.0},
                     "peak": {"min_growth_30d": 25.0,
                              "max_growth_7d": 5.0},
                     "declining": {"max_growth_30d": -10.0,
                                   "max_growth_7d": -10.0},
                     "dormant": {"max_abs_growth_30d": 5.0},
                     "alerts": {"acceleration_delta": 10.0,
                                "score_drop": 5.0,
                                "competition_saturated": True},
                 }, sort_keys=True),
                 "Seuils initiaux Sprint 4.4 : classification, confiance et alertes"),
            )
        n = conn.execute("SELECT COUNT(*) FROM trend_watchlists").fetchone()[0]
        if n == 0:
            conn.execute(
                "INSERT INTO trend_watchlists(name, notes) VALUES (?, ?)",
                ("Veille principale", "Liste de veille par defaut"),
            )
        conn.execute(
            """INSERT OR IGNORE INTO app_settings(key, value)
               VALUES ('app', '{"name":"DROPMASTER","currency":"EUR","country":"FR"}')"""
        )
        conn.executemany(
            """INSERT OR IGNORE INTO task_schedules
               (kind, interval_minutes, next_run_at)
               VALUES (?, ?, datetime('now'))""",
            (("trend_refresh", 240), ("trend_watchlist_scan", 60)),
        )
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        conn.commit()


def query(sql: str, params: tuple = ()) -> list[sqlite3.Row]:
    with closing(connect()) as conn, conn:
        return conn.execute(sql, params).fetchall()


def one(sql: str, params: tuple = ()) -> sqlite3.Row | None:
    with closing(connect()) as conn, conn:
        return conn.execute(sql, params).fetchone()


def execute(sql: str, params: tuple = ()) -> int:
    with closing(connect()) as conn, conn:
        cur = conn.execute(sql, params)
        conn.commit()
        return cur.lastrowid or 0
