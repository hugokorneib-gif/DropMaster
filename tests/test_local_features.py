"""Tests for local business modules introduced during the 1.0 groundwork."""
from __future__ import annotations

from app import ads, assistant, db, finance, studio


def setup_module():
    db.init_db()


def test_finance_net_combines_actual_and_estimated_order_profit():
    before = finance.summary()["profit_net"]
    store_id = db.execute(
        "INSERT INTO stores(name, channel) VALUES (?, 'shopify')",
        ("Finance mixed profit",),
    )
    db.execute(
        """INSERT INTO orders(store_id, external_order_id, profit_actual,
                              profit_estimated)
           VALUES (?, 'finance-actual', 20, 15)""",
        (store_id,),
    )
    db.execute(
        """INSERT INTO orders(store_id, external_order_id, profit_estimated)
           VALUES (?, 'finance-estimated', 10)""",
        (store_id,),
    )
    finance.add_expense("ads", 5)
    finance.add_expense("software", 2)

    summary = finance.summary()

    assert summary["profit_net"] - before == 23


def test_assistant_attributes_margin_by_product_and_distinct_order():
    store_id = db.execute(
        "INSERT INTO stores(name, channel) VALUES (?, 'shopify')",
        ("Assistant product margin",),
    )
    product_id = db.execute(
        "INSERT INTO products(title) VALUES (?)", ("Margin test product",))
    order_id = db.execute(
        """INSERT INTO orders(store_id, external_order_id, total_sale)
           VALUES (?, 'assistant-order', 30)""",
        (store_id,),
    )
    db.execute(
        """INSERT INTO order_items(order_id, product_id, title, quantity,
                                   sale_price, cost_price)
           VALUES (?, ?, 'Margin line 1', 1, 10, 7)""",
        (order_id, product_id),
    )
    db.execute(
        """INSERT INTO order_items(order_id, product_id, title, quantity,
                                   sale_price, cost_price)
           VALUES (?, ?, 'Margin line 2', 2, 10, 7)""",
        (order_id, product_id),
    )

    rows = assistant.least_profitable_products()

    product = next(row for row in rows if row["id"] == product_id)
    assert product["profit"] == 9
    assert product["revenue"] == 30
    assert product["orders"] == 1


def test_ads_csv_detects_comma_delimiter_and_skips_invalid_numeric_rows():
    result = ads.import_csv(
        "product_title,spend,impressions\n"
        "Lamp,12.5,1000\n"
        "Invalid,not-a-number,unknown\n",
        "Meta",
        "ads.csv",
    )

    assert result == {"created": 1, "errors": 1, "platform": "meta"}
    row = db.one(
        "SELECT spend, impressions FROM ads_records WHERE platform = ?",
        ("meta",),
    )
    assert (row["spend"], row["impressions"]) == (12.5, 1000)


def test_studio_reports_ollama_failure_when_using_local_fallback(monkeypatch):
    monkeypatch.setattr(
        studio, "_try_ollama", lambda prompt: (None, "Connection refused"))

    result = studio.generate(
        "seo", {"title": "Lamp", "use_ollama": True})

    assert result["provider"] == "local_template"
    assert result["provider_error"] == "Connection refused"
    job = db.one("SELECT error, is_simulated FROM ai_jobs WHERE id = ?",
                 (result["id"],))
    assert job["error"] == "Connection refused"
    assert job["is_simulated"] == 1
