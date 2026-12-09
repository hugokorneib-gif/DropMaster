"""Tests d'acceptation Sprint 4.2 — Product Scoring Engine."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app import db, research
from app.main import app
from app.research import (
    scoring, scoring_repository, scoring_rules, scoring_service,
)

_counter = {"n": 0}


def unique(prefix: str) -> str:
    _counter["n"] += 1
    return f"{prefix} 42-{_counter['n']:03d}"


def older(days: int) -> str:
    return (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")


@pytest.fixture(scope="module", autouse=True)
def _schema():
    db.init_db()


@pytest.fixture(autouse=True)
def _clean():
    db.execute("DELETE FROM research_scores")
    db.execute("DELETE FROM research_observations")
    db.execute("DELETE FROM research_import_rows")
    db.execute("DELETE FROM research_imports")
    db.execute("DELETE FROM research_products")
    db.execute("DELETE FROM notifications WHERE entity_type = 'research'")
    yield


def full_product(obs_source_key="manual", **overrides):
    params = {
        "title": unique("Produit complet"),
        "sold": "9999",
        "cost": "10",
        "price": "30",
        "rating": "5",
        "reviews": "100",
    }
    params.update(overrides)
    created = research.create_research_product(**params)
    for field, value in (("advertisers", 5), ("delivery_days", 5),
                         ("creative_sources", 3)):
        research.record_observation(
            created["id"], research.source(obs_source_key), field,
            value_num=value)
    return created


# --------------------------------------------------------------------------
# Formules exactes
# --------------------------------------------------------------------------
@pytest.mark.parametrize("sold,expected", [
    (None, None), (0, 0.0), (9, 25.0), (99, 50.0), (999, 75.0),
    (9999, 100.0), (999999, 100.0),
])
def test_formule_demande(sold, expected):
    assert scoring_rules.score_demand(sold) == expected


@pytest.mark.parametrize("price,cost,expected", [
    (None, 10, None), (10, None, None), (10, 0, None),
    (10, 10, 0.0), (20, 10, 50.0), (30, 10, 100.0), (40, 10, 100.0),
])
def test_formule_rentabilite(price, cost, expected):
    assert scoring_rules.score_profitability(price, cost) == expected


@pytest.mark.parametrize("advertisers,expected", [
    (None, None), (0, 0.0), (1, 50.0), (2, 100.0), (10, 100.0),
    (15, 60.0), (20, 20.0), (21, 20.0), (100, 20.0),
])
def test_formule_concurrence(advertisers, expected):
    assert scoring_rules.score_competition(advertisers) == expected


@pytest.mark.parametrize("rating,reviews,expected", [
    (None, 100, None), (5, None, None), (0, 0, 0.0),
    (5, 100, 100.0), (4.5, 200, 93.0), (4, 50, 71.0), (3, 10, 45.0),
])
def test_formule_fournisseur(rating, reviews, expected):
    assert scoring_rules.score_supplier(rating, reviews) == expected


@pytest.mark.parametrize("days,expected", [
    (None, None), (1, 100.0), (7, 100.0), (8, 70.0), (12, 70.0),
    (13, 30.0), (20, 30.0), (21, 0.0), (120, 0.0),
])
def test_formule_livraison(days, expected):
    assert scoring_rules.score_delivery(days) == expected


@pytest.mark.parametrize("sources,expected", [
    (None, None), (0, 0.0), (1, 33.33), (1.5, 50.0), (3, 100.0), (4, 100.0),
])
def test_formule_publicite(sources, expected):
    assert scoring_rules.score_advertising(sources) == expected


def test_formule_demande_ne_devine_pas_les_ventes():
    assert scoring_rules.compute_subscores({})["demand"] is None
    assert scoring_rules.score_demand(None) is None


# --------------------------------------------------------------------------
# Couverture, renormalisation, seuil 50 %
# --------------------------------------------------------------------------
def test_couverture_et_seuil_cinquante_pourcent():
    only_demand = {"demand": 100.0}
    assert scoring_rules.coverage_of(only_demand) == 0.25
    assert scoring_rules.aggregate(only_demand)["score"] is None

    demand_delivery_ads = {"demand": 100.0, "delivery": 100.0,
                           "advertising": 100.0}
    aggregate = scoring_rules.aggregate(demand_delivery_ads)
    assert aggregate["coverage"] == 0.45
    assert aggregate["score"] is None

    half = scoring_rules.aggregate({"demand": 100.0, "profitability": 100.0})
    assert half["coverage"] == 0.5
    assert half["score"] == 100.0


def test_poids_renormalises_sur_les_criteres_disponibles():
    aggregate = scoring_rules.aggregate({"demand": 50.0,
                                         "profitability": 50.0})
    assert aggregate["score"] == 50.0
    weights = {c["criterion"]: c["normalized_weight"]
               for c in aggregate["contributions"]}
    assert weights["demand"] == pytest.approx(0.5)
    assert weights["profitability"] == pytest.approx(0.5)


def test_score_pondere_complet():
    subs = {name: 100.0 for name in scoring_rules.CRITERIA}
    aggregate = scoring_rules.aggregate(subs)
    assert aggregate["coverage"] == 1.0
    assert aggregate["score"] == 100.0
    assert aggregate["missing"] == []


def test_ponderation_officielle_inchangee():
    assert scoring_rules.WEIGHTS == {
        "demand": 0.25, "profitability": 0.25, "competition": 0.15,
        "supplier": 0.15, "delivery": 0.10, "advertising": 0.10,
    }
    assert sum(scoring_rules.WEIGHTS.values()) == pytest.approx(1.0)


def test_priorisation_analyse_approfondie():
    assert scoring_rules.review_flag(None, 0.0, None) == "Données insuffisantes"
    assert scoring_rules.review_flag(85, 1.0, 0.9) == \
        "Mérite une analyse approfondie"
    assert scoring_rules.review_flag(85, 0.6, 0.2) == \
        "Score élevé, confiance à renforcer"
    assert scoring_rules.review_flag(20, 0.6, 0.9) == "Priorité faible"
    assert scoring_rules.review_flag(50, 0.6, 0.9) == "À surveiller"


# --------------------------------------------------------------------------
# Fraîcheur et confiance
# --------------------------------------------------------------------------
@pytest.mark.parametrize("days,expected", [
    (0, 1.0), (7, 1.0), (8, 0.8), (30, 0.8), (31, 0.5), (90, 0.5),
    (91, 0.2), (180, 0.2), (181, 0.0), (None, 0.0),
])
def test_paliers_de_fraicheur(days, expected):
    assert scoring_rules.freshness_factor(days) == expected


def test_score_complet_confiance_et_fraicheur():
    created = full_product()
    result = scoring_service.score_research(created["id"])
    assert result["score"] == 100.0
    assert result["coverage"] == 1.0
    assert result["confidence"] == pytest.approx(1.0)
    assert result["freshness"] == 1.0
    assert result["status"] == "scored"
    assert result["missing"] == []


def test_source_simulee_reduit_la_confiance():
    created = full_product(obs_source_key="simulated", source_key="simulated")
    result = scoring_service.score_research(created["id"])
    assert result["score"] == 100.0
    assert result["confidence"] == pytest.approx(0.3)


# --------------------------------------------------------------------------
# Données manquantes
# --------------------------------------------------------------------------
def test_produit_vide_naffiche_aucun_score_numerique():
    created = research.create_research_product(title=unique("Produit vide"))
    result = scoring_service.score_research(created["id"])
    assert result["score"] is None
    assert result["coverage"] == 0.0
    assert result["status"] == "insufficient"
    assert len(result["missing"]) == 6
    assert all(s is None for s in result["sub_scores"].values())


def test_couverture_partielle_calcule_un_score_explique():
    created = research.create_research_product(
        title=unique("Produit partiel"), sold="9999", cost="10", price="30")
    result = scoring_service.score_research(created["id"])
    assert result["coverage"] == 0.5
    assert result["score"] == 100.0
    assert result["status"] == "scored"
    assert {m["criterion"] for m in result["missing"]} == {
        "competition", "supplier", "delivery", "advertising"}
    assert "renormalisées" in " ".join(result["reasons"])
    assert result["disclaimer"]


def test_valeur_absente_nest_jamais_inventee():
    created = research.create_research_product(title=unique("Sans ventes"),
                                               cost="10", price="50")
    result = scoring_service.score_research(created["id"])
    assert result["sub_scores"]["demand"] is None
    assert result["data"].get("sold") is None
    assert result["coverage"] == 0.25


# --------------------------------------------------------------------------
# Obsolescence
# --------------------------------------------------------------------------
def test_donnees_perimees_marquent_le_score_obsolete():
    created = research.create_research_product(
        title=unique("Produit ancien"), sold="9999", cost="10", price="30",
        observed_at=older(200))
    result = scoring_service.score_research(created["id"])
    assert result["score"] is not None
    assert result["freshness"] == 0.0
    assert result["status"] == "stale"
    assert any("obsolète" in r.lower() for r in result["reasons"])


def test_donnees_recentes_ne_sont_pas_obsoletes():
    created = research.create_research_product(
        title=unique("Produit récent"), sold="9999", cost="10", price="30",
        observed_at=older(2))
    result = scoring_service.score_research(created["id"])
    assert result["status"] == "scored"
    assert result["freshness"] == 1.0


# --------------------------------------------------------------------------
# Versionnement et persistance
# --------------------------------------------------------------------------
def test_version_moteur_et_persistance():
    assert scoring_rules.ENGINE_VERSION == "1.0.0"
    info = scoring_repository.version_info()
    assert info["version"] == "1.0.0"
    assert set(info["weights"]) == set(scoring_rules.CRITERIA)
    assert db.one("SELECT COUNT(*) n FROM scoring_versions "
                  "WHERE version = '1.0.0'")["n"] == 1

    created = full_product()
    result = scoring_service.score_research(created["id"])
    row = db.one("SELECT * FROM research_scores WHERE research_product_id = ?",
                 (created["id"],))
    assert row["engine_version"] == "1.0.0"
    assert json.loads(row["weights"]) == scoring_rules.WEIGHTS
    assert row["status"] == "scored"
    assert result["history_saved"] is True


def test_historique_des_scores_et_explication_des_changements():
    created = research.create_research_product(
        title=unique("Historique"), sold="9", cost="10", price="30")
    first = scoring_service.score_research(created["id"])
    assert first["score"] == pytest.approx(62.5)

    research.record_observation(
        created["id"], research.source("manual"), "sold", value_num=9999)
    second = scoring_service.score_research(created["id"])
    assert second["score"] == 100.0
    assert second["change"]["overall_delta"] == pytest.approx(37.5)
    assert any("Demande" in r for r in second["change"]["reasons"])
    assert any(c["criterion"] == "demand" and c["delta"] == 75.0
               for c in second["change"]["criteria"])

    history = scoring_repository.history(created["id"])
    assert len(history) == 2
    assert [item["score"] for item in history] == [100.0, 62.5]


def test_recalcul_sans_changement_ne_duplique_pas_lhistorique():
    created = full_product()
    scoring_service.score_research(created["id"])
    again = scoring_service.score_research(created["id"])
    assert again["history_saved"] is False
    assert db.one("SELECT COUNT(*) n FROM research_scores "
                  "WHERE research_product_id = ?", (created["id"],))["n"] == 1


def test_cout_livre_inclut_le_portobserve():
    created = research.create_research_product(
        title=unique("Avec port"), sold="9999", cost="10", price="30")
    research.record_observation(
        created["id"], research.source("manual"), "shipping", value_num=2)
    result = scoring_service.score_research(created["id"])
    assert result["data"]["cost"] == 12.0
    assert result["sub_scores"]["profitability"] == 75.0


def test_alerte_de_variation_de_score():
    created = research.create_research_product(
        title=unique("Alerte score"), sold="9", cost="10", price="30")
    scoring_service.score_research(created["id"])
    research.record_observation(
        created["id"], research.source("manual"), "sold", value_num=9999)
    scoring_service.score_research(created["id"])
    row = db.one("SELECT * FROM notifications WHERE kind = 'research_score_changed' "
                 "AND entity_id = ? ORDER BY id DESC LIMIT 1", (created["id"],))
    assert row is not None
    assert "gagne" in row["body"]


# --------------------------------------------------------------------------
# Filtres, comparaison, statistiques
# --------------------------------------------------------------------------
def test_filtres_score_confiance_et_couverture():
    low = full_product(cost="10", price="12", rating="3", reviews="10")
    low_score = scoring_service.score_research(low["id"])["score"]
    high = full_product()
    high_score = scoring_service.score_research(high["id"])["score"]
    assert low_score < high_score

    above = scoring_service.find(min_score=high_score)
    assert all(item["score"] >= high_score for item in above)
    below = scoring_service.find(max_score=low_score)
    assert all(item["score"] <= low_score for item in below)
    assert scoring_service.find(min_confidence=1.1) == []
    insufficient = scoring_service.find(insufficient=True)
    for item in insufficient:
        assert item["status"] == "insufficient"


def test_comparaison_de_produits():
    first = full_product()
    second = research.create_research_product(
        title=unique("À comparer"), sold="9999", cost="10", price="30")
    scoring_service.score_research(first["id"])
    scoring_service.score_research(second["id"])
    items = scoring_service.compare([first["id"], second["id"]])
    assert len(items) == 2
    assert {item["research_id"] for item in items} == {first["id"], second["id"]}
    assert items[0]["engine_version"] == "1.0.0"
    assert "demand" in items[0]["sub_scores"]


def test_statistiques_du_scoring():
    scored = full_product()
    research.create_research_product(title=unique("Non scoré"))
    scoring_service.score_research(scored["id"])
    stats = scoring_service.stats()
    assert stats["scored"] >= 1
    assert stats["unscored"] >= 1
    assert stats["average"] is not None


# --------------------------------------------------------------------------
# Doublons potentiels (protection demandée au Sprint 4.2)
# --------------------------------------------------------------------------
def test_titre_proche_avec_categorie_differente_non_fusionne():
    title = unique("Lampe bureau")
    first = research.create_research_product(title=title, category="Maison")
    second = research.create_research_product(title=title, category="Jardin")
    assert first["created"] is True
    assert second["created"] is True
    assert first["id"] != second["id"]


def test_titre_proche_avec_identifiant_different_non_fusionne():
    title = unique("Chargeur USB")
    first = research.create_research_product(title=title, external_id="A-1")
    second = research.create_research_product(title=title, external_id="B-2")
    assert second["created"] is True
    assert second["id"] != first["id"]


# --------------------------------------------------------------------------
# Migration additive
# --------------------------------------------------------------------------
def test_migration_scoring_sur_base_existante(tmp_path, monkeypatch):
    legacy = tmp_path / "legacy42.db"
    conn = sqlite3.connect(legacy)
    conn.execute(
        "CREATE TABLE research_products ("
        " id INTEGER PRIMARY KEY, supplier_id INTEGER,"
        " supplier_product_id INTEGER, title TEXT NOT NULL, category TEXT,"
        " niche TEXT, cost REAL, suggested_price REAL, margin_ratio REAL,"
        " score REAL, score_breakdown TEXT, ads_signal TEXT,"
        " trend_signal TEXT, competition TEXT,"
        " status TEXT NOT NULL DEFAULT 'new',"
        " created_at TEXT NOT NULL DEFAULT (datetime('now')))")
    conn.execute("INSERT INTO research_products(title) VALUES ('Ancien produit')")
    conn.commit()
    conn.close()

    monkeypatch.setattr(db, "DATA_DIR", tmp_path)
    monkeypatch.setattr(db, "DB_PATH", legacy)
    db.init_db()

    tables = {row[0] for row in db.query(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"research_scores", "scoring_versions"} <= tables
    assert db.one("SELECT COUNT(*) n FROM scoring_versions "
                  "WHERE version = '1.0.0'")["n"] == 1
    assert db.one("SELECT title FROM research_products WHERE id = 1"
                  )["title"] == "Ancien produit"
    columns = {row[1] for row in db.query(
        "PRAGMA table_info(research_scores)")}
    assert {"research_product_id", "engine_version", "weights", "score",
            "coverage", "confidence", "freshness", "sub_scores",
            "missing", "status"} <= columns


# --------------------------------------------------------------------------
# Interface HTTP
# --------------------------------------------------------------------------
def test_pages_scoring_http():
    client = TestClient(app, base_url="http://127.0.0.1:8010")
    for path in ("/research/scoring", "/research/scoring?stale=1",
                 "/research/scoring?insufficient=1",
                 "/research/scoring?min_confidence=0.5"):
        response = client.get(path)
        assert response.status_code == 200, path
        assert "Scoring produit" in response.text
        assert "garantie de ventes" in response.text


def test_calcul_http_et_fiche_produit():
    created = full_product()
    client = TestClient(app, base_url="http://127.0.0.1:8010")
    run = client.post("/research/scoring/run", data={"mode": "all"},
                      follow_redirects=False)
    assert run.status_code == 303
    assert "/research/scoring" in run.headers["location"]

    one = client.post(f"/research/{created['id']}/score",
                      follow_redirects=False)
    assert one.status_code == 303
    assert f"/research/{created['id']}" in one.headers["location"]

    detail = client.get(f"/research/{created['id']}")
    assert detail.status_code == 200
    assert "Scoring produit" in detail.text
    assert "100.0" in detail.text
    assert "Potentiel élevé" in detail.text
    assert "Mérite une analyse approfondie" in detail.text
    assert "Historique des scores" in detail.text


def test_scoring_global_modes():
    created = full_product()
    assert scoring_service.score_all(mode="unscored")["scored"] >= 1
    assert scoring_service.score_all(mode="all")["scored"] >= 1
    assert scoring_service.score_all(mode="stale")["total"] >= 0
    assert scoring_service.stats()["total"] >= 1
    assert created["id"]


def test_fiche_produit_sans_score_affiche_non_calcule():
    created = research.create_research_product(title=unique("Pas encore scoré"))
    detail = TestClient(app, base_url="http://127.0.0.1:8010").get(
        f"/research/{created['id']}")
    assert detail.status_code == 200
    assert "Aucun score enregistré" in detail.text
    assert "Calculer le score" in detail.text


def test_comparaison_http():
    first = full_product()
    second = full_product()
    for item in (first, second):
        scoring_service.score_research(item["id"])
    response = TestClient(app, base_url="http://127.0.0.1:8010").get(
        f"/research/compare?ids={first['id']}&ids={second['id']}")
    assert response.status_code == 200
    assert "Comparaison" in response.text


def test_route_scoring_ne_capture_pas_les_identifiants():
    response = TestClient(app, base_url="http://127.0.0.1:8010").get(
        "/research/scoring")
    assert response.status_code == 200
    response = TestClient(app, base_url="http://127.0.0.1:8010").get(
        "/research/compare")
    assert response.status_code == 200
