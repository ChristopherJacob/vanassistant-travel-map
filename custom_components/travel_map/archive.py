"""Serve saved trips from their archive, filling it from Recorder when needed."""

import logging
from datetime import UTC, datetime

from homeassistant.core import HomeAssistant

from .const import ARCHIVED_STATUSES, ROUTE_UNAVAILABLE
from .history import HistoryPurgedError, RouteResult, async_get_route
from .models import Trip
from .trip_store import RouteArchiveError, TripStore

LOGGER = logging.getLogger(__name__)


async def async_get_trip_route(
    hass: HomeAssistant, store: TripStore, trip: Trip
) -> RouteResult:
    """Return a saved trip's route, archiving it first if necessary."""
    route = await store.async_load_route(trip.id)
    if route is not None:
        return route

    try:
        route = await async_get_route(hass, trip.entity_id, trip.start, trip.end)
        if len(route.points) < 2:
            raise HistoryPurgedError("Recorder no longer contains this route")
    except HistoryPurgedError:
        await store.async_set_route_status(trip.id, ROUTE_UNAVAILABLE)
        raise

    # Archiving an unfinished trip would permanently truncate it.
    if trip.end <= datetime.now(UTC):
        try:
            await store.async_archive_route(trip.id, route)
        except RouteArchiveError:
            LOGGER.exception("Unable to archive the route for trip %s", trip.id)
    return route


async def async_archive_saved_trips(hass: HomeAssistant, store: TripStore) -> None:
    """Archive trips saved before routes were kept, while Recorder has them."""
    for trip in await store.async_list():
        if trip.route_status in ARCHIVED_STATUSES or trip.end > datetime.now(UTC):
            continue
        try:
            await async_get_trip_route(hass, store, trip)
        except HistoryPurgedError:
            LOGGER.debug("Recorder no longer has the route for trip %s", trip.id)
        except Exception:
            LOGGER.exception("Unable to archive the route for trip %s", trip.id)
