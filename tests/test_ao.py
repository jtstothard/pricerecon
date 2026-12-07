"""AO.com connector: lister-data JSON from the search results page."""

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

import pricerecon.connectors.ao as ao_module
from pricerecon.connectors.ao import AOConnector
from pricerecon.connectors.flaresolverr import FlareSolverrClient
from pricerecon.connectors.status import ConnectorDegradedError, ConnectorStatus
from pricerecon.models import SourceType, StockState

FIXTURES = Path(__file__).parent / "fixtures" / "ao"
SEARCH_FIXTURE = FIXTURES / "search_rtx_5070.html"
CHALLENGE_FIXTURE = FIXTURES / "cloudflare-challenge.html"
EXPECTED_URL = "https://ao.com/l/search/101/99/?search=RTX+5070&pagesize=60"


def _challenged(url: str, connector_id: str) -> ConnectorDegradedError:
    return ConnectorDegradedError(
        status=ConnectorStatus.bot_blocked,
        message="challenged",
        connector_id=connector_id,
        detail={"url": url},
    )


@pytest.fixture
def challenged_direct_lane(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []

    async def fetch(url: str, *, connector_id: str, impersonate: str, timeout: float = 30.0) -> str:
        calls.append(url)
        raise _challenged(url, connector_id)

    monkeypatch.setattr(ao_module, "fetch_impersonated", fetch)
    return calls


@pytest.mark.asyncio
async def test_ao_parses_lister_data_through_flaresolverr(
    monkeypatch: pytest.MonkeyPatch, challenged_direct_lane: list[str]
) -> None:
    solver_calls: list[tuple[str, int]] = []

    async def request_html(self: Any, url: str, *, max_timeout: int = 60000) -> str:
        solver_calls.append((url, max_timeout))
        assert self.timeout > max_timeout / 1000, "HTTP timeout must outlast the solve"
        return SEARCH_FIXTURE.read_text(encoding="utf-8")

    monkeypatch.setattr(FlareSolverrClient, "request_html", request_html)
    connector = AOConnector(flaresolverr_url="http://solverr.test/v1")
    listings = await connector.search("RTX 5070")

    assert challenged_direct_lane == [EXPECTED_URL]
    assert [url for url, _ in solver_calls] == [EXPECTED_URL]
    # AO's challenge takes about two minutes to solve; the default 60 s cap fails.
    assert solver_calls[0][1] >= 150_000

    assert [
        (listing.source_listing_id, listing.price, listing.stock_state) for listing in listings
    ] == [
        ("G815LR-TT281W", Decimal("2799"), StockState.IN_STOCK),
        ("GU606AR-TB016W", Decimal("3199"), StockState.IN_STOCK),
        ("3XS-174816", Decimal("1649"), StockState.OUT_OF_STOCK),
    ]
    first = listings[0]
    assert first.source == "ao"
    assert first.source_type is SourceType.RETAILER
    assert first.currency == "GBP"
    assert first.title_raw.startswith("ASUS ROG Strix G18 G815LR-TT281W")
    assert first.url.startswith("https://ao.com/product/g815lrtt281w-")
    assert first.in_stock is True
    assert listings[2].in_stock is False
    assert first.image_url is not None and first.image_url.startswith("https://media.ao.com/")


@pytest.mark.asyncio
async def test_ao_uses_direct_lane_when_cloudflare_lets_it_through(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fetch(url: str, *, connector_id: str, impersonate: str, timeout: float = 30.0) -> str:
        return SEARCH_FIXTURE.read_text(encoding="utf-8")

    async def request_html(self: Any, url: str, *, max_timeout: int = 60000) -> str:
        raise AssertionError("FlareSolverr must not run when the direct lane succeeds")

    monkeypatch.setattr(ao_module, "fetch_impersonated", fetch)
    monkeypatch.setattr(FlareSolverrClient, "request_html", request_html)
    listings = await AOConnector(flaresolverr_url="http://solverr.test/v1").search("RTX 5070")
    assert len(listings) == 3


@pytest.mark.asyncio
async def test_ao_reports_unsolved_challenge_as_bot_blocked(
    monkeypatch: pytest.MonkeyPatch, challenged_direct_lane: list[str]
) -> None:
    async def request_html(self: Any, url: str, *, max_timeout: int = 60000) -> str:
        return CHALLENGE_FIXTURE.read_text(encoding="utf-8")

    monkeypatch.setattr(FlareSolverrClient, "request_html", request_html)
    with pytest.raises(ConnectorDegradedError) as raised:
        await AOConnector(flaresolverr_url="http://solverr.test/v1").search("RTX 5070")
    assert raised.value.status is ConnectorStatus.bot_blocked
    assert raised.value.connector_id == "ao"


@pytest.mark.asyncio
async def test_ao_without_flaresolverr_reports_bot_blocked(
    monkeypatch: pytest.MonkeyPatch, challenged_direct_lane: list[str]
) -> None:
    monkeypatch.delenv("PRICERECON_FLARESOLVERR_URL", raising=False)
    monkeypatch.setattr(ao_module, "load_config", lambda: {})
    with pytest.raises(ConnectorDegradedError) as raised:
        await AOConnector().search("RTX 5070")
    assert raised.value.status is ConnectorStatus.bot_blocked
    assert raised.value.detail is not None
    assert raised.value.detail["missing"] == ["flaresolverr_url"]


@pytest.mark.parametrize(
    ("html", "status"),
    [
        ("<html><body>No lister here</body></html>", ConnectorStatus.parse_error),
        (
            '<script type="application/json" id="lister-data">{"Products": 5}</script>',
            ConnectorStatus.parse_error,
        ),
        (
            '<script type="application/json" id="lister-data">{not json</script>',
            ConnectorStatus.parse_error,
        ),
    ],
)
def test_ao_parse_failures_are_explicit(html: str, status: ConnectorStatus) -> None:
    connector = AOConnector(flaresolverr_url="http://solverr.test/v1")
    with pytest.raises(ConnectorDegradedError) as raised:
        connector._parse(html, EXPECTED_URL)
    assert raised.value.status is status


def test_ao_skips_malformed_products() -> None:
    html = (
        '<script type="application/json" id="lister-data">'
        '{"Products": [{"Code": "X"}, {"Code": "OK-1", "Title": "Fine", "Price": 10,'
        ' "FullProductUrl": "https://ao.com/product/ok-1", "State": "LiveProduct"}]}'
        "</script>"
    )
    listings = AOConnector(flaresolverr_url="http://solverr.test/v1")._parse(html, EXPECTED_URL)
    assert [listing.source_listing_id for listing in listings] == ["OK-1"]
