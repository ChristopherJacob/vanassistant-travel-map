"""Tests for saved trips and their archived routes."""

from datetime import UTC, datetime
from unittest.mock import patch

import pytest

from custom_components.travel_map.const import STORE_KEY
from custom_components.travel_map.history import RouteResult
from custom_components.travel_map.models import RoutePoint
from custom_components.travel_map.trip_store import (
    DuplicateTripNameError,
    RouteArchiveError,
    TripStore,
)

START = datetime(2026, 8, 1, tzinfo=UTC)
END = datetime(2026, 8, 2, tzinfo=UTC)
ROUTE = RouteResult(
    [
        RoutePoint(datetime(2026, 8, 1, 12, 0, 0, 123456, UTC), 35.0, -82.0),
        RoutePoint(END, 35.1, -82.1),
    ],
    3,
    14_370.5,
)


@pytest.fixture
async def store(hass, hass_storage) -> TripStore:
    """Return an empty trip store."""
    store = TripStore(hass)
    await store.async_load()
    return store


async def test_saved_trip_and_route_survive_a_restart(
    hass, hass_storage, store
) -> None:
    """Routes round-trip exactly and stay out of the metadata file."""
    trip = await store.async_create("Blue Ridge", "zone.home", START, END, ROUTE)

    restarted = TripStore(hass)
    await restarted.async_load()

    assert await restarted.async_list() == [trip]
    assert trip.route_status == "complete"
    assert trip.point_count == 2
    assert await restarted.async_load_route(trip.id) == ROUTE
    assert "points" not in hass_storage[STORE_KEY]["data"]["trips"][0]


async def test_trip_store_rejects_case_insensitive_duplicate_names(
    hass_storage, store
) -> None:
    """A rejected duplicate leaves no orphaned route."""
    await store.async_create("Blue Ridge", "zone.home", START, END, ROUTE)
    keys = set(hass_storage)

    with pytest.raises(DuplicateTripNameError):
        await store.async_create("blue ridge", "zone.home", START, END, ROUTE)

    assert set(hass_storage) == keys


async def test_delete_removes_the_route(hass_storage, store) -> None:
    """Deleting a trip removes its location data."""
    trip = await store.async_create("Blue Ridge", "zone.home", START, END, ROUTE)

    assert await store.async_delete(trip.id) is True

    assert set(hass_storage) == {STORE_KEY}


async def test_silent_route_write_failure_does_not_save_the_trip(store) -> None:
    """Store swallows write errors, so the read-back must catch them."""
    with (
        patch("custom_components.travel_map.trip_store.Store.async_save"),
        pytest.raises(RouteArchiveError),
    ):
        await store.async_create("Blue Ridge", "zone.home", START, END, ROUTE)

    assert await store.async_list() == []


async def test_archiving_a_deleted_trip_does_not_recreate_its_route(
    hass_storage, store
) -> None:
    """A delete that races a Recorder read wins."""
    trip = await store.async_create("Blue Ridge", "zone.home", START, END, ROUTE)
    await store.async_delete(trip.id)

    await store.async_archive_route(trip.id, ROUTE)

    assert set(hass_storage) == {STORE_KEY}
