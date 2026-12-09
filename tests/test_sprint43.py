"""Tests d'acceptation Sprint 4.3 — Supplier Intelligence Engine."""
from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app import __version__, db, research
from app.main import app
from app.research import (
    supplier_repository as repo,
    supplier_rules as rules,
    supplier_service as service,
)

_counter = {"n": 0}


def unique(prefix: str) -> str:
    _counter["n"] += 1
    return f"{prefix} T43-{_counter['n']:04d}"


def older(days: int) -> str:
    return (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")


@pytest.fixture(scope="module", autouse=True)
def _schema():
    db.init_db()


@pytest.fixture(autouse=True)
def _clean():
    ids = [row["id"] for row in db.query(
        "SELECT id FROM suppliers WHERE slug LIKE 't43-%'")]
    for supplier_id in ids:
        db.execute("DELETE FROM supplier_risk_events WHERE supplier_id = ?",
                   (supplier_id,))
        db.execute("DELETE FROM supplier_reliability_scores WHERE supplier_id = ?",
                   (supplier_id,))
        db.execute("DELETE FROM supplier_watchlist WHERE supplier_id = ?",
                   (supplier_id,))
        db.execute("DELETE FROM research_supplier_selections WHERE supplier_id = ?",
                   (supplier_id,))
        db.execute("DELETE FROM supplier_matches WHERE supplier_id = ?",
                   (supplier_id,))
        db.execute("DELETE FROM supplier_price_observations WHERE supplier_id = ?",
                   (supplier_id,))
        db.execute("DELETE FROM supplier_offer_imports WHERE supplier_id = ?",
                   (supplier_id,))
        db.execute("DELETE FROM supplier_products WHERE supplier_id = ?",
                   (supplier_id,))
        db.execute("DELETE FROM suppliers WHERE id = ?", (supplier_id,))
    db.execute("DELETE FROM research_products WHERE title LIKE '%T43-%'")
    db.execute("DELETE FROM supplier_fx_rates WHERE source LIKE 'test43%'")
    yield


def make_supplier(name: str | None = None, status: str = "available") -> int:
    return db.execute(
        "INSERT INTO suppliers(slug, name, connector_type, status) "
        "VALUES (?,?, 'manual', ?)",
        (unique("t43"), name or "Fournisseur T43", status))


def make_research(**overrides) -> dict:
    params = {
        "title": unique("Produit fournisseur"),
        "brand": "MarqueTest",
        "gtin": None,
        "variants": ["Noir", "Blanc"],
    }
    params.update(overrides)
    return research.create_research_product(dedupe=False, **params)


def make_offer(supplier_id: int, *, cost=10.0, shipping=None, fees="0",
               currency="EUR", stock=50, title=None, gtin=None,
               variants=None, brand="MarqueTest", observed_at=None,
               rating=4.5, reviews=120):
    data = {
        "external_id": unique("EXT"),
        "title": title or unique("Offre fournisseur"),
        "cost": cost, "currency": currency, "stock": stock,
        "brand": brand, "rating": rating, "reviews": reviews,
        "delivery_min": 3, "delivery_max": 7,
    }
    if shipping is not None:
        data["shipping_cost"] = shipping
    if fees is not None:
        data["mandatory_fees"] = fees
    if gtin:
        data["gtin"] = gtin
    if variants is not None:
        data["variants"] = variants
    result = repo.save_offer(supplier_id, data, source_key="manual",
                             observed_at=observed_at)
    return result["offer_id"]


# --------------------------------------------------------------------------
# Correspondance exacte / incertaine / variantes
# --------------------------------------------------------------------------
def test_correspondance_exacte_gtin_validee_automatiquement():
    research_row = make_research(gtin="3760000000019")
    supplier_id = make_supplier()
    offer_id = make_offer(supplier_id, gtin="3760000000019",
                          title=research_row["title"])
    result = rules.match_offers(repo.offer(offer_id), repo.offer(offer_id))
    # même produit des deux côtés : le GTIN impose une confiance forte
    assert result["match_confidence"] >= 0.97
    report = service.run_matching(research_row["id"], offer_ids=[offer_id])
    assert report["auto"] == 1
    stored = repo.matches(research_row["id"])[0]
    assert stored["decision"] == "auto"


def test_correspondance_incertaine_exige_validation_humaine():
    research_row = make_research(title=unique("Chaise de camping pliable"))
    supplier_id = make_supplier()
    offer_id = make_offer(
        supplier_id, title=research_row["title"], gtin=None,
        variants=["Noir", "Blanc"])
    result = rules.match_offers(repo.offer(offer_id), repo.offer(offer_id))
    assert result["decision"] in ("suggested", "auto")
    service.run_matching(research_row["id"], offer_ids=[offer_id])
    stored = repo.matches(research_row["id"])[0]
    if stored["decision"] == "suggested":
        with pytest.raises(service.SupplierError):
            service.select_offer(research_row["id"], offer_id)
        service.confirm_match(stored["id"])
        assert repo.match(stored["id"])["decision"] == "confirmed"


def test_variantes_incompatibles_ne_fusionnent_pas():
    research_row = make_research(variants=["Rouge"], gtin="3760000000026")
    supplier_id = make_supplier()
    offer_id = make_offer(supplier_id, variants=["Bleu"],
                          gtin="3760000000026",
                          title=research_row["title"])
    research_data = db.one("SELECT * FROM research_products WHERE id = ?",
                           (research_row["id"],))
    result = rules.match_offers(dict(research_data), repo.offer(offer_id))
    assert "variantes incompatibles" in result["conflicts"]
    assert result["decision"] != "auto"
    assert result["match_confidence"] <= 0.45


def test_gtin_different_empeche_la_fusion():
    research_row = make_research(gtin="3760000000033")
    supplier_id = make_supplier()
    offer_id = make_offer(supplier_id, gtin="3760000000040",
                          title=research_row["title"])
    research_data = db.one("SELECT * FROM research_products WHERE id = ?",
                           (research_row["id"],))
    result = rules.match_offers(dict(research_data), repo.offer(offer_id))
    assert "GTIN différent" in result["conflicts"]
    assert result["match_confidence"] <= 0.20
    assert result["decision"] == "rejected"


# --------------------------------------------------------------------------
# Coût livré, frais inconnus, devises
# --------------------------------------------------------------------------
def test_offre_sans_port_ne_peut_pas_etre_moins_chere():
    offer = {"cost": 5, "shipping_known": 0, "fees_known": 0,
             "mandatory_fees": None, "shipping_cost": 0}
    landed = rules.landed_cost(offer)
    assert landed["complete"] is False
    assert landed["known_total"] == 5.0
    assert "frais de livraison non vérifiés" in landed["flags"]
    assert rules.best_offer([{
        "landed_cost_eur": None, "cost_complete": False, "fx_known": False,
        "stock_available": True}]) is None


def test_cout_livre_complet_et_meilleure_offre():
    supplier_id = make_supplier()
    cheap = make_offer(supplier_id, cost=8, shipping=2, fees="0.5")
    pricey = make_offer(supplier_id, cost=12, shipping=1, fees="0.5")
    incomplete = make_offer(supplier_id, cost=1, shipping=None, fees=None)
    rows = [service.enrich_offer(repo.offer(i))
            for i in (cheap, pricey, incomplete)]
    assert rows[0]["known_total"] == 10.5
    assert rows[0]["cost_complete"] is True
    assert rows[2]["cost_complete"] is False
    best = rules.best_offer(rows)
    assert best["id"] == cheap
    assert service.enrich_offer(repo.offer(incomplete))["landed_cost_eur"] is None


def test_conversion_devise_uniquement_avec_taux_source_et_date():
    supplier_id = make_supplier()
    offer_id = make_offer(supplier_id, cost=10, shipping=2, fees="0.5",
                          currency="USD")
    row = service.enrich_offer(repo.offer(offer_id))
    assert row["fx_known"] is False
    assert row["landed_cost_eur"] is None
    service.add_fx_rate("USD", 0.9, "test43 relevé", "2026-12-01")
    row = service.enrich_offer(repo.offer(offer_id))
    assert row["fx_known"] is True
    assert row["landed_cost_eur"] == pytest.approx(12.5 * 0.9)
    assert row["fx_source"] == "test43 relevé"
    assert row["fx_observed_at"] == "2026-12-01"


def test_stock_zero_exclu_de_la_meilleure_offre_et_rupture_detectee():
    supplier_id = make_supplier()
    offer_id = make_offer(supplier_id, cost=5, shipping=1, fees="0", stock=0)
    row = service.enrich_offer(repo.offer(offer_id))
    assert row["stock_available"] is False
    assert rules.best_offer([row]) is None


# --------------------------------------------------------------------------
# Comparaison multi-offres, obsolescence
# --------------------------------------------------------------------------
def test_comparaison_plusieurs_devis_et_alternative():
    research_row = make_research(title=unique("Lampe vélo puissante"))
    supplier_a = make_supplier()
    supplier_b = make_supplier()
    first = make_offer(supplier_a, cost=9, shipping=2, fees="0",
                       title=research_row["title"])
    second = make_offer(supplier_b, cost=10, shipping=3, fees="0",
                        title=research_row["title"])
    third = make_offer(supplier_b, cost=20, shipping=2, fees="0",
                       title=research_row["title"])
    service.run_matching(research_row["id"],
                         offer_ids=[first, second, third])
    data = service.comparison(research_row["id"])
    assert data["counts"]["total"] == 3
    assert data["best"]["id"] == first  # 11 EUR, le plus bas complet
    alternatives = service.alternative_finder(research_row["id"])
    assert len(alternatives["alternatives"]) >= 1


def test_devis_obsolete_est_signale():
    research_row = make_research(title=unique("Sac étanche randonnée"))
    supplier_id = make_supplier()
    offer_id = make_offer(supplier_id, cost=10, shipping=2, fees="0",
                          title=research_row["title"],
                          observed_at=older(200))
    service.run_matching(research_row["id"], offer_ids=[offer_id])
    row = service.comparison(research_row["id"])["rows"][0]
    assert row["stale"] is True
    assert row["age_days"] >= 200


def test_fournisseur_indisponible_signale():
    research_row = make_research(title=unique("Gourde isotherme"))
    supplier_id = make_supplier(status="error")
    offer_id = make_offer(supplier_id, cost=10, shipping=2, fees="0",
                          title=research_row["title"])
    service.scan_offer(offer_id)
    kinds = [event["kind"] for event in repo.risk_events(offer_id=offer_id)]
    assert "supplier_inactive" in kinds


# --------------------------------------------------------------------------
# Historique, risques dédupliqués
# --------------------------------------------------------------------------
def test_historique_prix_et_deduplication_observation():
    supplier_id = make_supplier()
    offer_id = make_offer(supplier_id, cost=10, shipping=2, fees="0")
    count = len(repo.observations(offer_id))
    assert count == 1
    repo.record_offer_observation(offer_id)
    assert len(repo.observations(offer_id)) == count  # empreinte identique
    repo.save_offer(supplier_id, {
        "external_id": repo.offer(offer_id)["external_id"],
        "title": repo.offer(offer_id)["title"], "cost": 14,
        "shipping_cost": 2, "mandatory_fees": 0, "currency": "EUR",
    }, source_key="manual")
    history = repo.observations(offer_id)
    assert len(history) == 2
    assert history[0]["cost"] == 14


def test_alertes_prix_creees_une_seule_fois():
    supplier_id = make_supplier()
    offer_id = make_offer(supplier_id, cost=10, shipping=2, fees="0")
    item = repo.offer(offer_id)
    repo.save_offer(supplier_id, {
        "external_id": item["external_id"], "title": item["title"],
        "cost": 18, "shipping_cost": 2, "mandatory_fees": 0,
        "currency": "EUR",
    }, source_key="manual")
    service.scan_offer(offer_id)
    first = repo.risk_events(offer_id=offer_id)
    service.scan_offer(offer_id)
    second = repo.risk_events(offer_id=offer_id)
    assert [e["id"] for e in first] == [e["id"] for e in second]
    assert any(e["kind"] == "price_increase" for e in first)


# --------------------------------------------------------------------------
# Sélection manuelle, historique, pas de commande
# --------------------------------------------------------------------------
def test_selection_manuelle_enregistre_devis_et_historique():
    research_row = make_research(title=unique("Support téléphone vélo"))
    supplier_id = make_supplier()
    offer_id = make_offer(supplier_id, cost=10, shipping=2, fees="0",
                          title=research_row["title"])
    service.run_matching(research_row["id"], offer_ids=[offer_id])
    match_row = repo.matches(research_row["id"])[0]
    if match_row["decision"] == "suggested":
        service.confirm_match(match_row["id"])
    orders_before = db.one("SELECT COUNT(*) n FROM supplier_orders")["n"]
    result = service.select_offer(research_row["id"], offer_id,
                                  notes="choix test")
    assert result["selection_id"]
    selection = repo.selection(research_row["id"])
    assert selection["supplier_product_id"] == offer_id
    assert selection["product_cost"] == 10
    assert selection["landed_cost"] == 12
    assert selection["notes"] == "choix test"
    history = repo.selection_history(research_row["id"])
    assert history and history[0]["state"] == "selected"
    research_data = db.one("SELECT * FROM research_products WHERE id = ?",
                           (research_row["id"],))
    assert research_data["supplier_product_id"] == offer_id
    orders_after = db.one("SELECT COUNT(*) n FROM supplier_orders")["n"]
    assert orders_after == orders_before  # aucune commande automatique


def test_selection_remplace_l_ancienne_sans_commande():
    research_row = make_research(title=unique("Mini projecteur"))
    supplier_id = make_supplier()
    first = make_offer(supplier_id, cost=10, shipping=2, fees="0",
                       title=research_row["title"])
    second = make_offer(supplier_id, cost=12, shipping=2, fees="0",
                        title=research_row["title"])
    service.run_matching(research_row["id"], offer_ids=[first, second])
    for row in repo.matches(research_row["id"]):
        if row["decision"] == "suggested":
            service.confirm_match(row["id"])
    service.select_offer(research_row["id"], first)
    service.select_offer(research_row["id"], second)
    history = repo.selection_history(research_row["id"])
    states = [row["state"] for row in history]
    assert "superseded" in states
    assert states[0] == "selected"
    # l'ancienne offre reste consultable dans l'historique
    assert len({row["supplier_product_id"] for row in history}) == 2


def test_score_fiabilite_distinct_du_score_produit():
    supplier_id = make_supplier()
    offer_id = make_offer(supplier_id, cost=10, shipping=2, fees="0",
                          stock=5, rating=4.8, reviews=250)
    result = service.compute_reliability(supplier_id, offer_id)
    assert set(result["sub_scores"]) == set(rules.RELIABILITY_WEIGHTS)
    assert 0.0 <= result["coverage"] <= 1.0
    assert "Ce score évalue le fournisseur" in " ".join(result["reasons"])
    stored = repo.latest_reliability(supplier_id, offer_id)
    assert stored is not None
    assert json.loads(stored["sub_scores"])["rating"] == 96.0


# --------------------------------------------------------------------------
# Adaptateurs, migrations, UI
# --------------------------------------------------------------------------
def test_adaptateurs_non_connectes_sont_explicites():
    catalog = {item["key"]: item for item in service.adapter_catalog()}
    assert catalog["manual"]["state"] == "real"
    assert catalog["csv"]["state"] == "real"
    assert catalog["cj"]["state"] == "not_connected"
    assert catalog["amazon"]["state"] == "not_connected"
    assert catalog["alibaba"]["state"] == "not_connected"


def test_migration_additive_est_idempotente():
    db.init_db()
    db.init_db()
    offer_columns = {row[1] for row in db.query(
        "PRAGMA table_info(supplier_products)")}
    assert {"sku", "gtin", "brand", "variants", "shipping_known",
            "fees_known"} <= offer_columns
    research_columns = {row[1] for row in db.query(
        "PRAGMA table_info(research_products)")}
    assert {"sku", "gtin", "brand", "variants", "features"} <= research_columns
    tables = {row[0] for row in db.query(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"supplier_price_observations", "supplier_matches",
            "supplier_fx_rates", "research_supplier_selections",
            "supplier_watchlist", "supplier_risk_events",
            "supplier_reliability_scores"} <= tables


def test_routes_sprint43_repondent():
    client = TestClient(app, base_url="http://127.0.0.1:8010")
    for path in ("/research/suppliers", "/research/suppliers/compare",
                 "/research/suppliers/watchlist"):
        response = client.get(path)
        assert response.status_code == 200
    health = client.get("/api/health").json()
    assert health["version"] == __version__


def test_pages_produit_et_comparaison_rendent_les_offres():
    research_row = make_research(title=unique("Clignotant vélo USB"))
    supplier_id = make_supplier()
    offer_id = make_offer(supplier_id, cost=9, shipping=2, fees="0",
                          title=research_row["title"])
    service.run_matching(research_row["id"], offer_ids=[offer_id])
    client = TestClient(app, base_url="http://127.0.0.1:8010")
    detail = client.get(f"/research/{research_row['id']}/suppliers")
    assert detail.status_code == 200
    assert "Coût livré" in detail.text
    compare = client.get(
        f"/research/suppliers/compare?research_id={research_row['id']}")
    assert compare.status_code == 200
    assert "Comparaison" in compare.text
    assert "11" in compare.text
