"""Ebuyer connector: keyword search via the results page's Next.js payload.

Ebuyer moved onto the Frasers Group storefront in late 2026. The old
``/searchresults?descriptionfilter=`` path now answers HTTP 308 to
``/search?q=<text>``, and the product cards in that page's HTML are client-side
skeletons. The server does send every first-page result, though: the React
Server Components payload (``self.__next_f.push([1, "..."])`` scripts) holds a
``{"query": ..., "products": [...]}`` block. A search with no matches sends the
same block with an empty list, so a missing block means the page changed, not
that nothing matched.

``discountedPrice`` is the price the card shows as current (VAT included);
``price`` is the struck-through was-price when they differ. Ebuyer's search only
lists products with inventory (its filter is ``hasInventory:true``).

A request with a Chrome TLS fingerprint gets the page; a plain client with a
browser User-Agent was held until it timed out (2026-12-18).
"""

from __future__ import annotations

import json
import logging
import re
from decimal import Decimal
from typing import Any
from urllib.parse import quote

from pydantic import BaseModel, ValidationError

from pricerecon.connectors.base import BaseConnector
from pricerecon.connectors.impersonated_http import DEFAULT_IMPERSONATE, fetch_impersonated
from pricerecon.connectors.specs import extract_specs
from pricerecon.connectors.status import ConnectorDegradedError, ConnectorStatus
from pricerecon.models import NormalizedListing, SourceType, StockState

logger = logging.getLogger(__name__)

EBUYER_BASE_URL = "https://www.ebuyer.com"
EBUYER_SEARCH_URL = EBUYER_BASE_URL + "/search?q={query}"

_PUSH_RE = re.compile(r'self\.__next_f\.push\(\[1,"((?:[^"\\]|\\.)*)"\]\)')
_RESULTS_RE = re.compile(r'\{"query":"(?:[^"\\]|\\.)*","products":(?=\[)')


class _EbuyerProduct(BaseModel):
    key: str
    name: str
    price: Decimal
    discountedPrice: Decimal | None = None
    productUrl: str
    image: str | None = None
    brand: str | None = None


def _rsc_payload(html: str) -> str:
    """Join the page's RSC chunks into one decoded string."""
    parts: list[str] = []
    for chunk in _PUSH_RE.findall(html):
        try:
            parts.append(json.loads(f'"{chunk}"'))
        except ValueError:
            continue
    return "".join(parts)


def extract_products(html: str) -> list[dict[str, Any]] | None:
    """Return the search results block's products, or None if it is missing."""
    payload = _rsc_payload(html)
    match = _RESULTS_RE.search(payload)
    if match is None:
        return None
    try:
        products, _ = json.JSONDecoder().raw_decode(payload, match.end())
    except ValueError:
        return None
    return products if isinstance(products, list) else None


class EbuyerConnector(BaseConnector):
    """Ebuyer keyword search connector."""

    CONNECTOR_ID = "ebuyer"

    def __init__(
        self,
        *,
        impersonate: str = DEFAULT_IMPERSONATE,
        category: str | None = None,
    ) -> None:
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
        url = EBUYER_SEARCH_URL.format(query=quote(query))
        html = await fetch_impersonated(
            url, connector_id=self.connector_id, impersonate=self._impersonate
        )
        return self.parse(html, url)

    def parse(self, html: str, url: str) -> list[NormalizedListing]:
        raw_products = extract_products(html)
        if raw_products is None:
            raise ConnectorDegradedError(
                status=ConnectorStatus.parse_error,
                message="Ebuyer search page had no search results block",
                connector_id=self.connector_id,
                detail={"url": url},
            )

        listings: list[NormalizedListing] = []
        skipped = 0
        for raw in raw_products:
            try:
                product = _EbuyerProduct.model_validate(raw)
            except ValidationError:
                skipped += 1
                continue
            listing = self._to_listing(product)
            if listing is None:
                skipped += 1
                continue
            listings.append(listing)
        if skipped:
            logger.warning("Ebuyer search skipped %d malformed products", skipped)
        return listings

    def _to_listing(self, product: _EbuyerProduct) -> NormalizedListing | None:
        price = product.discountedPrice or product.price
        if price <= 0 or not product.name.strip():
            return None
        path = product.productUrl.lstrip("/")
        if not path or path.startswith("#"):
            return None
        return NormalizedListing(
            source=self.connector_id,
            source_type=self.source_role,
            source_listing_id=product.key,
            title_raw=product.name.strip(),
            price=price,
            currency="GBP",
            url=f"{EBUYER_BASE_URL}/{path}",
            product_normalized=None,
            variant_normalized=extract_specs(product.name, self._category),
            condition=None,
            condition_raw=None,
            shipping_cost=None,
            total_landed_cost=None,
            seller_or_store=None,
            seller_feedback_score=None,
            seller_feedback_pct=None,
            location=None,
            in_stock=True,
            stock_state=StockState.IN_STOCK,
            image_url=product.image,
            exact_variant_confirmed=None,
            variant_match_confidence=None,
            mismatch_flags=None,
            risk_flags=None,
            category=self._category,
        )


__all__ = ["EbuyerConnector", "extract_products"]
