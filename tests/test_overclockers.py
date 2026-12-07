"""Overclockers connector: template search over a browser-fingerprinted request."""

from decimal import Decimal
from pathlib import Path

import pytest

import pricerecon.connectors.template_connector as template_connector
from pricerecon.connectors.flaresolverr import FlareSolverrClient
from pricerecon.connectors.overclockers import OverclockersConnector
from pricerecon.connectors.status import ConnectorDegradedError, ConnectorStatus
from pricerecon.models import StockState

FIXTURE = Path(__file__).parent / "fixtures" / "overclockers" / "search_mixed.html"


@pytest.mark.asyncio
async def test_overclockers_searches_with_fingerprinted_request(monkeypatch) -> None:
    calls: list[tuple[str, str, str]] = []

    async def fetch(url: str, *, connector_id: str, impersonate: str, timeout: float = 30.0) -> str:
        calls.append((url, connector_id, impersonate))
        return FIXTURE.read_text(encoding="utf-8")

    async def request_html(_self, url: str) -> str:
        raise AssertionError("Overclockers must not go through FlareSolverr")

    monkeypatch.setattr(template_connector, "fetch_impersonated", fetch)
    monkeypatch.setattr(FlareSolverrClient, "request_html", request_html)
    connector = OverclockersConnector(flaresolverr_url="http://solverr.test/v1")

    listings = await connector.search("RTX 5070")
    await connector.cleanup()

    # The search form's parameter is q; /search/?query= ignores the query.
    assert calls == [
        ("https://www.overclockers.co.uk/search?q=RTX+5070", "overclockers", "chrome124")
    ]
    assert [(listing.title_raw, listing.price, listing.stock_state) for listing in listings] == [
        (
            "Gigabyte GeForce RTX 5070 Aorus Infinity 12GB GDDR7 Graphics Card",
            Decimal("929.99"),
            StockState.IN_STOCK,
        ),
        (
            "Zotac GeForce RTX 5070 Solid OC 12GB GDDR7 PCI-Express Graphics Card",
            Decimal("799.99"),
            StockState.IN_STOCK,
        ),
        (
            "OcUK Gaming Zirconium Ice - AMD Ryzen 9800X3D, Radeon RX 9070 XT Gaming PC",
            Decimal("2799.98"),
            StockState.IN_STOCK,
        ),
        (
            "PowerColor Radeon RX 9070 XT Red Devil 16GB GDDR6 PCI-Express Graphics Card",
            Decimal("899.99"),
            StockState.OUT_OF_STOCK,
        ),
        (
            "Asrock Radeon RX 9070 XT Taichi OC 16GB GDDR6 PCI-Express Graphics Card",
            Decimal("999.95"),
            StockState.OUT_OF_STOCK,
        ),
    ]
    first = listings[0]
    assert first.source == "overclockers"
    assert first.currency == "GBP"
    assert first.url == (
        "https://www.overclockers.co.uk/"
        "gigabyte-geforce-rtx-5070-aorus-infinity-12gb-gddr7-graphics-card/GRA-GIG-08796.html"
    )
    assert first.source_listing_id == "GRA-GIG-08796.html"
    assert first.image_url is not None and first.image_url.startswith(
        "https://www.overclockers.co.uk/"
    )


def test_overclockers_fixture_guards_the_vat_and_discount_traps() -> None:
    """The fixture keeps the markup that made naive parsing wrong."""
    html = FIXTURE.read_text(encoding="utf-8")
    # Tracking JSON carries the ex-VAT price (774.99) for the £929.99 card.
    assert "&quot;price&quot;:774.99" in html
    # The discounted card shows its old price before the current one.
    assert "Price reduced from" in html
    assert "Built To Order" in html and "Pre Order" in html


@pytest.mark.asyncio
async def test_overclockers_reports_challenge_as_bot_blocked(monkeypatch) -> None:
    async def fetch(url: str, *, connector_id: str, impersonate: str, timeout: float = 30.0) -> str:
        raise ConnectorDegradedError(
            status=ConnectorStatus.bot_blocked,
            message="challenged",
            connector_id=connector_id,
            detail={"url": url, "evidence": "cf-mitigated: challenge"},
        )

    monkeypatch.setattr(template_connector, "fetch_impersonated", fetch)
    connector = OverclockersConnector()
    with pytest.raises(ConnectorDegradedError) as raised:
        await connector.search("RTX 5070")
    await connector.cleanup()
    assert raised.value.status is ConnectorStatus.bot_blocked
    assert raised.value.connector_id == "overclockers"
