"""Moteur de tarification DROPMASTER.

Formule de référence (documentation AutoDS) :

    S = (C + C*M + P) / (1 - F) + K

avec C = coût d'achat + port, M = marge %, P = profit fixe,
F = frais proportionnels, K = frais fixes.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, asdict

ROUND_MODES = ("none", "up_99", "up_90", "up_int", "nearest_50c")


@dataclass
class PriceBreakdown:
    cost: float
    margin_pct: float
    profit_fixed: float
    fee_pct: float
    fee_fixed: float
    round_mode: str
    price_raw: float
    price: float
    profit: float
    margin_on_price_pct: float
    ratio: float
    blocked: bool
    block_reason: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


def round_price(value: float, mode: str = "none") -> float:
    if mode not in ROUND_MODES:
        raise ValueError(f"mode d'arrondi inconnu: {mode}")
    if mode == "none":
        return round(value, 2)
    if mode == "up_int":
        return float(math.ceil(value))
    if mode == "nearest_50c":
        return round(value * 2) / 2
    step = 0.99 if mode == "up_99" else 0.90
    base = math.floor(value)
    candidate = base + step
    if candidate < value - 1e-9:
        candidate = base + 1 + step
    return round(candidate, 2)


def compute_price(
    cost: float,
    margin_pct: float = 0.10,
    profit_fixed: float = 0.0,
    fee_pct: float = 0.15,
    fee_fixed: float = 0.0,
    round_mode: str = "none",
    min_margin_pct: float = 0.0,
) -> PriceBreakdown:
    """Applique la formule S = (C + C*M + P) / (1 - F) + K."""
    cost = float(cost)
    if cost < 0:
        raise ValueError("le coût ne peut pas être négatif")
    if not (0 <= fee_pct < 1):
        raise ValueError("les frais proportionnels doivent être dans [0, 1)")
    if not (0 <= margin_pct < 1):
        raise ValueError("la marge proportionnelle doit être dans [0, 1)")

    raw = (cost + cost * margin_pct + profit_fixed) / (1 - fee_pct) + fee_fixed
    price = round_price(raw, round_mode)

    fees = price * fee_pct + fee_fixed
    profit = price - cost - fees

    margin_on_price = (profit / price * 100) if price else 0.0
    ratio = (price / cost) if cost else 0.0

    blocked = False
    reason = ""
    if price < cost * 1.15:
        blocked = True
        reason = "le prix calculé est inférieur à coût × 1,15"
    elif min_margin_pct and margin_on_price < min_margin_pct:
        blocked = True
        reason = f"marge calculée {margin_on_price:.1f} % < minimum {min_margin_pct:.1f} %"

    return PriceBreakdown(
        cost=round(cost, 2),
        margin_pct=margin_pct,
        profit_fixed=profit_fixed,
        fee_pct=fee_pct,
        fee_fixed=fee_fixed,
        round_mode=round_mode,
        price_raw=round(raw, 4),
        price=price,
        profit=round(profit, 2),
        margin_on_price_pct=round(margin_on_price, 2),
        ratio=round(ratio, 2),
        blocked=blocked,
        block_reason=reason,
    )


def _rule_matches(rule: dict, ctx: dict) -> bool:
    if not rule.get("is_active", 1):
        return False
    scope = rule.get("scope", "global")
    if scope == "global":
        return True
    if scope == "supplier":
        return ctx.get("supplier_id") == rule.get("supplier_id")
    if scope == "store":
        return ctx.get("store_id") == rule.get("store_id")
    if scope == "product":
        return ctx.get("product_id") == rule.get("product_id")
    if scope == "price_band":
        lo = rule.get("min_cost")
        hi = rule.get("max_cost")
        c = ctx.get("cost", 0)
        return (lo is None or c >= lo) and (hi is None or c < hi)
    return False


def pick_rule(rules: list[dict], ctx: dict) -> dict | None:
    """La règle active de plus petite priorité qui matche gagne ; sinon None."""
    candidates = [r for r in rules if _rule_matches(r, ctx)]
    if not candidates:
        return None
    return sorted(candidates, key=lambda r: r.get("priority", 100))[0]


def price_with_rules(rules: list[dict], ctx: dict) -> PriceBreakdown:
    rule = pick_rule(rules, ctx)
    if rule is None:
        raise ValueError("aucune règle de prix ne correspond au contexte")
    return compute_price(
        cost=ctx["cost"],
        margin_pct=rule["margin_pct"],
        profit_fixed=rule["profit_fixed"],
        fee_pct=rule["fee_pct"],
        fee_fixed=rule["fee_fixed"],
        round_mode=rule["round_mode"],
        min_margin_pct=rule.get("min_margin_pct") or 0,
    )


# --- intégration base -------------------------------------------------------

def resolve_price(
    cost: float,
    *,
    supplier_id: int | None = None,
    store_id: int | None = None,
    product_id: int | None = None,
    rules: list[dict] | None = None,
) -> tuple[PriceBreakdown, dict]:
    """Choisit la règle applicable en base et renvoie (calcul, règle)."""
    if rules is None:
        from .db import query

        rules = [dict(r) for r in query(
            "SELECT * FROM pricing_rules WHERE is_active = 1 ORDER BY priority, id"
        )]
    ctx = {"cost": cost, "supplier_id": supplier_id,
           "store_id": store_id, "product_id": product_id}
    rule = pick_rule(rules, ctx)
    if rule is None:
        raise ValueError("aucune règle de prix applicable")
    breakdown = compute_price(
        cost=cost,
        margin_pct=rule["margin_pct"],
        profit_fixed=rule["profit_fixed"],
        fee_pct=rule["fee_pct"],
        fee_fixed=rule["fee_fixed"],
        round_mode=rule["round_mode"],
        min_margin_pct=rule.get("min_margin_pct") or 0,
    )
    return breakdown, rule


def margin_at_price(price: float, cost: float, rule: dict) -> tuple[float, float]:
    """Bénéfice € et marge % d'un prix donné, selon les frais de la règle."""
    fees = price * float(rule.get("fee_pct") or 0) + float(rule.get("fee_fixed") or 0)
    profit = price - cost - fees
    margin = (profit / price * 100) if price else 0.0
    return round(profit, 2), round(margin, 2)
