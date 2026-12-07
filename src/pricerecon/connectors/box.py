"""Box.co.uk connector backed by the site's Salesfire search API.

Box's search box has no results-page URL: it opens an overlay filled from
Salesfire, a third-party search provider. The API is on Salesfire's own
domain, needs no headers or cookies, and allows any origin, so a plain HTTP
client gets JSON from the production container. Box's own pages put a
Cloudflare challenge in front of headless browsers, which is why the earlier
HTML route was closed as unrecoverable.

Prices are GBP including VAT (``price.min`` matched the JSON-LD price on Box's
product pages, 2026-11-27); ``price.original_min`` is the was-price.
"""

from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any

import httpx
from pydantic import BaseModel, ValidationError

from pricerecon.connectors.base import BaseConnector
from pricerecon.connectors.specs import extract_specs
from pricerecon.connectors.status import ConnectorDegradedError, ConnectorStatus
from pricerecon.models import NormalizedListing, SourceType, StockState

logger = logging.getLogger(__name__)

SALESFIRE_SEARCH_URL = "https://aix.salesfire.co.uk/api/searcha"
# Public: Box's pages load it as cdn.salesfire.co.uk/code/<client_id>.js.
BOX_SALESFIRE_CLIENT_ID = "dc05fe9d-0efc-498e-ba69-80a155aacbe0"


class _SalesfirePrice(BaseModel):
    min: Decimal
    original_min: Decimal | None = None
    currency: str


class _SalesfireProduct(BaseModel):
    id: str
    title: str
    price: _SalesfirePrice
    link: str
    in_stock: bool | None = None
    image_url: str | None = None


class _SalesfireResponse(BaseModel):
    products: list[dict[str, Any]]
    total_results: int | None = None


class BoxConnector(BaseConnector):
    """Box.co.uk keyword search through Salesfire."""

    CONNECTOR_ID = "box"
    BASE_URL = "https://www.box.co.uk"

    def __init__(
        self,
        *,
        client_id: str = BOX_SALESFIRE_CLIENT_ID,
        limit: int = 100,
        category: str | None = None,
    ) -> None:
        self._client_id = client_id
        self._limit = limit
        self._category = category
        self._client = httpx.AsyncClient(timeout=30.0)

    @property
    def source_role(self) -> SourceType:
        return SourceType.RETAILER

    @property
    def connector_id(self) -> str:
        return self.CONNECTOR_ID

    async def initialize(self) -> None:
        return None

    async def cleanup(self) -> None:
        await self._client.aclose()

    async def search(
        self, query: str, filters: dict[str, Any] | None = None
    ) -> list[NormalizedListing]:
        params: dict[str, str | int] = {
            "client_id": self._client_id,
            "query": query,
            "page": 1,
            "limit": self._limit,
        }
        try:
            response = await self._client.get(SALESFIRE_SEARCH_URL, params=params)
            response.raise_for_status()
            payload = _SalesfireResponse.model_validate(response.json())
        except httpx.TimeoutException as exc:
            raise ConnectorDegradedError(
                status=ConnectorStatus.timeout,
                message="Box search (Salesfire) timed out",
                connector_id=self.connector_id,
                detail={"url": SALESFIRE_SEARCH_URL, "error": str(exc)},
            ) from exc
        except httpx.HTTPStatusError as exc:
            raise ConnectorDegradedError(
                status=ConnectorStatus.unknown_error,
                message=f"Box search (Salesfire) returned HTTP {exc.response.status_code}",
                connector_id=self.connector_id,
                detail={"url": SALESFIRE_SEARCH_URL, "status_code": exc.response.status_code},
            ) from exc
        except httpx.HTTPError as exc:
            raise ConnectorDegradedError(
                status=ConnectorStatus.unknown_error,
                message="Box search (Salesfire) request failed",
                connector_id=self.connector_id,
                detail={"url": SALESFIRE_SEARCH_URL, "error": str(exc)},
            ) from exc
        except (ValueError, ValidationError) as exc:
            raise ConnectorDegradedError(
                status=ConnectorStatus.parse_error,
                message="Box search (Salesfire) returned an unexpected payload",
                connector_id=self.connector_id,
                detail={"url": SALESFIRE_SEARCH_URL, "error": str(exc)[:500]},
            ) from exc

        listings: list[NormalizedListing] = []
        skipped = 0
        for raw in payload.products:
            try:
                product = _SalesfireProduct.model_validate(raw)
            except ValidationError:
                skipped += 1
                continue
            if product.price.currency != "GBP" or product.price.min <= 0:
                skipped += 1
                continue
            listings.append(self._to_listing(product))
        if skipped:
            logger.warning("Box search skipped %d malformed Salesfire products", skipped)
        return listings

    def _to_listing(self, product: _SalesfireProduct) -> NormalizedListing:
        in_stock = product.in_stock
        stock_state = (
            None
            if in_stock is None
            else (StockState.IN_STOCK if in_stock else StockState.OUT_OF_STOCK)
        )
        return NormalizedListing(
            source=self.connector_id,
            source_type=self.source_role,
            source_listing_id=product.id,
            title_raw=product.title,
            price=product.price.min,
            currency="GBP",
            url=product.link,
            product_normalized=None,
            variant_normalized=extract_specs(product.title, self._category),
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
            image_url=product.image_url,
            exact_variant_confirmed=None,
            variant_match_confidence=None,
            mismatch_flags=None,
            risk_flags=None,
            category=self._category,
        )


__all__ = ["BoxConnector"]
