"""Tests that saved trips outlive Recorder history."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.components.http import KEY_HASS

from custom_components.travel_map.archive import (
    async_archive_saved_trips,
    async_get_trip_route,
)
from custom_components.travel_map.const import DATA_STORE, DOMAIN, STORE_KEY
from custom_components.travel_map.exports import Basemap
from custom_components.travel_map.history import HistoryPurgedError, RouteResult
from custom_components.travel_map.models import RoutePoint
from custom_components.travel_map.trip_store import TripStore
from custom_components.travel_map.views import TravelMapExportView
from custom_components.travel_map.websocket import async_register_commands

START = datetime(2026, 8, 1, 12, tzinfo=UTC)
END = datetime(2026, 8, 1, 13, tzinfo=UTC)
ROUTE = RouteResult(
    [RoutePoint(START, 35.0, -82.0), RoutePoint(END, 35.1, -82.1)], 0, 14_370.0
)
ARCHIVE_RECORDER = "custom_components.travel_map.archive.async_get_route"
SAVE_RECORDER = "custom_components.travel_map.websocket.async_get_route"


async def _legacy_store(hass, hass_storage, *, points=2, end=END) -> TripStore:
    """Load a trip written by version 0.1.1."""
    hass_storage[STORE_KEY] = {
        "version": 1,
        "minor_version": 1,
        "key": STORE_KEY,
        "data": {
            "trips": [
                {
                    "id": "old",
                    "name": "Old trip",
                    "entity_id": "zone.home",
                    "start": START.isoformat(),
                    "end": end.isoformat(),
                    "point_count": points,
                    "distance_meters": 99_000.0,
                    "created_at": END.isoformat(),
                }
            ]
        },
    }
    store = TripStore(hass)
    await store.async_load()
    return store


async def test_saved_trip_opens_and_exports_after_recorder_purge(
    hass, hass_storage, hass_ws_client
) -> None:
    """Save, purge, restart: Open and every export still work."""
    store = TripStore(hass)
    await store.async_load()
    hass.data[DOMAIN] = {DATA_STORE: store}
    async_register_commands(hass)
    client = await hass_ws_client(hass)
    with patch(SAVE_RECORDER, AsyncMock(return_value=ROUTE)):
        await client.send_json(
            {
                "id": 1,
                "type": "travel_map/save_trip",
                "name": "Blue Ridge",
                "entity_id": "zone.home",
                "start": START.isoformat(),
                "end": END.isoformat(),
            }
        )
        trip_id = (await client.receive_json())["result"]["id"]

    store = TripStore(hass)
    await store.async_load()
    hass.data[DOMAIN][DATA_STORE] = store
    request = type("Request", (dict,), {"app": {KEY_HASS: hass}})(
        hass_user=SimpleNamespace(is_admin=True)
    )
    with (
        patch(ARCHIVE_RECORDER, AsyncMock(side_effect=HistoryPurgedError)) as recorder,
        patch(
            "custom_components.travel_map.views.build_basemap",
            return_value=Basemap(b"map", (34.0, -83.0), (36.0, -81.0)),
        ),
        patch(
            "custom_components.travel_map.views.build_png_export", return_value=b"png"
        ) as build_png,
        patch(
            "custom_components.travel_map.views.build_pdf_export", return_value=b"pdf"
        ),
    ):
        await client.send_json(
            {"id": 2, "type": "travel_map/get_trip", "trip_id": trip_id}
        )
        opened = await client.receive_json()
        exports = {
            kind: await TravelMapExportView().get(request, trip_id, kind)
            for kind in ("html", "png", "pdf")
        }

    recorder.assert_not_called()
    assert opened["result"]["trip"]["route_status"] == "complete"
    assert [p["latitude"] for p in opened["result"]["route"]["points"]] == [35.0, 35.1]
    assert "35.1" in exports["html"].text
    assert build_png.call_args.args[0] == ROUTE.points
    assert exports["png"].body == b"png"
    assert exports["pdf"].body == b"pdf"


async def test_unfinished_trip_is_not_saved(hass, hass_storage, hass_ws_client) -> None:
    """A copy taken mid-trip would silently lose the rest of the drive."""
    store = TripStore(hass)
    await store.async_load()
    hass.data[DOMAIN] = {DATA_STORE: store}
    async_register_commands(hass)
    client = await hass_ws_client(hass)
    now = datetime.now(UTC)

    with patch(SAVE_RECORDER, AsyncMock(return_value=ROUTE)):
        await client.send_json(
            {
                "id": 1,
                "type": "travel_map/save_trip",
                "name": "Today",
                "entity_id": "zone.home",
                "start": (now - timedelta(hours=1)).isoformat(),
                "end": (now + timedelta(hours=1)).isoformat(),
            }
        )
        response = await client.receive_json()

    assert response["error"]["code"] == "trip_not_finished"
    assert await store.async_list() == []


@pytest.mark.parametrize(
    ("saved_points", "status", "distance"),
    [(2, "complete", 14_370.0), (50, "partial", 99_000.0)],
)
async def test_legacy_trip_is_archived(
    hass, hass_storage, saved_points, status, distance
) -> None:
    """Older trips are copied, and truncated ones are flagged."""
    store = await _legacy_store(hass, hass_storage, points=saved_points)

    with patch(ARCHIVE_RECORDER, AsyncMock(return_value=ROUTE)):
        await async_archive_saved_trips(hass, store)

    trip = await store.async_get("old")
    assert (trip.route_status, trip.distance_meters) == (status, distance)
    assert await store.async_load_route("old") == ROUTE


@pytest.mark.parametrize(
    ("recorder", "status"),
    [
        (AsyncMock(side_effect=HistoryPurgedError), "unavailable"),
        (AsyncMock(return_value=RouteResult([], 0, 0.0)), "unavailable"),
        (AsyncMock(side_effect=RuntimeError("database locked")), "pending"),
    ],
)
async def test_legacy_trip_that_cannot_be_archived(
    hass, hass_storage, recorder, status
) -> None:
    """Purged trips are labelled, while transient errors are retried."""
    store = await _legacy_store(hass, hass_storage)

    with patch(ARCHIVE_RECORDER, recorder):
        await async_archive_saved_trips(hass, store)

    assert (await store.async_get("old")).route_status == status
    assert await store.async_load_route("old") is None


async def test_unfinished_legacy_trip_is_shown_but_not_archived(
    hass, hass_storage
) -> None:
    """An old trip with a future end keeps reading Recorder until it ends."""
    store = await _legacy_store(
        hass, hass_storage, end=datetime.now(UTC) + timedelta(days=1)
    )

    with patch(ARCHIVE_RECORDER, AsyncMock(return_value=ROUTE)):
        route = await async_get_trip_route(hass, store, await store.async_get("old"))

    assert route == ROUTE
    assert (await store.async_get("old")).route_status == "pending"
    assert await store.async_load_route("old") is None
