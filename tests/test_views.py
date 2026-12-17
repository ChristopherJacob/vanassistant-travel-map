"""Tests for export download helpers."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from aiohttp import web
from homeassistant.components.http import KEY_HASS
from homeassistant.exceptions import Unauthorized

from custom_components.travel_map.const import DATA_STORE, DOMAIN
from custom_components.travel_map.exports import Basemap
from custom_components.travel_map.history import RouteResult
from custom_components.travel_map.models import RoutePoint, Trip
from custom_components.travel_map.views import TravelMapExportView, safe_filename


def test_safe_filename_removes_path_and_markup_characters() -> None:
    """Trip names cannot control download paths or response headers."""
    assert safe_filename("../Blue <Ridge> 2026!") == "blue-ridge-2026"


class FakeRequest(dict):
    """Minimal request carrying HA auth and app state."""

    def __init__(self, hass, *, is_admin: bool) -> None:
        super().__init__(hass_user=SimpleNamespace(is_admin=is_admin))
        self.app = {KEY_HASS: hass}


async def test_export_rejects_non_admin_before_accessing_trip_data(hass) -> None:
    """A copied export URL cannot expose route data to a non-admin."""
    request = FakeRequest(hass, is_admin=False)

    with pytest.raises(Unauthorized):
        await TravelMapExportView().get(request, "secret-trip", "html")


async def test_export_reports_unloaded_integration(hass) -> None:
    """Permanent HTTP registration remains safe after config-entry unload."""
    request = FakeRequest(hass, is_admin=True)

    with pytest.raises(web.HTTPServiceUnavailable) as raised:
        await TravelMapExportView().get(request, "trip", "html")

    assert raised.value.text == "Travel Map is not loaded"


async def test_authenticated_html_export_has_download_headers_and_metadata(
    hass,
) -> None:
    """A saved trip completes the authenticated HTTP export path."""
    start = datetime(2026, 8, 1, 12, tzinfo=UTC)
    end = datetime(2026, 8, 1, 13, tzinfo=UTC)
    trip = Trip(
        id="trip",
        name="Blue Ridge",
        entity_id="zone.home",
        start=start,
        end=end,
        point_count=2,
        distance_meters=14_370,
        created_at=end,
    )
    points = [RoutePoint(start, 35.0, -82.0), RoutePoint(end, 35.1, -82.1)]
    store = SimpleNamespace(
        async_get=AsyncMock(return_value=trip),
        async_load_route=AsyncMock(return_value=None),
        async_archive_route=AsyncMock(),
    )
    hass.data[DOMAIN] = {DATA_STORE: store}
    request = FakeRequest(hass, is_admin=True)

    with (
        patch(
            "custom_components.travel_map.archive.async_get_route",
            new=AsyncMock(return_value=RouteResult(points, 0, 14_370)),
        ),
        patch(
            "custom_components.travel_map.views.build_basemap",
            return_value=Basemap(b"map", (34.0, -83.0), (36.0, -81.0)),
        ),
    ):
        response = await TravelMapExportView().get(request, "trip", "html")

    assert response.status == 200
    assert response.headers["Content-Disposition"] == (
        'attachment; filename="blue-ridge.html"'
    )
    assert "Blue Ridge" in response.text
    assert "2 recorded / 2 rendered points" in response.text
