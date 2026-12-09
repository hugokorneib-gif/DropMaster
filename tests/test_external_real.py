"""Optional real-external integration tests.

These tests run only when explicitly configured through environment variables.
Missing credentials are skipped and never presented as successful integrations.
"""
from __future__ import annotations

import os

import pytest

from app.connectors.shopify import ShopifyConnector


@pytest.mark.skipif(
    not (os.environ.get("SHOPIFY_TEST_DOMAIN") and os.environ.get("SHOPIFY_TEST_TOKEN")),
    reason="SHOPIFY_TEST_DOMAIN / SHOPIFY_TEST_TOKEN not configured",
)
def test_real_shopify_test_store_connection():
    connector = ShopifyConnector(
        store={"channel": "shopify", "domain": os.environ["SHOPIFY_TEST_DOMAIN"]},
        credentials={"api_token": os.environ["SHOPIFY_TEST_TOKEN"]},
    )

    result = connector.test_connection()

    assert result.ok is True, result.message
    assert result.details["domain"]
