"""Fingerprinted direct-HTTP lane: challenge classification and error mapping."""

from typing import Any

import pytest
from curl_cffi.requests.exceptions import RequestException, Timeout

import pricerecon.connectors.impersonated_http as impersonated_http
from pricerecon.connectors.impersonated_http import challenge_marker, fetch_impersonated
from pricerecon.connectors.status import ConnectorDegradedError, ConnectorStatus

CLOUDFLARE_CHALLENGE = "<html><head><title>Just a moment...</title></head><body></body></html>"
AKAMAI_DENIED = (
    "<HTML><HEAD><TITLE>Access Denied</TITLE></HEAD><BODY>"
    "Reference https://errors.edgesuite.net/18.1</BODY></HTML>"
)


def test_challenge_marker_recognises_waf_documents() -> None:
    assert challenge_marker(403, {}, CLOUDFLARE_CHALLENGE) == "<title>just a moment...</title>"
    assert challenge_marker(403, {}, AKAMAI_DENIED) == "errors.edgesuite.net"
    assert challenge_marker(200, {"cf-mitigated": "challenge"}, "") == "cf-mitigated: challenge"


def test_challenge_marker_ignores_ordinary_pages() -> None:
    # A 200 page that merely mentions the words is not a challenge.
    assert challenge_marker(200, {}, "<p>Access Denied is a film</p>") is None
    # A plain 404 is a missing page, not a WAF block.
    assert challenge_marker(404, {}, "<title>Not Found</title>") is None


class _Response:
    def __init__(self, status_code: int, text: str, headers: dict[str, str] | None = None) -> None:
        self.status_code = status_code
        self.text = text
        self.headers = headers or {}
        self.url = "https://shop.test/final"


class _Session:
    def __init__(self, outcome: "_Response | Exception") -> None:
        self._outcome = outcome
        self.impersonate: str | None = None

    async def __aenter__(self) -> "_Session":
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def get(self, url: str, **kwargs: Any) -> _Response:
        if isinstance(self._outcome, Exception):
            raise self._outcome
        return self._outcome


def _patch_session(monkeypatch: pytest.MonkeyPatch, outcome: _Response | Exception) -> list[str]:
    seen: list[str] = []

    def factory(*, impersonate: str) -> _Session:
        seen.append(impersonate)
        return _Session(outcome)

    monkeypatch.setattr(impersonated_http, "AsyncSession", factory)
    return seen


@pytest.mark.asyncio
async def test_fetch_returns_body_with_requested_fingerprint(monkeypatch) -> None:
    seen = _patch_session(monkeypatch, _Response(200, "<html>ok</html>"))
    body = await fetch_impersonated(
        "https://shop.test/s", connector_id="shop", impersonate="chrome131"
    )
    assert body == "<html>ok</html>"
    assert seen == ["chrome131"]


@pytest.mark.parametrize(
    ("outcome", "status"),
    [
        (_Response(403, CLOUDFLARE_CHALLENGE), ConnectorStatus.bot_blocked),
        (_Response(403, AKAMAI_DENIED), ConnectorStatus.bot_blocked),
        (_Response(404, "<title>Not Found</title>"), ConnectorStatus.unknown_error),
        (Timeout("slow"), ConnectorStatus.timeout),
        (RequestException("reset"), ConnectorStatus.unknown_error),
    ],
)
@pytest.mark.asyncio
async def test_fetch_maps_failures_to_degraded_states(
    monkeypatch, outcome: _Response | Exception, status: ConnectorStatus
) -> None:
    _patch_session(monkeypatch, outcome)
    with pytest.raises(ConnectorDegradedError) as raised:
        await fetch_impersonated("https://shop.test/s", connector_id="shop")
    assert raised.value.status is status
    assert raised.value.connector_id == "shop"
    assert raised.value.detail is not None
    assert raised.value.detail["url"] == "https://shop.test/s"
    assert raised.value.detail["lane"] == "impersonated_http"
