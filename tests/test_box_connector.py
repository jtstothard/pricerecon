"""Box connector: keyword search through Box's Salesfire API."""

import json
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
import respx

from pricerecon.connectors.box import (
    BOX_SALESFIRE_CLIENT_ID,
    SALESFIRE_SEARCH_URL,
    BoxConnector,
)
from pricerecon.connectors.status import ConnectorDegradedError, ConnectorStatus
from pricerecon.models import StockState

# Trimmed from a live Salesfire response for "RTX 5070", 2026-11-27: one card
# each in stock, in stock discounted, out of stock discounted, out of stock.
FIXTURE = Path(__file__).parent / "fixtures" / "box" / "salesfire_search_rtx_5070.json"


@pytest.mark.asyncio
@respx.mock
async def test_box_parses_salesfire_products() -> None:
    route = respx.get(SALESFIRE_SEARCH_URL).mock(
        return_value=httpx.Response(200, json=json.loads(FIXTURE.read_text(encoding="utf-8")))
    )
    connector = BoxConnector()
    listings = await connector.search("RTX 5070")
    await connector.cleanup()

    params = route.calls.last.request.url.params
    assert params["client_id"] == BOX_SALESFIRE_CLIENT_ID
    assert params["query"] == "RTX 5070"
    assert params["limit"] == "100"

    assert [(listing.title_raw, listing.price, listing.stock_state) for listing in listings] == [
        (
            "MSI GeForce RTX 3050 VENTUS 2X E 6GB OC Graphics Card",
            Decimal("284.99"),
            StockState.IN_STOCK,
        ),
        (
            "MSI GeForce RTX 5060 Ti VENTUS 2X 8G OC PLUS Graphics Card",
            Decimal("509.99"),
            StockState.IN_STOCK,
        ),
        (
            "MSI Geforce RTX 5070 GAMING TRIO 12GB OC Graphics Card",
            Decimal("859.99"),
            StockState.OUT_OF_STOCK,
        ),
        (
            "MSI Geforce RTX 5070 TI VENTUS 3X 16GB OC Graphics Card",
            Decimal("1099.95"),
            StockState.OUT_OF_STOCK,
        ),
    ]
    trio = listings[2]
    assert trio.source == "box"
    assert trio.currency == "GBP"
    assert trio.source_listing_id == "GEFORCE RTX 5070 12G GAMING TRIO OC"
    assert trio.url == "https://box.co.uk/msi-rtx-5070-12g-gaming-trio-oc-graphics-card"
    assert trio.in_stock is False
    assert trio.image_url is not None and trio.image_url.startswith("https://media.box.co.uk/")


@pytest.mark.asyncio
@respx.mock
async def test_box_skips_malformed_products_without_failing_the_search() -> None:
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    payload["products"] = [
        {"id": "NO-PRICE", "title": "Broken", "link": "https://box.co.uk/x"},
        {**payload["products"][0], "price": {"min": 10.0, "currency": "EUR"}},
        payload["products"][1],
    ]
    respx.get(SALESFIRE_SEARCH_URL).mock(return_value=httpx.Response(200, json=payload))
    connector = BoxConnector()
    listings = await connector.search("RTX 5070")
    await connector.cleanup()

    assert [listing.source_listing_id for listing in listings] == [
        "GEFORCE RTX 5060 TI 8G VENTUS 2X OC PLUS"
    ]


@pytest.mark.parametrize(
    ("response", "status"),
    [
        (httpx.Response(500, text="oops"), ConnectorStatus.unknown_error),
        (httpx.Response(200, text="<html>not json</html>"), ConnectorStatus.parse_error),
        (httpx.Response(200, json={"unexpected": True}), ConnectorStatus.parse_error),
    ],
)
@pytest.mark.asyncio
@respx.mock
async def test_box_reports_api_failures_as_degraded(
    response: httpx.Response, status: ConnectorStatus
) -> None:
    respx.get(SALESFIRE_SEARCH_URL).mock(return_value=response)
    connector = BoxConnector()
    with pytest.raises(ConnectorDegradedError) as raised:
        await connector.search("RTX 5070")
    await connector.cleanup()
    assert raised.value.status is status
    assert raised.value.connector_id == "box"


@pytest.mark.asyncio
@respx.mock
async def test_box_reports_timeout() -> None:
    respx.get(SALESFIRE_SEARCH_URL).mock(side_effect=httpx.ReadTimeout("slow"))
    connector = BoxConnector()
    with pytest.raises(ConnectorDegradedError) as raised:
        await connector.search("RTX 5070")
    await connector.cleanup()
    assert raised.value.status is ConnectorStatus.timeout
