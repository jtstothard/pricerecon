# PriceRecon

> Self-hosted price tracking for search queries across multiple sources.

[![Python 3.12+](https://img.shields.io/badge/python-3.12+-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Docker](https://img.shields.io/badge/docker-ready-blue.svg)](https://www.docker.com/)

> "PCPartPicker watches pages. We watch markets."

## What is PriceRecon?

PriceRecon monitors **search queries across multiple heterogeneous sources** — retailers, peer-to-peer marketplaces, and community deal forums — with deterministic normalization, deduplication, and alerting.

Unlike existing tools that watch **product URLs**, PriceRecon watches **markets**. Define a search query (e.g., "RTX 3090, max £700, UK"), and the system searches across eBay, CeX, Amazon, Facebook Marketplace, Reddit, and retailers simultaneously, normalizes and deduplicates the results, and alerts on market movement.

## Key Features

- **Search-query-based monitoring** — Not URL tracking. Define a query, let the system find the listings.
- **18+ built-in connectors** — eBay, CeX, Amazon, Facebook Marketplace, Reddit, HotUKDeals, and more.
- **Deterministic diff engine** — Detects new listings, price drops, price increases, stock changes, and gone listings.
- **Self-hosted with data ownership** — Docker, SQLite, your data on your hardware.
- **Custom notifications** — Telegram, Discord, webhooks, and extensible notification system.
- **Pluggable connector architecture** — Add any source via Python or YAML config.

## Quick Start

### Docker (Recommended)

```bash
# Clone the repository
git clone https://github.com/jtstothard/pricerecon.git
cd pricerecon

# Copy environment template and configure
cp .env.example .env
# Edit .env with your API keys and credentials

# Start with Docker Compose
docker-compose up -d

# The app will be available at http://localhost:8000
```

### Local Development

```bash
# Create a virtual environment
python3 -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate

# Install dependencies
pip install -e ".[dev]"

# Run the server
python -m pricerecon

# Or with uvicorn
uvicorn pricerecon.app:app --reload
```

## Configuration

Copy `.env.example` to `.env` and configure:

```bash
# Core API auth
PRICERECON_API_KEY=your-secret-key

# eBay credentials (for eBay connector)
EBAY_APP_ID=your-ebay-app-id
EBAY_CERT_ID=your-ebay-cert-id

# Facebook Marketplace cookies (HttpOnly session cookies)
# Required for FB Marketplace connector
FB_C_USER=your-c-user-cookie
FB_XS=your-xs-cookie
FB_DATR=your-datr-cookie
FB_FR=your-fr-cookie
FB_SB=your-sb-cookie

# AliExpress DS credentials (optional; enables DS enrichment)
ALIEXPRESS_DS_APP_KEY=your-ds-app-key
ALIEXPRESS_DS_APP_SECRET=your-ds-app-secret
ALIEXPRESS_DS_ACCESS_TOKEN=your-ds-access-token
ALIEXPRESS_DS_REFRESH_TOKEN=your-ds-refresh-token
ALIEXPRESS_DS_EXPIRES_AT=2026-07-12T00:00:00Z

# Messaging integrations
TELEGRAM_BOT_TOKEN=your-telegram-bot-token
DISCORD_WEBHOOK_URL=your-discord-webhook-url

# Optional browser / anti-bot services
# See docs/FLARESOLVERR_DEPLOYMENT.md for deployment instructions
FLARESOLVERR_URL=http://localhost:8191
```

### External browser backends

Browser services can be registered once and selected per connector. Keep
credentials in `config.local.yml` or environment variables; `options` are
never included in the safe registry diagnostics.

```yaml
browser_backends:
  reddit_camofox:
    type: camofox
    endpoint: ${CAMOFOX_URL}
    options:
      user_id: ${PRICERECON_REDDIT_CAMOFOX_USER_ID}
      session_key: ${PRICERECON_REDDIT_CAMOFOX_SESSION_KEY}
  camofox_primary:
    type: camofox
    endpoint: http://camofox-primary:9377
    options: {api_key: ${CAMOFOX_PRIMARY_API_KEY}}
  camofox_backup:
    type: camofox
    endpoint: http://camofox-backup:9377
browser_default: [camofox_primary, camofox_backup]

connectors:
  reddit_hardwareswapuk:
    browser_backend: reddit_camofox
  reddit_buildapcsalesuk:
    browser_backend: reddit_camofox
  google_shopping:
    browser_backend: [camofox_primary, camofox_backup]
```

Selections are deterministic: a retailer's `browser_backend` overrides the
top-level `browser_default`; a list is an ordered fallback list. Unknown names,
missing endpoints, and unsupported backend shapes fail validation rather than
silently launching a local browser. For Reddit, select only one or more Camofox
backends that each provide non-empty `user_id` and `session_key`; anonymous
Camofox and local Playwright are deliberately ineligible.

The external-browser adapter returns a discriminated outcome, so connectors can
consume only evidence a backend actually produced:

```python
from pricerecon.connectors.external_browser_contract import (
    BlockedResponse,
    InterceptedResponse,
    RenderedResponse,
)

outcome = await adapter.navigate(product_url)
match outcome:
    case InterceptedResponse(status_code=200, body=body):
        return parse_api_payload(body)  # headers are redacted; body may be bounded
    case RenderedResponse(content=dom):
        return parse_rendered_listing(dom)  # no synthetic status or headers
    case BlockedResponse(backend_name=name, reason=reason):
        record_block(name, reason)
    case degraded:
        record_degraded(degraded.backend_name, degraded.kind, degraded.reason)
```

`InterceptedResponse` means interception was actually exercised;
`RenderedResponse` means only rendered DOM/snapshot evidence is available.
`EmptyResult`, `BlockedResponse`, `Timeout`, `MalformedResponse`, and
`BackendOutage` are typed degraded outcomes — they remain values at the adapter
boundary so fallback and connector policy can make an explicit decision.

See [`.env.example`](.env.example) for all available options.

## Supported Sources

| Source | Type | Auth | Notes |
|--------|------|------|-------|
| **Google Shopping** | Marketplace | Browser | Browser-based scraping (no official API available) |
| **eBay** | Marketplace | OAuth 2.0 | Browse API, official API |
| **Amazon** | Retailer | curl_cffi | TLS fingerprint impersonation |
| **CeX** | Marketplace | None | Algolia proxy API |
| **Facebook Marketplace** | Marketplace | Session cookies | Playwright + stealth (see caveat below) |
| **AliExpress** | Marketplace | API + optional DS/browser | Affiliate search, DS detail, manual PID/browser fallback. See [docs/ALIEXPRESS_CONTRACT.md](docs/ALIEXPRESS_CONTRACT.md) for supported modes and contract. |
| **Reddit** | Signal | None | RSS feeds |
| **Box** | Retailer | FlareSolverr | Anti-bot bypass |
| **Currys** | Retailer | FlareSolverr | Anti-bot bypass |
| **Ebuyer** | Retailer | FlareSolverr | Anti-bot bypass |
| **CCL** | Retailer | FlareSolverr | Anti-bot bypass |
| **Novatech** | Retailer | FlareSolverr | Anti-bot bypass |
| **Scan** | Retailer | FlareSolverr | Anti-bot bypass |
| **Overclockers** | Retailer | FlareSolverr | Anti-bot bypass |
| **Aria** | Retailer | FlareSolverr | Anti-bot bypass |
| **Shopify** | Retailer | None | Store-specific storefronts; requires `base_url` per watch or an intentional single-store default |
| **HTML Generic** | Retailer | None | CSS selector-based scrapers |

**Note:** See [docs/CONNECTOR_REQUIREMENTS.md](docs/CONNECTOR_REQUIREMENTS.md) for a complete breakdown of connector dependencies (FlareSolverr, auth, browser-assisted) and deployment instructions for FlareSolverr at [docs/FLARESOLVERR_DEPLOYMENT.md](docs/FLARESOLVERR_DEPLOYMENT.md).

### Source Types

- **Retailer** — Official retailer sites, single seller per listing
- **Marketplace** — Multi-seller platforms with user listings
- **Signal** — Community forums, deal aggregators, RSS feeds

### Shopify Contract

The `shopify` connector is a store-specific retailer connector. It does not search Shopify as a platform, and PriceRecon should not ship a shared production default that silently points every Shopify watch at the same merchant.

- Required config for normal use: `sources[].config.base_url` (or `store_url`) on each Shopify watch.
- Optional convenience default: `connectors.shopify.base_url` in `config.yml` / `config.local.yml`, but only for single-store deployments where every Shopify watch should target the same storefront.
- If no store URL is configured, the connector reports a structured degraded state instead of failing as a generic unknown error.

### Facebook Marketplace Caveat

The FB Marketplace connector uses Playwright with browser fingerprinting and requires valid session cookies. Make sure your use complies with Facebook's terms and local policy. The connector is intended for self-hosted, low-rate, manual monitoring only.

#### Searching more than one area

A logged-in Marketplace session searches around the **profile's saved location**. Facebook ignores the search URL's `latitude`, `longitude` and `radius`, and the `/marketplace/<city>/` slug (checked live in #217). To cover a second area, give it its own Camofox profile:

1. Log a new Camofox profile into Facebook, for example user id `fb-marketplace-norfolk` with the same session key as the main profile. In Marketplace, set its location and radius to the area, for example Norwich, 60 km.
2. Point that area's watches at the profile through the source config. The backend stays the same; only the Camofox user changes:

   ```json
   {"connector": "facebook_marketplace",
    "config": {"browser_backend": "facebook_camofox", "camofox_user_id": "fb-marketplace-norfolk"}}
   ```

Watches without `camofox_user_id` keep using the main profile. Per-watch `latitude`/`longitude` with a logged-in profile fail the check with `coordinates_ignored_by_profile`, rather than silently searching the profile's area. Each listing's `location` is the seller's town from the card, so a result from the wrong area is visible.

## How to Add a Connector

PriceRecon supports two types of connectors:

### 1. Python Connectors (Code)

For sources requiring auth flows, multi-step pagination, or complex parsing:

```python
from pricerecon.connectors.base import BaseConnector
from pricerecon.models import NormalizedListing, SourceType

class MyConnector(BaseConnector):
    @property
    def source_role(self) -> SourceType:
        return SourceType.MARKETPLACE

    async def search(self, query: str, filters: dict | None = None) -> list[NormalizedListing]:
        # Implement search logic
        return [NormalizedListing(
            source="my_source",
            source_type=self.source_role,
            source_listing_id="123",
            title_raw="Product Title",
            price=Decimal("99.99"),
            currency="GBP",
            url="https://example.com/item/123",
        )]
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for the full connector development guide.

### 2. YAML Config Connectors

For simple sources without auth, configure via YAML:

```yaml
# connectors/my_retailer.yml
name: my_retailer
base_url: https://example.com
search_endpoint: /search
method: GET
params:
  q: "{{query}}"
listings_selector: .product-card
fields:
  title:
    selector: .title
  price:
    selector: .price
    type: numeric
  url:
    selector: a
    attribute: href
```

## API

### Health Check

```bash
curl http://localhost:8000/api/health
```

Response:
```json
{"status": "ok", "connector_states": {...}}
```

### Create a Watch

```bash
curl -X POST http://localhost:8000/api/watches \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer ***" \
  -d '{
    "name": "RTX 3090 Watch",
    "query": "RTX 3090",
    "category": "gpu",
    "sources": [
      {"connector": "ebay", "enabled": true},
      {"connector": "cex", "enabled": true},
      {"connector": "amazon_uk", "enabled": true}
    ],
    "schedule": {
      "interval": "4h",
      "timezone": "UTC"
    },
    "filters": {
      "price_max": 700,
      "condition_filter": {
        "conditions": ["new", "refurbished"],
        "dedup_enabled": false
      },
      "currency": "GBP",
      "exclude_patterns": [],
      "spec_match": {}
    },
    "grouping": {"enabled": false},
    "notifications": {
      "events": ["new_listing", "price_drop", "stock_change"],
      "channels": ["webhook"]
    }
  }'
```

### List Events

```bash
curl http://localhost:8000/api/events?watch_id=1 \
  -H "Authorization: Bearer ***"
```

## Database Schema

PriceRecon uses SQLite by default. All data is stored in `pricerecon.db`:

| Table | Purpose |
|-------|---------|
| `watches` | Watch configurations |
| `sources` | Connector configurations |
| `listings` | Current listing snapshots |
| `price_history` | Price time series |
| `events` | Diff engine events |
| `notifications` | Sent notification log |
| `connector_configs` | Per-connector settings |
| `deal_signals` | Signal source posts |
| `schema_migrations` | Schema version tracking |

## Documentation

- **[Category deal discovery product map](docs/product/category-discovery/README.md)** — Planning-only brief, source audit, domain proposals and linked investigation tickets

- **[FlareSolverr Deployment Guide](docs/FLARESOLVERR_DEPLOYMENT.md)** — Deploy FlareSolverr for anti-bot protected connectors
- **[Connector Requirements](docs/CONNECTOR_REQUIREMENTS.md)** — Which connectors need FlareSolverr, auth, or browser access
- **[Connector Development Guide](docs/connector-development.md)** — Build connectors, understand the diff engine
- **[CONTRIBUTING.md](CONTRIBUTING.md)** — Contribution guidelines and PR checklist
- **[CHANGELOG](CHANGELOG.md)** — Version history and notable changes

## License

MIT License — see [LICENSE](LICENSE) file.

## Contributing

Contributions welcome! See [CONTRIBUTING.md](CONTRIBUTING.md) for guidelines.

---

Built by Jay Stothard · [GitHub](https://github.com/jtstothard/pricerecon)