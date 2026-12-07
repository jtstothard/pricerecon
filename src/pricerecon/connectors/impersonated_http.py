"""Direct HTTP with a browser TLS fingerprint (curl_cffi impersonation).

Some retailers sit behind Cloudflare or Akamai rules that only check the TLS
and HTTP/2 fingerprint of the client. A plain ``httpx`` request gets a
challenge or Access Denied page, while the same request made with a browser
fingerprint gets the real HTML in about a second. This is far cheaper than a
solver round-trip (Byparr takes two to three minutes per page on these sites)
and needs no browser.

The lane is opt-in per connector. When a source starts challenging
fingerprinted requests too, this module reports ``bot_blocked`` with the
evidence rather than returning a challenge page for the parser to misread.
"""

from __future__ import annotations

from curl_cffi.requests import AsyncSession
from curl_cffi.requests.exceptions import RequestException, Timeout

from pricerecon.connectors.status import ConnectorDegradedError, ConnectorStatus

DEFAULT_IMPERSONATE = "chrome124"

# Markers of the challenge/denial documents these WAFs serve in place of the
# requested page. Checked case-insensitively against the response body.
_CHALLENGE_MARKERS = (
    "<title>just a moment...</title>",  # Cloudflare managed challenge
    "cf-chl-",  # Cloudflare challenge platform scripts
    "errors.edgesuite.net",  # Akamai Access Denied reference
    "<title>access denied</title>",  # Akamai Access Denied document
)


def challenge_marker(status_code: int, headers: dict[str, str], body: str) -> str | None:
    """Return the evidence that a response is a WAF challenge, or None."""
    if headers.get("cf-mitigated", "").lower() == "challenge":
        return "cf-mitigated: challenge"
    if status_code not in (403, 429, 503):
        return None
    lowered = body[:20000].lower()
    for marker in _CHALLENGE_MARKERS:
        if marker in lowered:
            return marker
    return None


async def fetch_impersonated(
    url: str,
    *,
    connector_id: str,
    impersonate: str = DEFAULT_IMPERSONATE,
    timeout: float = 30.0,
) -> str:
    """GET ``url`` with a browser fingerprint and return the HTML body.

    Raises ``ConnectorDegradedError``: ``bot_blocked`` for a WAF challenge,
    ``timeout`` for a timeout, ``unknown_error`` for any other transport
    failure or non-2xx status.
    """
    try:
        async with AsyncSession(impersonate=impersonate) as session:
            response = await session.get(url, timeout=timeout, allow_redirects=True)
    except Timeout as exc:
        raise ConnectorDegradedError(
            status=ConnectorStatus.timeout,
            message=f"{connector_id} request timed out",
            connector_id=connector_id,
            detail={"url": url, "lane": "impersonated_http", "error": str(exc)},
        ) from exc
    except RequestException as exc:
        raise ConnectorDegradedError(
            status=ConnectorStatus.unknown_error,
            message=f"{connector_id} request failed",
            connector_id=connector_id,
            detail={"url": url, "lane": "impersonated_http", "error": str(exc)},
        ) from exc

    body = str(response.text)
    headers = {key.lower(): value for key, value in response.headers.items() if value is not None}
    marker = challenge_marker(response.status_code, headers, body)
    if marker is not None:
        raise ConnectorDegradedError(
            status=ConnectorStatus.bot_blocked,
            message=f"{connector_id} returned a WAF challenge to the impersonated request",
            connector_id=connector_id,
            detail={
                "url": url,
                "lane": "impersonated_http",
                "impersonate": impersonate,
                "status_code": response.status_code,
                "evidence": marker,
            },
        )
    if not 200 <= response.status_code < 300:
        raise ConnectorDegradedError(
            status=ConnectorStatus.unknown_error,
            message=f"{connector_id} returned HTTP {response.status_code}",
            connector_id=connector_id,
            detail={
                "url": url,
                "lane": "impersonated_http",
                "status_code": response.status_code,
                "final_url": str(response.url),
            },
        )
    return body
