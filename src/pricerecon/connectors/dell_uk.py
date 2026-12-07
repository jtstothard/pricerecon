"""Dell UK connector for search and product listing pages.

Dell's Akamai rules deny plain HTTP clients by TLS fingerprint but serve the
full server-rendered listing HTML to a request with a browser fingerprint
(verified from the production container, 2026-11-27). That direct lane runs
first; FlareSolverr or the shared Playwright browser client are the fallback
when Dell challenges the fingerprinted request too.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import quote, urljoin, urlparse

from selectolax.parser import HTMLParser, Node

from pricerecon.connectors.base import BaseConnector
from pricerecon.connectors.browser_client import BrowserClient
from pricerecon.connectors.flaresolverr import FlareSolverrClient
from pricerecon.connectors.impersonated_http import DEFAULT_IMPERSONATE, fetch_impersonated
from pricerecon.connectors.status import ConnectorDegradedError, ConnectorStatus
from pricerecon.connectors.specs import extract_specs
from pricerecon.models import NormalizedListing, SourceType, StockState

logger = logging.getLogger(__name__)

_PRICE_PATTERNS = (
    re.compile(r"Dell Price\s*£(?P<amount>\d[\d,]*(?:\.\d{1,2})?)", re.IGNORECASE),
    re.compile(r"Base model from\s*£(?P<amount>\d[\d,]*(?:\.\d{1,2})?)", re.IGNORECASE),
    re.compile(r"Starting at\s*£(?P<amount>\d[\d,]*(?:\.\d{1,2})?)", re.IGNORECASE),
    re.compile(r"Price\s*£(?P<amount>\d[\d,]*(?:\.\d{1,2})?)", re.IGNORECASE),
    re.compile(r"£(?P<amount>\d[\d,]*(?:\.\d{1,2})?)", re.IGNORECASE),
)

_ORDER_CODE_RE = re.compile(r"Order Code\s+([A-Za-z0-9_-]+)", re.IGNORECASE)


class DellUKConnector(BaseConnector):
    """Dell UK connector: fingerprinted HTTP first, browser lanes as fallback."""

    CONNECTOR_ID = "dell_uk"
    BASE_URL = "https://www.dell.com/en-uk"
    DEFAULT_LISTING_URL = "https://www.dell.com/en-uk/search/laptops"

    def __init__(
        self,
        *,
        browser_client: BrowserClient | None = None,
        flaresolverr_url: str | None = None,
        config: dict[str, Any] | None = None,
        impersonate: str | None = DEFAULT_IMPERSONATE,
    ) -> None:
        self._browser_client = browser_client or BrowserClient()
        self._owns_browser_client = browser_client is None
        settings = config or {}
        # None disables the direct lane and goes straight to the browser lanes.
        self._impersonate = settings.get("impersonate", impersonate)
        self._flaresolverr_url = (
            flaresolverr_url
            or settings.get("flaresolverr_url")
            or os.environ.get("PRICERECON_FLARESOLVERR_URL")
        )

    @property
    def source_role(self) -> SourceType:
        return SourceType.RETAILER

    async def initialize(self) -> None:
        return None

    async def cleanup(self) -> None:
        if self._owns_browser_client:
            await self._browser_client.close()

    def _listing_url(self, query: str, filters: dict[str, Any] | None = None) -> str:
        filters = filters or {}
        for key in ("listing_url", "category_url", "url"):
            value = filters.get(key)
            if value:
                return str(value)

        path = filters.get("path") or filters.get("category_path")
        if path:
            path = str(path).lstrip("/")
            base = self.BASE_URL.rstrip("/")
            if path.startswith("http://") or path.startswith("https://"):
                return path
            return f"{base}/{path}"

        # Dell's keyword search is path-based; "?text=" on the laptops listing
        # is ignored and returns the same default products for every query.
        if query.strip():
            return f"{self.BASE_URL}/search/{quote(query.strip(), safe='')}"
        return self.DEFAULT_LISTING_URL

    async def search(
        self, query: str, filters: dict[str, Any] | None = None
    ) -> list[NormalizedListing]:
        filters = filters or {}
        url = self._listing_url(query, filters)

        html: str | None = None
        if self._impersonate:
            try:
                html = await fetch_impersonated(
                    url, connector_id=self.connector_id, impersonate=self._impersonate
                )
            except ConnectorDegradedError as exc:
                if exc.status is not ConnectorStatus.bot_blocked:
                    raise
                logger.info("Dell UK challenged the direct request; trying browser lane")
            if html is not None:
                return self._listings_or_degraded(html, query, url)

        try:
            if self._flaresolverr_url:
                html = await FlareSolverrClient(self._flaresolverr_url).request_html(url)
            else:
                context = await self._browser_client.new_context()
                page = await context.new_page()
                try:
                    await page.goto(url, wait_until="domcontentloaded", timeout=45000)
                    await page.wait_for_timeout(1500)
                    html = await page.content()
                finally:
                    await context.close()
        except ConnectorDegradedError:
            raise
        except Exception as exc:
            logger.error("Dell UK search failed: %s", exc)
            raise ConnectorDegradedError(
                status=ConnectorStatus.unknown_error,
                message="Dell UK search failed",
                connector_id=self.connector_id,
                detail={"error": str(exc), "url": url},
            ) from exc

        return self._listings_or_degraded(html, query, url)

    def _listings_or_degraded(self, html: str, query: str, url: str) -> list[NormalizedListing]:
        if self._is_access_denied_page(html):
            raise ConnectorDegradedError(
                status=ConnectorStatus.bot_blocked,
                message="Dell UK returned an Access Denied page",
                connector_id=self.connector_id,
                detail={"url": url},
            )

        listings = self._parse_listings(html, query, url)
        if not listings:
            raise ConnectorDegradedError(
                status=ConnectorStatus.parse_error,
                message="Dell UK listing parse returned no products",
                connector_id=self.connector_id,
                detail={"url": url},
            )
        return listings

    @staticmethod
    def _is_access_denied_page(html: str) -> bool:
        """Recognize Akamai's denial document before reporting a parser failure."""
        normalized = re.sub(r"\s+", " ", html).lower()
        return "<title>access denied</title>" in normalized or (
            "access denied" in normalized and "errors.edgesuite.net" in normalized
        )

    def _parse_listings(self, html: str, query: str, url: str) -> list[NormalizedListing]:
        parser = HTMLParser(html)
        listings: list[NormalizedListing] = []
        seen_ids: set[str] = set()

        # Dell has used both semantic articles and product-tile divs.  Keep the
        # fallback selectors narrow enough to avoid treating navigation cards as
        # products; the title and price checks below remain authoritative.
        for card in parser.css(
            "article, [data-testid*='product-tile'], [data-testid*='product-card'], "
            ".ps-product-tile, .product-tile"
        ):
            card_text = re.sub(r"\s+", " ", card.text(separator=" ", strip=True)).strip()
            if not card_text:
                continue

            title_node = self._find_title_node(card)
            if title_node is None:
                continue

            title = re.sub(r"\s+", " ", title_node.text(separator=" ", strip=True)).strip()
            href = title_node.attributes.get("href") if title_node.attributes else None
            if not title or not href:
                continue

            listing_url = self._absolute_url(href)
            source_listing_id = self._source_listing_id(listing_url, card_text)
            if source_listing_id in seen_ids:
                continue

            price = self._extract_price(card_text)
            if price is None:
                continue

            seen_ids.add(source_listing_id)
            variant = extract_specs(f"{title} {card_text}", "laptop")
            in_stock = (
                None if re.search(r"out of stock|sold out|unavailable", card_text, re.I) else True
            )

            listings.append(
                NormalizedListing(
                    source=self.connector_id,
                    source_type=self.source_role,
                    source_listing_id=source_listing_id,
                    title_raw=title,
                    price=price,
                    currency="GBP",
                    url=listing_url,
                    product_normalized=title,
                    variant_normalized=variant,
                    condition=None,
                    condition_raw=None,
                    shipping_cost=None,
                    total_landed_cost=None,
                    seller_or_store="Dell UK",
                    seller_feedback_score=None,
                    seller_feedback_pct=None,
                    location=None,
                    in_stock=in_stock,
                    stock_state=StockState.IN_STOCK if in_stock else StockState.OUT_OF_STOCK,
                    image_url=self._image_url(card),
                    exact_variant_confirmed=None,
                    variant_match_confidence=None,
                    mismatch_flags=None,
                    risk_flags=None,
                    category=variant.get("category") or "laptop",
                )
            )

        return listings

    def _find_title_node(self, card: Node) -> Node | None:
        for selector in (
            "h1 a[href]",
            "h2 a[href]",
            "h3 a[href]",
            "a[href*='/spd/']",
            "a[href*='/shop/laptops-2-in-1-pcs/']",
            "[data-testid='product-title'] a[href]",
            "[data-testid='product-title'][href]",
            ".ps-product-tile__title a[href]",
            ".ps-product-tile__title[href]",
        ):
            node = card.css_first(selector)
            if node is not None:
                return node
        return None

    def _extract_price(self, card_text: str) -> Decimal | None:
        normalized = card_text.replace("\xa0", " ")
        for pattern in _PRICE_PATTERNS:
            match = pattern.search(normalized)
            if not match:
                continue
            try:
                return Decimal(match.group("amount").replace(",", ""))
            except (InvalidOperation, ValueError):
                continue
        return None

    def _source_listing_id(self, listing_url: str, card_text: str) -> str:
        order_code = _ORDER_CODE_RE.search(card_text)
        if order_code:
            return order_code.group(1)
        parsed = urlparse(listing_url)
        slug = parsed.path.rstrip("/").split("/")[-1]
        if slug:
            return slug
        return hashlib.sha1(listing_url.encode()).hexdigest()

    def _absolute_url(self, href: str) -> str:
        if href.startswith("//"):
            return f"https:{href}"
        return urljoin(self.BASE_URL, href)

    def _image_url(self, card: Node) -> str | None:
        image = card.css_first("img")
        if image is None:
            return None
        src = image.attributes.get("src") or image.attributes.get("data-src")
        if not src:
            return None
        return self._absolute_url(src)
