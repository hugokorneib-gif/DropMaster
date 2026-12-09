"""Tests du moteur de tarification (formule AutoDS)."""
from __future__ import annotations

import pytest

from app.pricing import compute_price, pick_rule, round_price


def test_formule_reference_autods():
    """Contrôle officiel : C=20, M=10 %, P=5, F=15 %, K=0 -> 31,76 €."""
    result = compute_price(
        cost=20, margin_pct=0.10, profit_fixed=5, fee_pct=0.15, fee_fixed=0,
        round_mode="none",
    )
    assert result.price == pytest.approx(31.76, abs=0.01)
    assert result.price_raw == pytest.approx(31.7647, abs=0.001)


def test_benefice_et_ratio():
    result = compute_price(cost=10, margin_pct=0.30, profit_fixed=0,
                           fee_pct=0.029, fee_fixed=0.25, round_mode="none")
    assert result.price == pytest.approx(13.64, abs=0.01)
    assert result.profit == pytest.approx(13.64 - 10 - (13.64 * 0.029 + 0.25), abs=0.01)
    assert result.ratio == pytest.approx(1.36, abs=0.01)


@pytest.mark.parametrize("value,expected", [
    (29.01, 29.99), (29.99, 29.99), (30.00, 30.99), (31.76, 31.99),
])
def test_arrondi_up_99(value, expected):
    assert round_price(value, "up_99") == expected


def test_arrondi_modes():
    assert round_price(12.34, "up_int") == 13
    assert round_price(12.30, "nearest_50c") == 12.5
    assert round_price(12.10, "up_90") == 12.90
    assert round_price(12.345, "none") == 12.35


def test_blocage_prix_sous_cout():
    result = compute_price(cost=10, margin_pct=0.0, profit_fixed=0,
                           fee_pct=0.0, fee_fixed=0, round_mode="none")
    assert result.blocked is True
    assert "coût × 1,15" in result.block_reason


def test_blocage_marge_minimale():
    result = compute_price(cost=10, margin_pct=0.30, profit_fixed=0,
                           fee_pct=0.02, fee_fixed=0, round_mode="none",
                           min_margin_pct=50)
    assert result.blocked is True
    assert "minimum" in result.block_reason


def test_validation_entrees():
    with pytest.raises(ValueError):
        compute_price(cost=-1)
    with pytest.raises(ValueError):
        compute_price(cost=10, fee_pct=1.0)
    with pytest.raises(ValueError):
        compute_price(cost=10, margin_pct=-0.1)
    with pytest.raises(ValueError):
        round_price(10, "inconnu")


def test_priorite_des_regles():
    rules = [
        {"id": 1, "scope": "global", "priority": 100, "is_active": 1},
        {"id": 2, "scope": "supplier", "supplier_id": 7, "priority": 50, "is_active": 1},
        {"id": 3, "scope": "supplier", "supplier_id": 7, "priority": 10, "is_active": 0},
        {"id": 4, "scope": "price_band", "min_cost": 0, "max_cost": 5,
         "priority": 20, "is_active": 1},
    ]
    assert pick_rule(rules, {"supplier_id": 7, "cost": 10})["id"] == 2
    assert pick_rule(rules, {"supplier_id": 8, "cost": 3})["id"] == 4
    assert pick_rule(rules, {"supplier_id": 8, "cost": 50})["id"] == 1
