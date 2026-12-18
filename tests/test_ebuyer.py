"""Ebuyer connector: search results from the Frasers storefront's RSC payload."""

from decimal import Decimal
from pathlib import Path

import pytest

import pricerecon.connectors.ebuyer as ebuyer_module
from pricerecon.connectors import discover_connectors
from pricerecon.connectors.ebuyer import EbuyerConnector, extract_products
from pricerecon.connectors.status import ConnectorDegradedError, ConnectorStatus
from pricerecon.models import SourceType, StockState

FIXTURES = Path(__file__).parent / "fixtures" / "ebuyer"
SEARCH_FIXTURE = FIXTURES / "search_rtx_5070.html"
NO_RESULTS_FIXTURE = FIXTURES / "search_no_results.html"
EXPECTED_URL = "https://www.ebuyer.com/search?q=RTX%205070"


@pytest.fixture
def served(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """Serve a fixture from the fingerprinted lane and record the calls."""
    calls: list[tuple[str, str]] = []
    body = SEARCH_FIXTURE.read_text(encoding="utf-8")

    async def fetch(url: str, *, connector_id: str, impersonate: str, timeout: float = 30.0) -> str:
        calls.append((url, impersonate))
        return body

    monkeypatch.setattr(ebuyer_module, "fetch_impersonated", fetch)
    return calls


def test_registry_resolves_the_dedicated_connector() -> None:
    assert discover_connectors()["ebuyer"] is EbuyerConnector


@pytest.mark.asyncio
async def test_search_uses_the_new_url_and_fingerprinted_lane(
    served: list[tuple[str, str]],
) -> None:
    listings = await EbuyerConnector().search("RTX 5070")

    assert served == [(EXPECTED_URL, "chrome124")]
    assert len(listings) == 4


def test_parse_takes_the_current_price_and_builds_product_urls() -> None:
    listings = EbuyerConnector(category="gpu").parse(
        SEARCH_FIXTURE.read_text(encoding="utf-8"), EXPECTED_URL
    )
    by_id = {listing.source_listing_id: listing for listing in listings}

    discounted = by_id["71748303"]
    assert discounted.title_raw == (
        "GeForce RTX 5070 Infinity 3 OC 12GB GDDR7 Graphics Card Triple Fan DLSS 4 PCIe 5.0 HDMI"
    )
    # The card shows £929.99 as current, with the £999.99 was-price struck through.
    assert discounted.price == Decimal("929.99")
    assert discounted.url == (
        "https://www.ebuyer.com/palit-geforce-rtx-5070-infinity-3-oc-12gb-gddr7-graphics-card"
        "-triple-fan-dlss-4-pcie-50-hdmi-717483#colcode=71748303"
    )
    assert discounted.currency == "GBP"
    assert discounted.source == "ebuyer"
    assert discounted.source_type is SourceType.RETAILER
    assert discounted.stock_state is StockState.IN_STOCK
    assert discounted.in_stock is True
    assert discounted.image_url and discounted.image_url.startswith("https://cdn.media.amplience")
    assert discounted.category == "gpu"

    # Not discounted: discountedPrice equals price.
    assert by_id["71573603"].price == Decimal("2599.99")
    assert by_id["75376903"].price == Decimal("3239")


def test_no_results_page_is_an_empty_result_not_an_error() -> None:
    html = NO_RESULTS_FIXTURE.read_text(encoding="utf-8")

    assert extract_products(html) == []
    assert EbuyerConnector().parse(html, EXPECTED_URL) == []


def test_page_without_results_block_is_a_parse_error() -> None:
    html = "<html><body><div class='_0BDY2G_productGrid'></div></body></html>"

    with pytest.raises(ConnectorDegradedError) as excinfo:
        EbuyerConnector().parse(html, EXPECTED_URL)

    assert excinfo.value.status is ConnectorStatus.parse_error


def test_malformed_products_are_skipped() -> None:
    # The payload is a JSON string inside the push call, so its quotes are escaped.
    html = SEARCH_FIXTURE.read_text(encoding="utf-8").replace(r"\"name\":", r"\"nom\":", 1)

    listings = EbuyerConnector().parse(html, EXPECTED_URL)

    assert len(listings) == 3
