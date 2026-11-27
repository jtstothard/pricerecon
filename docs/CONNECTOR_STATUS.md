# Connector status notes

The following connectors are intentionally registered but disabled. They raise
`ConnectorDegradedError(status=disabled)` before making a request, so watches
record an explicit unavailable state instead of a misleading empty result or a
generic transport error. Re-enable a connector only after its endpoint and
access lane have been revalidated and its fixture is updated.

| Connector | Evidence | Current state |
| --- | --- | --- |
| `ao` | The 2026-07-28 direct probe returned a Cloudflare challenge (HTTP 403, `Just a moment...`) for `https://www.ao.com/uk/search?search=RTX%205070`; the configured Byparr/FlareSolverr lane previously returned an HTTP 404 AO error page. Both access lanes are exhausted; see `docs/connector-baseline-2026-07.md`. | `disabled` |
| `box` | Baseline probe of `https://www.box.co.uk/search?search=RTX%205070` returned HTTP 404 with no product cards. A current read-only probe receives Cloudflare HTTP 403, and no alternate route has been verified to return product HTML. | `disabled` |
| `ccl` | Direct HTTP gets a Cloudflare challenge; the FlareSolverr/Byparr lane passes it in about 15 s. On 2026-11-24 the old `/search/{query}` path returned CCL's "Not Found" page, so the template now uses the site form's `/search?query={query}` and the current `div.product-preview-card` markup. A live connector run through Byparr parsed 15 priced listings for `RTX 5070` and 13 for `RTX 5090`; `tests/fixtures/ccl/search_rtx_5070.html` is trimmed from that capture. | `enabled` (verified working) |
| `ebuyer` | The endpoint `/searchresults?descriptionfilter=RTX 5070` returns HTTP 200 via `httpx` but timed out under the baseline's `urllib` probe. The HTML selectors target empty placeholder elements; product data is in client-side JSON and card attributes. Fixed in commit on `wt/t_4ee91da0`: JSON parser now joins `ecommerceData.impressions` to card `li-url` and `li-imageurl` attributes for real product URLs and images; `use_flare_solverr` disabled (direct HTTP works). | `enabled` (verified working) |
| `dell_uk` | Akamai denies plain HTTP clients by TLS fingerprint (HTTP 403 Access Denied, preserved in `tests/fixtures/dell_uk/access_denied.html`), and the Byparr lane had failed since 2026-10-19. On 2026-11-27 a `curl_cffi` request with a Chrome fingerprint got the full listing HTML from the production container. The connector now tries that lane first and falls back to FlareSolverr/Playwright only on `bot_blocked`. Keyword search moved from `/search/laptops?text=` (which ignored the query) to `/search/{query}`. A live run from the container parsed 5 listings for `XPS 14`, 12 for `Alienware` and 1 for `monitor 27`, each in about a second. | `enabled` (verified working) |
| `overclockers` | Cloudflare challenged plain HTTP and every browser lane in July, and Byparr later passed it at 128–165 s per page. On 2026-11-27 a request with a Chrome TLS fingerprint returned HTTP 200 with 40 result tiles in under a second from the production container. The template now uses `impersonate: chrome124`, the search form's `/search?q={query}`, `div.product-tile` cards and the `.sales` price (the tracking JSON's `price` is ex-VAT). A live connector run from the container parsed 40 listings for `RTX 5070`, 40 for `RTX 5090` and 22 for `Ryzen 7 9800X3D`; `tests/fixtures/overclockers/search_mixed.html` is trimmed from the captures. | `enabled` (verified working) |

This is a registry/template policy, not a health-check bypass: the disabled
status is persisted by the normal watch executor and remains visible through
the existing health API. No active watch currently targets these connectors.