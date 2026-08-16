"""Persist named-trip metadata with Home Assistant's Store helper."""

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import STORE_KEY, STORE_VERSION
from .models import Trip


class DuplicateTripNameError(ValueError):
    """Raised when a trip name is already in use."""


class TripStore:
    """Versioned, metadata-only trip persistence."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._store = Store[dict[str, Any]](
            hass,
            STORE_VERSION,
            STORE_KEY,
            serialize_in_event_loop=True,
        )
        self._trips: dict[str, Trip] = {}

    async def async_load(self) -> None:
        """Load saved trips, treating a missing store as empty."""
        data = await self._store.async_load() or {"trips": []}
        self._trips = {
            trip.id: trip
            for item in data.get("trips", [])
            if isinstance(item, dict)
            for trip in [Trip.from_dict(item)]
        }

    async def async_list(self) -> list[Trip]:
        """Return trips newest first."""
        return sorted(
            self._trips.values(),
            key=lambda trip: trip.created_at,
            reverse=True,
        )

    async def async_get(self, trip_id: str) -> Trip | None:
        """Return one trip by ID."""
        return self._trips.get(trip_id)

    async def async_create(
        self,
        name: str,
        entity_id: str,
        start: datetime,
        end: datetime,
        point_count: int,
        route_distance_meters: float,
    ) -> Trip:
        """Create and immediately persist a trip."""
        normalized_name = name.strip()
        if any(
            trip.name.casefold() == normalized_name.casefold()
            for trip in self._trips.values()
        ):
            raise DuplicateTripNameError(normalized_name)
        trip = Trip(
            id=uuid4().hex,
            name=normalized_name,
            entity_id=entity_id.lower(),
            start=start.astimezone(UTC),
            end=end.astimezone(UTC),
            point_count=point_count,
            distance_meters=route_distance_meters,
            created_at=datetime.now(UTC),
        )
        self._trips[trip.id] = trip
        await self._async_save()
        return trip

    async def async_delete(self, trip_id: str) -> bool:
        """Delete one trip and report whether it existed."""
        if self._trips.pop(trip_id, None) is None:
            return False
        await self._async_save()
        return True

    async def _async_save(self) -> None:
        await self._store.async_save(
            {"trips": [trip.as_dict() for trip in self._trips.values()]}
        )
