"""Tests d'acceptation Sprint 4.4 - Trending Intelligence Engine."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import app
from app.research import trend_repository as repo
from app.research import trend_rules
from app.research import trend_service


@pytest.fixture(scope="module", autouse=True)
def _schema():
    db.init_db()


@pytest.fixture(autouse=True)
def _clean():
    db.execute("DELETE FROM trend_alerts")
    db.execute("DELETE FROM trend_watchlist_items")
    db.execute("DELETE FROM trend_watchlists")
    db.execute("DELETE FROM trend_transitions")
    db.execute("DELETE FROM trend_snapshots")
    db.execute("DELETE FROM trend_observations")
    db.execute("DELETE FROM trend_imports")
    db.execute("DELETE FROM trend_products")
    db.execute(
        "INSERT OR IGNORE INTO trend_watchlists(name, notes) "
        "VALUES ('Veille principale', 'Liste de veille par defaut')")
    yield


def utc(days_before=0):
    return (datetime.now(timezone.utc) - timedelta(days=days_before)).strftime(
        "%Y-%m-%d %H:%M:%S")


def add_series(title="Produit tendance", metric="sold_count", values=None,
               source="csv"):
    values = values or [10, 12, 15]
    product_id, _ = repo.create_or_get_product(
        title, category="Maison", niche="Cuisine", source_key=source)
    for offset, value in enumerate(values):
        repo.record_observation(
            product_id, metric=metric, value=value,
            source_key=source, observed_at=utc(len(values) - offset))
    return product_id


def set_classification(monkeypatch, initial="emerging"):
    current = {"value": initial}
    build = trend_rules.build_snapshot

    def controlled_build(**kwargs):
        snapshot = build(**kwargs)
        snapshot["classification"] = current["value"]
        return snapshot

    monkeypatch.setattr(trend_rules, "build_snapshot", controlled_build)
    return current


def set_hysteresis(monkeypatch, confirmations):
    version = repo.active_version()
    thresholds = {**version["thresholds"],
                  "hysteresis_snapshots": confirmations}
    monkeypatch.setattr(
        repo, "active_version",
        lambda: {**version, "thresholds": thresholds})


def test_growth_never_guesses_previous_null_or_zero():
    assert trend_rules.growth_pct(100, None) is None
    assert trend_rules.growth_pct(100, 0) is None
    assert trend_rules.growth_pct(120, 100) == 20.0
    assert "nulle" in trend_rules.growth_reason(100, 0)


def test_comparisons_keep_metric_unit_and_currency_separate():
    product_id = repo.create_or_get_product("Metriques", source_key="csv")[0]
    repo.record_observation(product_id, metric="sold_count", value=10,
                            unit="units", source_key="csv",
                            observed_at=utc(30))
    repo.record_observation(product_id, metric="sold_count", value=20,
                            unit="pieces", source_key="csv",
                            observed_at=utc(7))
    rows = repo.observations(product_id)
    series, warnings = trend_rules.comparable_series(rows, "sold_count")
    assert len(series) == 1
    assert warnings


def test_window_acceleration_and_volatility_are_computed():
    product_id, _ = repo.create_or_get_product(
        "Produit fenetres", category="Maison", source_key="csv")
    for days, value in ((90, 100), (30, 110), (7, 121), (0, 133)):
        repo.record_observation(
            product_id, metric="sold_count", value=value,
            source_key="csv", observed_at=utc(days))
    snapshot = trend_service.analyse(product_id)["snapshot"]
    assert snapshot["growth_7d"] is not None
    assert snapshot["acceleration"] is not None
    assert snapshot["volatility"] is not None


def test_lifecycle_requires_minimum_observations():
    product_id, _ = repo.create_or_get_product("Peu de donnees",
                                                source_key="manual")
    repo.record_observation(product_id, metric="search_volume", value=10,
                            source_key="manual", observed_at=utc())
    snapshot = trend_service.analyse(product_id)["snapshot"]
    assert snapshot["classification"] == "insufficient"
    assert snapshot["observations_count"] == 1


def test_hysteresis_confirme_apres_deux_executions_et_historise_une_transition(
        monkeypatch):
    set_hysteresis(monkeypatch, 2)
    classification = set_classification(monkeypatch)
    product_id = add_series("Hysteresis deux")

    assert trend_service.analyse(product_id)["snapshot"]["classification"] == "emerging"
    classification["value"] = "growing"
    first = trend_service.analyse(product_id)
    assert first["snapshot"]["classification"] == "emerging"
    state = repo.product(product_id)
    assert state["pending_classification"] == "growing"
    assert state["pending_confirmation_count"] == 1

    second = trend_service.analyse(product_id)
    assert second["snapshot"]["classification"] == "growing"
    assert repo.product(product_id)["pending_classification"] is None
    transitions = repo.transitions(product_id)
    assert len(transitions) == 2
    assert (transitions[0]["from_state"], transitions[0]["to_state"]) == (
        "emerging", "growing")
    trend_service.analyse(product_id)
    assert len(repo.transitions(product_id)) == 2


def test_hysteresis_compte_trois_executions_et_reprend_le_compteur_persistant(
        monkeypatch):
    set_hysteresis(monkeypatch, 3)
    classification = set_classification(monkeypatch)
    product_id = add_series("Hysteresis trois")
    trend_service.analyse(product_id)
    classification["value"] = "growing"

    assert trend_service.analyse(product_id)["snapshot"]["classification"] == "emerging"
    assert repo.product(product_id)["pending_confirmation_count"] == 1
    assert trend_service.analyse(product_id)["snapshot"]["classification"] == "emerging"
    assert repo.product(product_id)["pending_confirmation_count"] == 2
    assert trend_service.analyse(product_id)["snapshot"]["classification"] == "growing"


def test_hysteresis_reinitialise_un_candidat_interrompu_ou_remplace(
        monkeypatch):
    set_hysteresis(monkeypatch, 2)
    classification = set_classification(monkeypatch)
    product_id = add_series("Hysteresis interruption")
    trend_service.analyse(product_id)

    classification["value"] = "growing"
    trend_service.analyse(product_id)
    classification["value"] = "emerging"
    trend_service.analyse(product_id)
    assert repo.product(product_id)["pending_classification"] is None

    classification["value"] = "growing"
    trend_service.analyse(product_id)
    assert repo.product(product_id)["pending_confirmation_count"] == 1
    classification["value"] = "declining"
    trend_service.analyse(product_id)
    state = repo.product(product_id)
    assert state["pending_classification"] == "declining"
    assert state["pending_confirmation_count"] == 1
    assert trend_service.analyse(product_id)["snapshot"]["classification"] == "declining"


def test_manual_and_csv_import_keep_provenance_and_deduplicate():
    manual = repo.import_manual({
        "title": "Produit manuel", "metric_type": "search_volume",
        "value": 42, "source_key": "manual", "observed_at": utc(),
    })
    assert manual["errors"] == 0
    csv_report = repo.import_csv(
        "trends.csv",
        b"title;metric_type;value;observed_at\nProduit CSV;search_volume;25;2026-12-01 12:00:00\n",
    )
    assert csv_report["total"] == 1
    assert csv_report["errors"] == 0
    product_id = repo.product_by_title("Produit CSV")["id"]
    result = repo.record_observation(
        product_id, metric="search_volume", value=25,
        source_key="csv", observed_at="2026-12-01 12:00:00")
    assert result["created"] is False


def test_watchlist_alert_is_deduplicated():
    product_id = add_series()
    trend_service.analyse(product_id)
    list_id = repo.create_watchlist("Test watch", "")
    item_id = trend_service.add_to_watchlist(
        list_id, product_id, "A surveiller")
    alert_id = repo.record_alert(
        product_id, "growth", "warning", "Croissance observee",
        f"trend:test:{item_id}")
    assert alert_id is not None
    assert repo.record_alert(
        product_id, "growth", "warning", "Croissance observee",
        f"trend:test:{item_id}") is None


def test_convert_to_research_and_score_preserve_provenance():
    product_id = add_series("Produit conversion")
    result = trend_service.convert(product_id)
    row = db.one(
        "SELECT * FROM trend_products WHERE id = ?", (product_id,))
    assert row["research_product_id"] == result["research_id"]
    observations = db.query(
        "SELECT * FROM research_observations "
        "WHERE research_product_id = ?", (result["research_id"],))
    assert observations


def test_trending_routes_are_http_reachable():
    client = TestClient(app, base_url="http://127.0.0.1:8010")
    for path in (
        "/research/trending",
        "/research/trending/categories",
        "/research/trending/watchlist",
        "/research/trending/import",
    ):
        response = client.get(path)
        assert response.status_code == 200


def test_migration_contains_trending_tables():
    db.init_db()
    tables = {row["name"] for row in db.query(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert {
        "trend_products", "trend_observations", "trend_snapshots",
        "trend_transitions", "trend_watchlists", "trend_alerts",
    } <= tables
