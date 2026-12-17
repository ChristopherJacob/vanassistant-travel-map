"""Persist trips and their routes with Home Assistant's Store helper."""

import asyncio
import logging
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import (
    ARCHIVED_STATUSES,
    ROUTE_COMPLETE,
    ROUTE_PARTIAL,
    ROUTE_STORE_KEY_PREFIX,
    ROUTE_STORE_VERSION,
    STORE_KEY,
    STORE_VERSION,
)
from .history import RouteResult
from .models import RoutePoint, Trip

LOGGER = logging.getLogger(__name__)


class DuplicateTripNameError(ValueError):
    """Raised when a trip name is already in use."""


class RouteArchiveError(RuntimeError):
    """Raised when a route could not be durably written."""


def _serialize_route(route: RouteResult) -> dict[str, Any]:
    return {
        "skipped_points": route.skipped_points,
        "distance_meters": route.distance_meters,
        "points": [
            [point.timestamp.timestamp(), point.latitude, point.longitude]
            for point in route.points
        ],
    }


def _deserialize_route(data: dict[str, Any]) -> RouteResult:
    return RouteResult(
        points=[
            RoutePoint(datetime.fromtimestamp(timestamp, UTC), latitude, longitude)
            for timestamp, latitude, longitude in data["points"]
        ],
        skipped_points=int(data["skipped_points"]),
        distance_meters=float(data["distance_meters"]),
    )


class TripStore:
    """Trip metadata in one file, plus one lazily loaded file per route."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        self._lock = asyncio.Lock()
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
        route: RouteResult,
    ) -> Trip:
        """Archive the route, then persist the trip that refers to it."""
        async with self._lock:
            return await self._async_create(name, entity_id, start, end, route)

    async def _async_create(
        self,
        name: str,
        entity_id: str,
        start: datetime,
        end: datetime,
        route: RouteResult,
    ) -> Trip:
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
            point_count=len(route.points),
            distance_meters=route.distance_meters,
            created_at=datetime.now(UTC),
            route_status=ROUTE_COMPLETE,
        )
        await self._async_write_route(trip.id, route)
        self._trips[trip.id] = trip
        await self._async_save()
        return trip

    async def async_delete(self, trip_id: str) -> bool:
        """Delete one trip with its route and report whether it existed."""
        async with self._lock:
            if self._trips.pop(trip_id, None) is None:
                return False
            await self._async_save()
            await self._async_remove_route(trip_id)
            return True

    async def async_load_route(self, trip_id: str) -> RouteResult | None:
        """Return a trip's archived route, or None if it has none."""
        data = await self._route_store(trip_id).async_load()
        if data is None:
            return None
        return await self._hass.async_add_executor_job(_deserialize_route, data)

    async def async_archive_route(self, trip_id: str, route: RouteResult) -> None:
        """Archive a route read from Recorder for an already saved trip."""
        async with self._lock:
            trip = self._trips.get(trip_id)
            if trip is None:  # Deleted while Recorder was being read.
                return
            if (
                trip.route_status in ARCHIVED_STATUSES
                and await self.async_load_route(trip_id) is not None
            ):
                return
            await self._async_write_route(trip_id, route)
            if len(route.points) < trip.point_count:
                # Keep the original totals; they describe the whole trip.
                trip = replace(trip, route_status=ROUTE_PARTIAL)
            else:
                trip = replace(
                    trip,
                    route_status=ROUTE_COMPLETE,
                    point_count=len(route.points),
                    distance_meters=route.distance_meters,
                )
            self._trips[trip_id] = trip
            await self._async_save()

    async def async_set_route_status(self, trip_id: str, status: str) -> None:
        """Persist a route status if it changed."""
        async with self._lock:
            trip = self._trips.get(trip_id)
            if trip is None or trip.route_status == status:
                return
            self._trips[trip_id] = replace(trip, route_status=status)
            await self._async_save()

    def _route_store(self, trip_id: str) -> Store[dict[str, Any]]:
        return Store[dict[str, Any]](
            self._hass,
            ROUTE_STORE_VERSION,
            f"{ROUTE_STORE_KEY_PREFIX}{trip_id}",
            private=True,
            atomic_writes=True,
            serialize_in_event_loop=False,
        )

    async def _async_write_route(self, trip_id: str, route: RouteResult) -> None:
        """Write a route and confirm it by reading it back.

        Store logs write failures rather than raising them, so a successful
        return from async_save does not prove that the route reached disk.
        """
        data = await self._hass.async_add_executor_job(_serialize_route, route)
        store = self._route_store(trip_id)
        await store.async_save(data)
        if await self._route_store(trip_id).async_load() != data:
            await store.async_remove()
            raise RouteArchiveError(trip_id)

    async def _async_remove_route(self, trip_id: str) -> None:
        try:
            await self._route_store(trip_id).async_remove()
        except OSError:
            LOGGER.exception("Unable to delete the route for trip %s", trip_id)

    async def _async_save(self) -> None:
        await self._store.async_save(
            {"trips": [trip.as_dict() for trip in self._trips.values()]}
        )
