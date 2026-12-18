# Connector status notes

Connectors that were disabled or degraded, and how each was resolved. Connectors that stay disabled raise
`ConnectorDegradedError(status=disabled)` before making a request, so watches
record an explicit unavailable state instead of a misleading empty result or a
generic transport error. Re-enable a connector only after its endpoint and
access lane have been revalidated and its fixture is updated.

| Connector | Evidence | Current state |
| --- | --- | --- |
| `ao` | The old `/uk/search?search=` and `/search?search=` paths land on AO's 404 page; the search box submits to `/l/search/101/99/?search={query}`, whose server-rendered `lister-data` JSON block holds every result. Cloudflare challenges that path even for a browser TLS fingerprint (category pages pass), so the connector tries the fingerprinted request first and falls back to FlareSolverr/Byparr, which solved it in 124 s and 172 s in two runs from the production container on 2026-11-27 (solver cap raised to 240 s, inside the 600 s run budget). The connector's live run returned 22 listings for `RTX 5070`, all relevant; `tests/fixtures/ao/search_rtx_5070.html` is trimmed from the capture. Each AO search holds the shared Byparr for about two minutes, so caching Byparr's `cf_clearance` cookie (bound to its User-Agent) is the obvious follow-up if AO gets regular watches. On 2026-12-18 the fingerprinted request passed without Byparr: 18 relevant, priced listings for `RTX 5070` in 9.7 s. Cloudflare may challenge it again, so keep the fallback. | `enabled` (verified working 2026-12-18) |
| `box` | Box's site search has no results-page URL: it opens an overlay filled by Salesfire, and Box's own pages Cloudflare-challenge headless browsers. The Salesfire API (`aix.salesfire.co.uk/api/searcha` with Box's public client id) needs no headers or cookies and answered plain HTTP from the production container on 2026-11-27. `price.min` matched the JSON-LD price on Box's product pages (VAT included). The connector replaces the fail-fast `bot_blocked` stub; `tests/fixtures/box/salesfire_search_rtx_5070.json` is trimmed from a live response. Salesfire matches any query word and caps a page at 100 products, so a multi-word query with a short word drowns: `Ryzen 7 9800X3D` returns no 9800X3D in the first 100, while `9800X3D` alone returns the 5 exact products. Give Box watches a distinctive term through `source_queries` (for example `{"box": "9800X3D"}`); the safety-net title filter drops the rest. Live runs from the container returned 40–100 products in about 0.1 s. | `enabled` (verified working) |
| `ccl` | Direct HTTP gets a Cloudflare challenge; the FlareSolverr/Byparr lane passes it in about 15 s. On 2026-11-24 the old `/search/{query}` path returned CCL's "Not Found" page, so the template now uses the site form's `/search?query={query}` and the current `div.product-preview-card` markup. A live connector run through Byparr parsed 15 priced listings for `RTX 5070` and 13 for `RTX 5090`; `tests/fixtures/ccl/search_rtx_5070.html` is trimmed from that capture. | `enabled` (verified working) |
| `ebuyer` | The endpoint `/searchresults?descriptionfilter=RTX 5070` returns HTTP 200 via `httpx` but timed out under the baseline's `urllib` probe. The HTML selectors target empty placeholder elements; product data is in client-side JSON and card attributes. Fixed in commit on `wt/t_4ee91da0`: JSON parser now joins `ecommerceData.impressions` to card `li-url` and `li-imageurl` attributes for real product URLs and images; `use_flare_solverr` disabled (direct HTTP works). On 2026-12-18 the search URL answered HTTP 308: Ebuyer moved onto the Frasers Group storefront, whose `/search?q=` cards are client-side skeletons. #219 replaced the template with a dedicated connector that reads the first page of results from the page's Next.js (RSC) payload through the fingerprinted lane, using `discountedPrice` as the current price; a page without the results block is a `parse_error`. Deployed and verified live the same day: 59 listings for `RTX 5070` in 1.1 s. | `enabled` (verified working 2026-12-18) |
| `dell_uk` | Akamai denies plain HTTP clients by TLS fingerprint (HTTP 403 Access Denied, preserved in `tests/fixtures/dell_uk/access_denied.html`), and the Byparr lane had failed since 2026-10-19. On 2026-11-27 a `curl_cffi` request with a Chrome fingerprint got the full listing HTML from the production container. The connector now tries that lane first and falls back to FlareSolverr/Playwright only on `bot_blocked`. Keyword search moved from `/search/laptops?text=` (which ignored the query) to `/search/{query}`. A live run from the container parsed 5 listings for `XPS 14`, 12 for `Alienware` and 1 for `monitor 27`, each in about a second. | `enabled` (verified working) |
| `overclockers` | Cloudflare challenged plain HTTP and every browser lane in July, and Byparr later passed it at 128–165 s per page. On 2026-11-27 a request with a Chrome TLS fingerprint returned HTTP 200 with 40 result tiles in under a second from the production container. The template now uses `impersonate: chrome124`, the search form's `/search?q={query}`, `div.product-tile` cards and the `.sales` price (the tracking JSON's `price` is ex-VAT). A live connector run from the container parsed 40 listings for `RTX 5070`, 40 for `RTX 5090` and 22 for `Ryzen 7 9800X3D`; `tests/fixtures/overclockers/search_mixed.html` is trimmed from the captures. | `enabled` (verified working) |

This is a registry/template policy, not a health-check bypass: the disabled
status is persisted by the normal watch executor and remains visible through
the existing health API. No active watch currently targets these connectors.

## Live roster, 2026-12-18

The #67 sweep ran each registered connector once, one at a time, through `acquire_sources` (the watch-check path) inside the production container: image `5dd61999eb5d`, built from main at `3a280ba`. One query per connector, chosen to be something the site obviously stocks. `relevant` counts listings whose title contains a query word. `manufacturer_spec` (spec lookup) and the generic `shopify` connector (needs a store URL) were not swept. Aria (#65) is retired and no longer in the registry; its leftover production source record was removed at startup by #215 (deployed 2026-12-18).

### Working

| Connector | Query | Listings (relevant) | Time |
| --- | --- | ---: | ---: |
| `amazon_uk` | RTX 5070 | 16 (14) | 1.0 s |
| `ao` | RTX 5070 | 18 (18) | 9.7 s |
| `box` | 9800X3D | 6 (5) | 0.1 s |
| `ccl` | RTX 5070 | 18 (18) | 5.7 s |
| `cex` | Mac mini M1 | 13 (13) | 0.1 s |
| `currys` | RTX 5070 | 20 (20) | 9.4 s |
| `dell_uk` | XPS 14 | 4 (4) | 2.1 s |
| `ebay` | RTX 5070 | 50 (48) | 0.8 s |
| `ebuyer` | RTX 5070 | 59 (56); failed with HTTP 308 in the sweep, fixed by #219 and re-checked after deploy | 1.1 s |
| `facebook_marketplace` | Mac mini | 25 (24) | 11.5 s |
| `hotukdeals` | PS5 | 3 (1); RSS feed, matched downstream | 0.2 s |
| `johnlewis` | MacBook Air | 6 (6) | 0.5 s |
| `overclockers` | RTX 5070 | 40 (40) | 0.7 s |
| `scan` | RTX 5070 | 86 (86) | 4.0 s |
| `aliexpress` | RTX 5070 | 1; the first attempt failed with "browser discovery unavailable", the retry succeeded | 3.3 s |

Every listing above carried a price.

### Failing or empty

| Connector | Query | Result | Issue |
| --- | --- | --- | --- |
| `laptopsdirect` | MacBook Air | `failed`/`http_error`, HTTP 500 | #209 |
| `novatech` | RTX 5070 | `blocked`/`access_denied`, HTTP 403 | #209 |
| `gumtree` | Mac mini | `blocked`/`bot_blocked` | #210 |
| `reddit_buildapcsalesuk` | RTX | `blocked`/`rate_limited` | #210 |
| `reddit_hardwareswapuk` | GPU | `blocked`/`rate_limited` | #210 |
| `very_uk` | MacBook Air | `success_empty`; Byparr gets Akamai "Access Denied" | #208 |
| `backmarket` | Mac mini M1 | `success_empty`; Byparr gets the real results page, so the parser (or the `.com` search URL) is at fault | #208 |
| `onbuy` | RTX 5070 | `success_empty`; Byparr gets the real results page | #208 |
| `argos` | AirPods Pro | `success_empty` | #211 |
| `musicmagpie` | iPhone 13 | `success_empty` | #211 |
| `cdkeys`, `depop`, `vinted`, `mercari_uk`, `etsy`, `game_digital`, `ee_gaming`, `camelcamelcamel` | various | `success_empty` | #213 |

### Needs configuration

| Connector | Result | Issue |
| --- | --- | --- |
| `google_shopping` | "requires a configured external browser backend"; configuring Camofox is not enough (text snapshot, not HTML) | #216 |
| `costco_uk` | `blocked`/`auth_failed`: needs `COSTCO_SESSION_COOKIE` | none; unused |
