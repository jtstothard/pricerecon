"""Regression tests for generic connector construction."""

from typing import Any

from pricerecon.connectors.factory import validate_and_create_connector


def test_operational_source_metadata_is_not_passed_to_strict_constructor() -> None:
    received: dict[str, Any] = {}

    class StrictConnector:
        def __init__(self, config: dict[str, Any] | None = None) -> None:
            received["config"] = config

    connector = validate_and_create_connector(
        StrictConnector,
        "amazon_uk",
        {"enabled": True, "config": {"impersonate": "chrome124"}},
    )

    assert isinstance(connector, StrictConnector)
    assert received == {"config": {"impersonate": "chrome124"}}


def test_connector_specific_settings_are_preserved() -> None:
    received: dict[str, Any] = {}

    class StrictConnector:
        def __init__(self, app_id: str, cert_id: str | None = None) -> None:
            received.update(app_id=app_id, cert_id=cert_id)

    validate_and_create_connector(
        StrictConnector,
        "ebay",
        {"enabled": False, "app_id": "app", "cert_id": "cert"},
    )

    assert received == {"app_id": "app", "cert_id": "cert"}


def test_source_display_name_is_not_passed_to_constructor() -> None:
    received: dict[str, Any] = {}

    class StrictConnector:
        def __init__(self, latitude: float | None = None) -> None:
            received["latitude"] = latitude

    validate_and_create_connector(
        StrictConnector, "facebook_marketplace", {"name": "facebook_marketplace", "latitude": 1.0}
    )

    assert received == {"latitude": 1.0}


def test_facebook_marketplace_per_watch_location_reaches_search_url() -> None:
    """A watch source config copied from /api/sources (with ``name``) sets the location."""
    from pricerecon.connectors.fb_marketplace import FacebookMarketplaceConnector

    connector = validate_and_create_connector(
        FacebookMarketplaceConnector,
        "facebook_marketplace",
        {
            "name": "facebook_marketplace",
            "enabled": True,
            "latitude": 52.6309,
            "longitude": 1.2974,
            "radius_km": 60,
        },
    )

    url = connector._search_url("mac mini")
    assert "latitude=52.6309" in url
    assert "longitude=1.2974" in url
    assert "radius=60" in url
