"""Tests ciblés pour les garanties de fiabilité du Sprint 0."""
from __future__ import annotations

from contextlib import closing

import httpx
from fastapi.testclient import TestClient
import pytest

from app import automation, db, tasks
from app.connectors import get_store_connector
from app.connectors.others import (
    AmazonConnector, EbayConnector, EtsyConnector, TikTokShopConnector, WixConnector,
)
from app.connectors.supplier_base import AliExpressConnector
from app.main import app


def setup_module():
    db.init_db()


def test_tasks_page_renders_sqlite_rows(monkeypatch):
    monkeypatch.setattr(tasks, "_dispatch", lambda kind, task: {"ok": True})
    task_id = tasks.enqueue("reliability_page", dedup=False)
    tasks.run_task(task_id)

    response = TestClient(app).get("/tasks")

    assert response.status_code == 200
    assert f"#{task_id}" in response.text


def test_schema_version_is_recorded_and_reinitialization_preserves_data():
    db.execute(
        "INSERT OR REPLACE INTO app_settings(key, value) VALUES (?, ?)",
        ("schema-version-test", "preserved"),
    )

    db.init_db()

    assert db.one("PRAGMA user_version")[0] == db.SCHEMA_VERSION
    assert db.one(
        "SELECT value FROM app_settings WHERE key = ?",
        ("schema-version-test",),
    )[0] == "preserved"
    columns = {row["name"] for row in db.query(
        "PRAGMA table_info(trend_products)")}
    assert {"pending_classification", "pending_confirmation_count"} <= columns


def test_migration_depuis_v1_cree_les_tables_v2_sans_perdre_les_produits(
        tmp_path, monkeypatch):
    data_dir = tmp_path / "migration"
    monkeypatch.setattr(db, "DATA_DIR", data_dir)
    monkeypatch.setattr(db, "DB_PATH", data_dir / "migration.db")
    with closing(db.connect()) as conn, conn:
        conn.executescript(db.SCHEMA_PATH.read_text(encoding="utf-8"))
        conn.execute("INSERT INTO products(title) VALUES (?)",
                     ("migration preserved",))
        conn.execute(
            """INSERT INTO automation_rules(name, is_active, trigger_type)
               VALUES ('legacy rule', 0, 'price_change')"""
        )
        conn.execute("PRAGMA user_version = 1")

    db.init_db()

    assert db.one("PRAGMA user_version")[0] == 2
    assert db.one(
        "SELECT title FROM products WHERE title = ?",
        ("migration preserved",),
    )[0] == "migration preserved"
    legacy_rule = db.one(
        "SELECT enabled, trigger_kind FROM automation_rules WHERE name = ?",
        ("legacy rule",),
    )
    assert legacy_rule["enabled"] == 0
    assert legacy_rule["trigger_kind"] is None
    rule_id = automation.create_rule(
        "new rule", "supplier_price", {}, [{"kind": "notify"}])
    assert db.one(
        "SELECT trigger_type, trigger_kind FROM automation_rules WHERE id = ?",
        (rule_id,),
    )[:] == ("supplier_price", "supplier_price")
    automation.toggle(rule_id, False)
    assert db.one(
        "SELECT is_active, enabled FROM automation_rules WHERE id = ?",
        (rule_id,),
    )[:] == (0, 0)
    tables = {row["name"] for row in db.query(
        "SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"support_tickets", "automation_rules", "ads_records", "ai_jobs"} <= tables


def test_csv_supplier_without_snapshot_is_not_scheduled_or_fabricated(
        tmp_path, monkeypatch):
    data_dir = tmp_path / "supplier-data"
    monkeypatch.setattr(db, "DATA_DIR", data_dir)
    supplier_id = db.execute(
        """INSERT INTO suppliers(slug, name, connector_type)
           VALUES ('missing-snapshot-test', 'Missing snapshot', 'csv')"""
    )
    db.execute(
        "INSERT INTO supplier_monitor_settings(supplier_id) VALUES (?)",
        (supplier_id,),
    )
    db.execute(
        """INSERT INTO supplier_products(supplier_id, external_id, title, cost)
           VALUES (?, 'product-1', 'Local catalog only', 10)""",
        (supplier_id,),
    )

    from app import monitoring

    assert supplier_id not in {row["id"] for row in monitoring.suppliers_due()}
    report = monitoring.check_supplier(supplier_id)
    snapshot = data_dir / "supplier_snapshots" / f"{supplier_id}.csv"

    assert report.skipped_no_source is True
    assert report.result_status == "skipped_no_source"
    assert not snapshot.exists()


@pytest.mark.parametrize("connector_type", [
    EbayConnector, EtsyConnector, WixConnector,
])
def test_store_connector_httpx_transport_is_injectable(connector_type):
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, json={"ok": True})
    )
    connector = connector_type(
        {}, {"oauth_token": "test-token", "api_token": "test-token"},
        transport,
    )

    result = connector.test_connection()

    assert result.ok is True


def test_amazon_lwa_exchange_accepts_verified_access_token():
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            json={"access_token": "lwa-test-token", "expires_in": 3600},
        )
    )
    connector = AmazonConnector(
        {},
        {
            "refresh_token": "refresh",
            "client_id": "client",
            "client_secret": "secret",
        },
        transport,
    )

    result = connector.test_connection()

    assert result.ok is True
    assert result.details["lwa"] == "verified"


def test_tiktok_shop_accepts_valid_api_response():
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, json={"code": 0, "data": {"shops": []}})
    )
    connector = TikTokShopConnector(
        {},
        {
            "app_key": "app-key",
            "app_secret": "app-secret",
            "access_token": "access-token",
        },
        transport,
    )

    result = connector.test_connection()

    assert result.ok is True
    assert result.details["api"] == "verified"


def test_store_connector_instances_use_registered_channel_and_capabilities():
    shopify = get_store_connector({"channel": "shopify"}, {})
    woocommerce = get_store_connector({"channel": "woocommerce"}, {})
    ebay = get_store_connector({"channel": "ebay_api"}, {})

    assert shopify.channel == "shopify"
    assert shopify.supports("tracking")
    assert not shopify.supports("messages")
    assert woocommerce.channel == "woocommerce"
    assert woocommerce.supports("products")
    assert woocommerce.supports("prices")
    assert woocommerce.supports("stock")
    assert woocommerce.supports("orders")
    assert ebay.channel == "ebay"
    assert ebay.capabilities == set()


def test_planification_trending_respecte_l_intervalle_et_evite_les_doublons():
    db.execute(
        """DELETE FROM tasks
           WHERE kind IN ('trend_refresh', 'trend_watchlist_scan')"""
    )
    tasks.update_schedule("trend_refresh", 240)
    tasks.update_schedule("trend_watchlist_scan", 60)
    assert db.one(
        "SELECT interval_minutes FROM task_schedules WHERE kind = 'trend_refresh'"
    )[0] == 240
    db.execute(
        """UPDATE task_schedules SET interval_minutes = 240,
                  next_run_at = datetime('now') WHERE kind = 'trend_refresh'"""
    )
    db.execute(
        """UPDATE task_schedules SET interval_minutes = 60,
                  next_run_at = datetime('now') WHERE kind = 'trend_watchlist_scan'"""
    )

    first = tasks.plan_due_tasks()
    second = tasks.plan_due_tasks()

    assert first["trends"] == 1
    assert first["trend_watchlists"] == 1
    assert second["trends"] == 0
    assert second["trend_watchlists"] == 0
    assert db.one(
        "SELECT COUNT(*) FROM tasks WHERE kind = 'trend_refresh'"
    )[0] == 1
    assert db.one(
        "SELECT COUNT(*) FROM tasks WHERE kind = 'trend_watchlist_scan'"
    )[0] == 1


def test_execution_manuelle_ne_claim_que_la_tache_demandee():
    other_id = tasks.enqueue(
        "reliability_other", priority=1, payload={"max_attempts": 1})
    requested_id = tasks.enqueue(
        "reliability_requested", priority=100, payload={"max_attempts": 1})

    result = tasks.run_task(requested_id)

    assert result["task_id"] == requested_id
    assert result["state"] == "failed"
    assert db.one("SELECT state FROM tasks WHERE id = ?", (other_id,))[0] == "queued"
    assert db.one("SELECT state FROM tasks WHERE id = ?", (requested_id,))[0] == "failed"


def test_rapport_avec_erreurs_est_enregistre_comme_partiel(monkeypatch):
    task_id = tasks.enqueue(
        "reliability_partial", payload={"max_attempts": 1})
    monkeypatch.setattr(
        tasks, "_dispatch",
        lambda kind, task: {"analysed": 1, "errors": 1, "messages": ["échec"]})

    result = tasks.run_task(task_id)

    task = db.one("SELECT * FROM tasks WHERE id = ?", (task_id,))
    run = db.one("SELECT * FROM task_runs WHERE task_id = ?", (task_id,))
    assert result["result_status"] == "partial"
    assert task["state"] == "done"
    assert task["result_status"] == "partial"
    assert run["result_status"] == "partial"


def test_rapport_en_echec_ne_devient_pas_un_succes(monkeypatch):
    task_id = tasks.enqueue(
        "reliability_failed", payload={"max_attempts": 1})
    monkeypatch.setattr(
        tasks, "_dispatch",
        lambda kind, task: {"analysed": 0, "errors": 1, "messages": ["échec"]})

    result = tasks.run_task(task_id)

    assert result["result_status"] == "failed"
    assert db.one("SELECT state FROM tasks WHERE id = ?", (task_id,))[0] == "failed"


def test_rapport_sans_source_est_classe_skipped_no_source(monkeypatch):
    task_id = tasks.enqueue("trend_refresh", dedup=False)
    monkeypatch.setattr(
        tasks, "_dispatch",
        lambda kind, task: {"products": 0, "analysed": 0, "errors": 0})

    result = tasks.run_task(task_id)

    assert result["result_status"] == "skipped_no_source"
    assert db.one(
        "SELECT result_status FROM tasks WHERE id = ?", (task_id,)
    )[0] == "skipped_no_source"


def test_rapport_incertain_ne_declenche_pas_de_retry_automatique(monkeypatch):
    task_id = tasks.enqueue(
        "reliability_uncertain", payload={"max_attempts": 3})
    monkeypatch.setattr(
        tasks, "_dispatch",
        lambda kind, task: {"result_status": "uncertain",
                            "message": "réponse distante ambiguë"})

    result = tasks.run_task(task_id)

    task = db.one("SELECT state, attempts, result_status FROM tasks WHERE id = ?",
                  (task_id,))
    assert result["result_status"] == "uncertain"
    assert (task["state"], task["attempts"], task["result_status"]) == (
        "failed", 1, "uncertain")


def test_rapport_sans_erreur_est_enregistre_comme_success(monkeypatch):
    task_id = tasks.enqueue("reliability_success")
    monkeypatch.setattr(
        tasks, "_dispatch", lambda kind, task: {"ok": True})

    result = tasks.run_task(task_id)

    assert result["result_status"] == "success"
    assert db.one(
        "SELECT result_status FROM task_runs WHERE task_id = ?", (task_id,)
    )[0] == "success"


def test_listes_produits_et_sync_sont_paginees_cote_serveur():
    store_id = db.execute(
        "INSERT INTO stores(name, channel) VALUES (?, 'shopify')",
        ("Sprint0 pagination",),
    )
    for index in range(55):
        product_id = db.execute(
            "INSERT INTO products(title) VALUES (?)",
            (f"Sprint0 pagination {index:03d}",),
        )
        db.execute(
            """INSERT INTO listings(product_id, store_id, external_listing_id)
               VALUES (?, ?, ?)""",
            (product_id, store_id, f"sprint0-pagination-{index:03d}"),
        )

    with TestClient(app, base_url="http://127.0.0.1:8010") as client:
        product_page_1 = client.get("/products?page=1")
        product_page_2 = client.get("/products?page=2")
        sync_page_1 = client.get("/sync?listing_page=1")
        sync_page_2 = client.get("/sync?listing_page=2")

    assert product_page_1.status_code == product_page_2.status_code == 200
    assert "Sprint0 pagination 054" in product_page_1.text
    assert "Sprint0 pagination 004" not in product_page_1.text
    assert "Sprint0 pagination 004" in product_page_2.text
    assert "Sprint0 pagination 054" not in product_page_2.text
    assert sync_page_1.status_code == sync_page_2.status_code == 200
    assert "sprint0-pagination-054" in sync_page_1.text
    assert "sprint0-pagination-004" not in sync_page_1.text
    assert "sprint0-pagination-004" in sync_page_2.text
    assert "sprint0-pagination-054" not in sync_page_2.text


@pytest.mark.parametrize("size", [1000, 5000, 10000])
def test_pagination_grands_catalogues_sur_base_temporaire(
        size, tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    monkeypatch.setattr(db, "DATA_DIR", data_dir)
    monkeypatch.setattr(db, "DB_PATH", data_dir / "performance.db")
    db.init_db()
    store_id = db.execute(
        "INSERT INTO stores(name, channel) VALUES (?, 'shopify')",
        (f"Perf fixture {size}",),
    )
    with closing(db.connect()) as conn, conn:
        conn.executemany(
            "INSERT INTO products(title) VALUES (?)",
            [(f"Perf {size} product {index:05d}",) for index in range(size)],
        )
        first_id = conn.execute("SELECT MIN(id) FROM products").fetchone()[0]
        conn.executemany(
            """INSERT INTO listings(product_id, store_id, external_listing_id)
               VALUES (?, ?, ?)""",
            [(first_id + index, store_id, f"perf-{size}-{index:05d}")
             for index in range(size)],
        )

    client = TestClient(app, base_url="http://127.0.0.1:8010")
    products = client.get("/products?page=1")
    sync = client.get("/sync?listing_page=1")
    client.close()

    assert products.status_code == sync.status_code == 200
    assert f"1–50 sur {size}" in products.text
    assert f"Perf {size} product {size - 1:05d}" in products.text
    assert f"Perf {size} product {size - 51:05d}" not in products.text
    assert f"perf-{size}-{size - 1:05d}" in sync.text
    assert f"perf-{size}-{size - 51:05d}" not in sync.text
