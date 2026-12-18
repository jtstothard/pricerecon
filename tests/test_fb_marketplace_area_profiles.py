"""Facebook Marketplace area profiles (#217).

A logged-in Marketplace session searches around the profile's saved location;
Facebook ignores the URL's coordinates and the /marketplace/<city>/ slug. A
second area therefore needs its own Camofox profile, selected per source with
``camofox_user_id``.
"""

from decimal import Decimal
from typing import Any, cast

import pytest

from pricerecon.connectors.factory import validate_and_create_connector
from pricerecon.connectors.fb_marketplace import FacebookMarketplaceConnector
from pricerecon.connectors.status import ConnectorDegradedError

RUNTIME_CONFIG: dict[str, Any] = {
    "browser_backends": {
        "facebook_camofox": {
            "type": "camofox",
            "endpoint": "http://camofox.test:9377",
            "options": {"user_id": "fb-marketplace", "session_key": "auth"},
        }
    }
}

# Shape of a Camofox accessibility snapshot of a Marketplace search, from a
# live capture on 2026-12-18 (titles shortened).
SNAPSHOT = """\
- button "Location: Stockport, Within 33 km": Stockport Within 33 km
- link "Mac Mini M4 16gb 256gb SSD, £550, Manchester, United Kingdom" [e48]:
  - /url: /marketplace/item/1067282702904666/?ref=search
  - img "Mac Mini M4 16gb 256gb SSD in Manchester, United Kingdom"
- link "Apple iMac A1418 21.5in Silver, £0, reduced from £20, Manchester, United Kingdom" [e41]:
  - /url: /marketplace/item/1837387483950143/?ref=search
- link "2x Apple iMac 27, £50, Radcliffe, Bury, United Kingdom" [e42]:
  - /url: https://www.facebook.com/marketplace/item/2542908279494906/
- link "Mac Mini, £35, reduced from £40, Stockport" [e45]:
  - /url: /marketplace/item/1020393573688890/
"""


def _build(source_config: dict[str, Any]) -> FacebookMarketplaceConnector:
    connector = cast(
        FacebookMarketplaceConnector,
        validate_and_create_connector(
            FacebookMarketplaceConnector, "facebook_marketplace", dict(source_config)
        ),
    )
    connector.configure_external_browser(
        RUNTIME_CONFIG, {"browser_backend": "facebook_camofox", **source_config}
    )
    return connector


@pytest.fixture(autouse=True)
def default_location(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FB_MARKETPLACE_LAT", "53.38")
    monkeypatch.setenv("FB_MARKETPLACE_LON", "-2.12")


def test_area_profile_is_selected_per_source() -> None:
    connector = _build(
        {
            "name": "facebook_marketplace",
            "browser_backend": "facebook_camofox",
            "camofox_user_id": "fb-marketplace-norfolk",
        }
    )

    backend = connector._external_browser._backends[0]
    assert backend.options["user_id"] == "fb-marketplace-norfolk"
    assert backend.options["session_key"] == "auth"
    assert connector._external_browser.has_authenticated_camofox_profile()


@pytest.mark.asyncio
async def test_per_watch_coordinates_with_logged_in_profile_fail_loudly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connector = _build({"latitude": 52.6309, "longitude": 1.2974, "radius_km": 60})

    async def navigate(url: str) -> None:
        raise AssertionError("must not search with coordinates Facebook will ignore")

    monkeypatch.setattr(connector, "navigate_external_browser", navigate)

    with pytest.raises(ConnectorDegradedError) as excinfo:
        await connector.search("mac mini")

    assert excinfo.value.detail == {"reason": "coordinates_ignored_by_profile"}
    assert "camofox_user_id" in str(excinfo.value)


def test_default_coordinates_from_environment_are_not_rejected() -> None:
    connector = _build({})

    connector._reject_ignored_coordinates()  # no error


def test_snapshot_listings_have_clean_titles_absolute_urls_and_towns() -> None:
    connector = _build({})

    listings = connector._parse_camofox_snapshot(SNAPSHOT)

    assert [(item.title_raw, item.price, item.location, item.url) for item in listings] == [
        (
            "Mac Mini M4 16gb 256gb SSD",
            Decimal("550"),
            "Manchester",
            "https://www.facebook.com/marketplace/item/1067282702904666",
        ),
        (
            "Apple iMac A1418 21.5in Silver",
            Decimal("0"),
            "Manchester",
            "https://www.facebook.com/marketplace/item/1837387483950143",
        ),
        (
            "2x Apple iMac 27",
            Decimal("50"),
            "Radcliffe, Bury",
            "https://www.facebook.com/marketplace/item/2542908279494906",
        ),
        (
            "Mac Mini",
            Decimal("35"),
            "Stockport",
            "https://www.facebook.com/marketplace/item/1020393573688890",
        ),
    ]
