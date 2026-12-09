"""Business Intelligence locale : CA, marges, dépenses saisies, export."""
from __future__ import annotations

import csv
import io

from . import db


def summary() -> dict:
    def amount(sql: str, params: tuple = ()) -> float:
        row = db.one(sql, params)
        return float(row[0] or 0) if row else 0.0

    def scalar(sql: str, params: tuple = ()) -> int:
        row = db.one(sql, params)
        return int(row[0] or 0) if row else 0

    revenue = amount(
        "SELECT SUM(total_sale) FROM orders WHERE status NOT IN ('cancelled','refunded')")
    cost = amount(
        "SELECT SUM(total_cost) FROM orders WHERE status NOT IN ('cancelled','refunded')")
    fees = amount(
        "SELECT SUM(fees_total) FROM orders WHERE status NOT IN ('cancelled','refunded')")
    refunds = amount("SELECT SUM(refunded_total) FROM orders")
    ads = amount("SELECT SUM(amount) FROM finance_expenses WHERE kind = 'ads'")
    other = amount("SELECT SUM(amount) FROM finance_expenses WHERE kind != 'ads'")
    estimated = amount(
        "SELECT SUM(COALESCE(profit_estimated, 0)) FROM orders "
        "WHERE status NOT IN ('cancelled','refunded')")
    actual = amount(
        "SELECT SUM(COALESCE(profit_actual, 0)) FROM orders "
        "WHERE status NOT IN ('cancelled','refunded') AND profit_actual IS NOT NULL")
    profit_before_expenses = amount(
        "SELECT SUM(COALESCE(profit_actual, profit_estimated, 0)) FROM orders "
        "WHERE status NOT IN ('cancelled','refunded')")
    net = profit_before_expenses - ads - other
    return {
        "revenue": revenue,
        "product_cost": cost,
        "marketplace_fees": fees,
        "refunds": refunds,
        "ads_spend": ads,
        "other_expenses": other,
        "profit_estimated": estimated,
        "profit_actual": actual,
        "profit_net": net,
        "orders": scalar("SELECT COUNT(*) FROM orders"),
        "stores": scalar("SELECT COUNT(*) FROM stores"),
    }


def by_store() -> list[dict]:
    rows = db.query(
        """SELECT s.id, s.name, s.channel,
                  COUNT(o.id) AS orders,
                  SUM(o.total_sale) AS revenue,
                  SUM(COALESCE(o.profit_actual, o.profit_estimated, 0)) AS profit
           FROM stores s
           LEFT JOIN orders o ON o.store_id = s.id
             AND o.status NOT IN ('cancelled','refunded')
           GROUP BY s.id
           ORDER BY revenue DESC"""
    )
    return [dict(r) for r in rows]


def add_expense(kind: str, amount: float, *, store_id=None, notes="",
                occurred_at: str | None = None) -> int:
    return db.execute(
        """INSERT INTO finance_expenses(store_id, kind, amount, occurred_at, notes)
           VALUES (?,?,?, COALESCE(?, datetime('now')), ?)""",
        (store_id or None, kind.strip(), float(amount), occurred_at, notes.strip() or None),
    )


def expenses(limit: int = 100) -> list:
    return db.query("SELECT * FROM finance_expenses ORDER BY id DESC LIMIT ?", (limit,))


def accounting_csv() -> bytes:
    rows = db.query(
        """SELECT o.id, o.order_number, o.created_at, o.status, o.total_sale,
                  o.total_cost, o.fees_total, o.refunded_total,
                  COALESCE(o.profit_actual, o.profit_estimated) AS profit
           FROM orders o ORDER BY o.id"""
    )
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow(["id", "order_number", "created_at", "status", "total_sale",
                     "total_cost", "fees_total", "refunded_total", "profit"])
    for row in rows:
        writer.writerow([row[k] for k in (
            "id", "order_number", "created_at", "status", "total_sale",
            "total_cost", "fees_total", "refunded_total", "profit")])
    return buf.getvalue().encode("utf-8-sig")
