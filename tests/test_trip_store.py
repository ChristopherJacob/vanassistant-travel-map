"""Tests for saved trip metadata."""

from datetime import UTC, datetime

import pytest

from custom_components.travel_map.trip_store import DuplicateTripNameError, TripStore


async def test_trip_store_round_trips_metadata_without_coordinates(hass) -> None:
    """Saved trips contain derived metadata, never a duplicate route."""
    store = TripStore(hass)
    await store.async_load()

    trip = await store.async_create(
        "Blue Ridge",
        "zone.home",
        datetime(2026, 8, 1, tzinfo=UTC),
        datetime(2026, 8, 2, tzinfo=UTC),
        99,
        1234.5,
    )

    saved = (await store.async_list())[0]
    assert saved == trip
    assert set(saved.as_dict()) == {
        "id",
        "name",
        "entity_id",
        "start",
        "end",
        "point_count",
        "distance_meters",
        "created_at",
    }


async def test_trip_store_rejects_case_insensitive_duplicate_names(hass) -> None:
    """Names are stable handles in the saved-trip list."""
    store = TripStore(hass)
    await store.async_load()
    start = datetime(2026, 8, 1, tzinfo=UTC)
    end = datetime(2026, 8, 2, tzinfo=UTC)
    await store.async_create("Blue Ridge", "zone.home", start, end, 2, 100.0)

    with pytest.raises(DuplicateTripNameError):
        await store.async_create("blue ridge", "zone.home", start, end, 2, 100.0)
