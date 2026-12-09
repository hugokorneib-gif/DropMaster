"""AI Business Manager local : réponses déterministes sur les données réelles.

Aucune statistique n'est inventée. Si une donnée manque, la réponse le dit.
"""
from __future__ import annotations

from . import db


def _money(v) -> str:
    try:
        return f"{float(v):,.2f} €".replace(",", " ").replace(".", ",")
    except (TypeError, ValueError):
        return "—"


def least_profitable_products(limit: int = 5) -> list[dict]:
    rows = db.query(
        """SELECT p.id, p.title,
                  SUM((oi.sale_price - oi.cost_price) * oi.quantity) AS profit,
                  SUM(oi.sale_price * oi.quantity) AS revenue,
                  COUNT(DISTINCT o.id) AS orders
           FROM products p
           JOIN order_items oi ON oi.product_id = p.id
           JOIN orders o ON o.id = oi.order_id
           WHERE o.status NOT IN ('cancelled','refunded')
             AND o.created_at >= datetime('now','-7 days')
           GROUP BY p.id
           ORDER BY profit ASC, revenue ASC
           LIMIT ?""",
        (limit,),
    )
    return [dict(r) for r in rows]


def worst_supplier() -> dict | None:
    row = db.one(
        """SELECT s.id, s.name,
                  SUM(COALESCE(so.total_cost, 0)) AS cost,
                  COUNT(so.id) AS orders
           FROM suppliers s
           LEFT JOIN supplier_orders so ON so.supplier_id = s.id
           GROUP BY s.id
           ORDER BY cost DESC
           LIMIT 1"""
    )
    return dict(row) if row and row["id"] else None


def products_to_watch() -> list[dict]:
    rows = db.query(
        """SELECT p.id, p.title, p.status, d.state AS draft_state
           FROM products p
           LEFT JOIN drafts d ON d.product_id = p.id
           WHERE d.state = 'failed' OR p.status = 'paused'
           ORDER BY p.id DESC LIMIT 20"""
    )
    return [dict(r) for r in rows]


def risky_orders() -> list[dict]:
    rows = db.query(
        """SELECT id, order_number, status, review_required, review_reason,
                  profit_estimated, profit_actual
           FROM orders
           WHERE review_required = 1
              OR COALESCE(profit_actual, profit_estimated, 0) < 0
              OR status IN ('error')
           ORDER BY id DESC LIMIT 20"""
    )
    return [dict(r) for r in rows]


def prices_to_fix() -> list[dict]:
    rows = db.query(
        """SELECT p.id, p.title, d.state, d.payload
           FROM products p
           JOIN drafts d ON d.product_id = p.id
           WHERE d.state = 'failed'
           ORDER BY p.id DESC LIMIT 20"""
    )
    return [dict(r) for r in rows]


def answer(question: str) -> dict:
    q = (question or "").strip().lower()
    evidence: list[dict] = []
    text = ""
    if "moins rentab" in q or "least profit" in q:
        evidence = least_profitable_products()
        if not evidence:
            text = ("Aucun produit avec des commandes sur 7 jours. "
                    "Le bénéfice réel n'est calculé qu'après import de commandes.")
        else:
            lines = [
                f"#{r['id']} {r['title'][:60]} — bénéfice {_money(r['profit'])} "
                f"sur {r['orders']} commande(s)"
                for r in evidence
            ]
            text = ("Cinq produits à plus faible marge brute estimée "
                    "(7 jours, données locales) :\n" + "\n".join(lines))
    elif "fournisseur" in q and ("perd" in q or "coût" in q or "argent" in q):
        row = worst_supplier()
        if not row or not row.get("orders"):
            text = "Aucune commande fournisseur enregistrée : aucun coût réel à comparer."
        else:
            evidence = [row]
            text = (f"Le fournisseur « {row['name']} » concentre {_money(row['cost'])} "
                    f"de coûts sur {row['orders']} commande(s) fournisseur.")
    elif "surveiller" in q or "watch" in q:
        evidence = products_to_watch()
        text = (f"{len(evidence)} produit(s) en brouillon bloqué ou en pause."
                if evidence else "Aucun produit à surveiller pour l'instant.")
    elif "risque" in q or "risk" in q:
        evidence = risky_orders()
        text = (f"{len(evidence)} commande(s) à risque (revue, perte ou erreur)."
                if evidence else "Aucune commande à risque dans la base locale.")
    elif "prix" in q or "corriger" in q:
        evidence = prices_to_fix()
        text = (f"{len(evidence)} fiche(s) dont le prix est bloqué par le moteur tarifaire."
                if evidence else "Aucun prix bloqué.")
    else:
        text = (
            "Questions prises en charge sur les données locales : "
            "produits les moins rentables, fournisseur le plus coûteux, "
            "produits à surveiller, commandes à risque, prix à corriger. "
            "Aucune donnée externe n'est inventée."
        )
    return {"question": question, "answer": text, "evidence": evidence, "provider": "local"}
