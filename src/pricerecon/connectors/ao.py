"""AO.com connector: keyword search via the results page's embedded JSON.

AO's search box submits to ``/l/search/101/99/?search=<text>``; the older
``/uk/search?search=`` and ``/search?search=`` paths land on AO's 404 page.
The results page is server-rendered with every product in one
``<script type="application/json" id="lister-data">`` block (the same block
AO's category pages use), so no HTML card selectors are needed.

Cloudflare challenges this path even for a browser TLS fingerprint, so the
connector tries the cheap fingerprinted request first and falls back to
FlareSolverr/Byparr, which solves it in about two minutes (124 s from the
production container, 2026-11-27).

``Price`` is the current price in GBP including VAT; ``PricePodViewModel``
also carries the RRP (``RetailPriceIncVat``) and was-price.
"""

from __future__ import annotations

import json
import logging
import os
import re
from decimal import Decimal
from typing import Any
from urllib.parse import quote_plus

import httpx
from pydantic import BaseModel, ValidationError

from pricerecon.config import load_config
from pricerecon.connectors.base import BaseConnector
from pricerecon.connectors.flaresolverr import FlareSolverrClient
from pricerecon.connectors.impersonated_http import (
    DEFAULT_IMPERSONATE,
    challenge_marker,
    fetch_impersonated,
)
from pricerecon.connectors.specs import extract_specs
from pricerecon.connectors.status import ConnectorDegradedError, ConnectorStatus
from pricerecon.models import NormalizedListing, SourceType, StockState

logger = logging.getLogger(__name__)

AO_SEARCH_URL = "https://ao.com/l/search/101/99/?search={query}&pagesize=60"
# Byparr took 124 s and 172 s on AO in two live runs; leave headroom inside the
# 600 s run budget.
SOLVER_MAX_TIMEOUT_MS = 240_000
SOLVER_HTTP_TIMEOUT_S = 260.0

_LISTER_DATA_RE = re.compile(
    r'<script[^>]*\bid="lister-data"[^>]*>(?P<json>.*?)</script>', re.DOTALL | re.IGNORECASE
)
_STATE_TO_STOCK = {
    "LiveProduct": StockState.IN_STOCK,
    "OutOfStock": StockState.OUT_OF_STOCK,
}


class _AoProduct(BaseModel):
    Code: str
    Title: str
    Price: Decimal
    FullProductUrl: str
    State: str | None = None
    Image: str | None = None


class _AoListerData(BaseModel):
    Products: list[dict[str, Any]]


class AOConnector(BaseConnector):
    """AO.com keyword search connector."""

    CONNECTOR_ID = "ao"

    def __init__(
        self,
        *,
        flaresolverr_url: str | None = None,
        impersonate: str | None = DEFAULT_IMPERSONATE,
        category: str | None = None,
    ) -> None:
        self._flaresolverr_url = (
            flaresolverr_url
            or os.getenv("PRICERECON_FLARESOLVERR_URL")
            or load_config().get("flaresolverr_url")
        )
        self._impersonate = impersonate
        self._category = category

    @property
    def source_role(self) -> SourceType:
        return SourceType.RETAILER

    @property
    def connector_id(self) -> str:
        return self.CONNECTOR_ID

    async def initialize(self) -> None:
        return None

    async def cleanup(self) -> None:
        return None

    async def search(
        self, query: str, filters: dict[str, Any] | None = None
    ) -> list[NormalizedListing]:
        url = AO_SEARCH_URL.format(query=quote_plus(query))
        html = await self._fetch(url)
        return self._parse(html, url)

    async def _fetch(self, url: str) -> str:
        if self._impersonate:
            try:
                return await fetch_impersonated(
                    url, connector_id=self.connector_id, impersonate=self._impersonate
                )
            except ConnectorDegradedError as exc:
                if exc.status is not ConnectorStatus.bot_blocked:
                    raise
                logger.info("AO challenged the direct request; using FlareSolverr")

        if not self._flaresolverr_url:
            raise ConnectorDegradedError(
                status=ConnectorStatus.bot_blocked,
                message="AO search needs FlareSolverr to pass Cloudflare, and none is configured",
                connector_id=self.connector_id,
                detail={"url": url, "missing": ["flaresolverr_url"]},
            )
        client = FlareSolverrClient(self._flaresolverr_url, timeout=SOLVER_HTTP_TIMEOUT_S)
        try:
            return await client.request_html(url, max_timeout=SOLVER_MAX_TIMEOUT_MS)
        except httpx.TimeoutException as exc:
            raise ConnectorDegradedError(
                status=ConnectorStatus.timeout,
                message="AO FlareSolverr request timed out",
                connector_id=self.connector_id,
                detail={"endpoint": self._flaresolverr_url, "url": url, "error": str(exc)},
            ) from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise ConnectorDegradedError(
                status=ConnectorStatus.unknown_error,
                message="AO FlareSolverr request failed",
                connector_id=self.connector_id,
                detail={"endpoint": self._flaresolverr_url, "url": url, "error": str(exc)},
            ) from exc

    def _parse(self, html: str, url: str) -> list[NormalizedListing]:
        match = _LISTER_DATA_RE.search(html)
        if match is None:
            marker = challenge_marker(403, {}, html)
            if marker is not None:
                raise ConnectorDegradedError(
                    status=ConnectorStatus.bot_blocked,
                    message="AO returned a Cloudflare challenge instead of search results",
                    connector_id=self.connector_id,
                    detail={"url": url, "evidence": marker},
                )
            raise ConnectorDegradedError(
                status=ConnectorStatus.parse_error,
                message="AO search page had no lister-data block",
                connector_id=self.connector_id,
                detail={"url": url},
            )
        try:
            lister = _AoListerData.model_validate(json.loads(match.group("json")))
        except (ValueError, ValidationError) as exc:
            raise ConnectorDegradedError(
                status=ConnectorStatus.parse_error,
                message="AO lister-data block had an unexpected shape",
                connector_id=self.connector_id,
                detail={"url": url, "error": str(exc)[:500]},
            ) from exc

        listings: list[NormalizedListing] = []
        skipped = 0
        for raw in lister.Products:
            try:
                product = _AoProduct.model_validate(raw)
            except ValidationError:
                skipped += 1
                continue
            if product.Price <= 0:
                skipped += 1
                continue
            listings.append(self._to_listing(product))
        if skipped:
            logger.warning("AO search skipped %d malformed products", skipped)
        return listings

    def _to_listing(self, product: _AoProduct) -> NormalizedListing:
        stock_state = _STATE_TO_STOCK.get(product.State or "")
        in_stock = None if stock_state is None else stock_state is StockState.IN_STOCK
        image_url = product.Image
        if image_url and image_url.startswith("//"):
            image_url = f"https:{image_url}"
        return NormalizedListing(
            source=self.connector_id,
            source_type=self.source_role,
            source_listing_id=product.Code,
            title_raw=product.Title,
            price=product.Price,
            currency="GBP",
            url=product.FullProductUrl,
            product_normalized=None,
            variant_normalized=extract_specs(product.Title, self._category),
            condition=None,
            condition_raw=None,
            shipping_cost=None,
            total_landed_cost=None,
            seller_or_store=None,
            seller_feedback_score=None,
            seller_feedback_pct=None,
            location=None,
            in_stock=in_stock,
            stock_state=stock_state,
            image_url=image_url,
            exact_variant_confirmed=None,
            variant_match_confidence=None,
            mismatch_flags=None,
            risk_flags=None,
            category=self._category,
        )


__all__ = ["AOConnector"]
