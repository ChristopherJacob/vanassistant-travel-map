"""Administrator-only WebSocket commands for the Travel Map panel."""

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.components.websocket_api import ActiveConnection
from homeassistant.core import HomeAssistant, callback

from .archive import async_get_trip_route
from .const import (
    CONF_ROUTE_ENTITY_ID,
    DATA_STORE,
    DEFAULT_ROUTE_ENTITY_ID,
    DOMAIN,
    MAX_PREVIEW_POINTS,
    MAX_TRIP_DURATION_DAYS,
    MAX_TRIP_NAME_LENGTH,
)
from .history import (
    HistoryPurgedError,
    RouteResult,
    TooManyRoutePointsError,
    async_get_route,
)
from .route import simplify_route
from .trip_store import DuplicateTripNameError, RouteArchiveError, TripStore

TRIP_FIELDS = {
    vol.Required("name"): str,
    vol.Required("entity_id"): str,
    vol.Required("start"): str,
    vol.Required("end"): str,
}

LOGGER = logging.getLogger(__name__)


def validate_trip_request(message: dict[str, Any]) -> dict[str, str]:
    """Return field-specific errors for user-supplied trip values."""
    errors: dict[str, str] = {}
    name = str(message.get("name", "")).strip()
    if not name:
        errors["name"] = "Trip name is required"
    elif len(name) > MAX_TRIP_NAME_LENGTH:
        errors["name"] = f"Trip name must be {MAX_TRIP_NAME_LENGTH} characters or fewer"
    if "." not in str(message.get("entity_id", "")):
        errors["entity_id"] = "Choose a valid entity ID"
    try:
        start = datetime.fromisoformat(str(message.get("start", "")))
    except ValueError:
        errors["start"] = "Choose a valid start time"
        start = None
    try:
        end = datetime.fromisoformat(str(message.get("end", "")))
    except ValueError:
        errors["end"] = "Choose a valid end time"
        end = None
    if start and start.tzinfo is None:
        errors["start"] = "Start time must include a UTC offset"
    if end and end.tzinfo is None:
        errors["end"] = "End time must include a UTC offset"
    if start and end and start.tzinfo and end.tzinfo and end <= start:
        errors["end"] = "End time must be after start time"
    elif (
        start
        and end
        and start.tzinfo
        and end.tzinfo
        and end - start > timedelta(days=MAX_TRIP_DURATION_DAYS)
    ):
        errors["end"] = (
            f"Trips may span at most {MAX_TRIP_DURATION_DAYS} days"
        )
    return errors


def _store(hass: HomeAssistant) -> TripStore | None:
    return hass.data.get(DOMAIN, {}).get(DATA_STORE)


def _loaded_store(
    hass: HomeAssistant,
    connection: ActiveConnection,
    message: dict[str, Any],
) -> TripStore | None:
    store = _store(hass)
    if store is None:
        connection.send_error(
            message["id"], "not_loaded", "Travel Map is not loaded."
        )
    return store


def configured_entity_id(hass: HomeAssistant) -> str:
    """Return the route entity selected in the integration config flow."""
    entries = hass.config_entries.async_entries(DOMAIN)
    if not entries:
        return DEFAULT_ROUTE_ENTITY_ID
    return str(entries[0].data.get(CONF_ROUTE_ENTITY_ID, DEFAULT_ROUTE_ENTITY_ID))


def _trip_values(message: dict[str, Any]) -> tuple[str, str, datetime, datetime]:
    return (
        message["name"].strip(),
        message["entity_id"].lower(),
        datetime.fromisoformat(message["start"]),
        datetime.fromisoformat(message["end"]),
    )


@websocket_api.websocket_command({vol.Required("type"): "travel_map/list_trips"})
@websocket_api.require_admin
@websocket_api.async_response
async def websocket_list_trips(
    hass: HomeAssistant, connection: ActiveConnection, message: dict[str, Any]
) -> None:
    """Return saved trip metadata."""
    store = _loaded_store(hass, connection, message)
    if store is None:
        return
    connection.send_result(
        message["id"],
        [trip.as_dict() for trip in await store.async_list()],
    )


@websocket_api.websocket_command({vol.Required("type"): "travel_map/get_config"})
@websocket_api.require_admin
@websocket_api.async_response
async def websocket_get_config(
    hass: HomeAssistant, connection: ActiveConnection, message: dict[str, Any]
) -> None:
    """Return the route entity configured for new trips."""
    connection.send_result(
        message["id"], {"entity_id": configured_entity_id(hass)}
    )


async def _async_derive_route(
    hass: HomeAssistant,
    connection: ActiveConnection,
    message: dict[str, Any],
):
    errors = validate_trip_request(message)
    if errors:
        connection.send_error(message["id"], "invalid_format", str(errors))
        return None
    _, entity_id, start, end = _trip_values(message)
    try:
        route = await async_get_route(hass, entity_id, start, end)
    except HistoryPurgedError:
        connection.send_error(
            message["id"],
            "history_purged",
            "This entire interval is older than Recorder's retained history.",
        )
        return None
    except TooManyRoutePointsError:
        connection.send_error(
            message["id"],
            "too_many_points",
            "This interval contains more than 300,000 states; choose a shorter trip.",
        )
        return None
    except Exception:
        LOGGER.exception("Unable to read Travel Map Recorder history")
        connection.send_error(
            message["id"],
            "recorder_error",
            "Recorder history could not be read; check the Home Assistant logs.",
        )
        return None
    if len(route.points) < 2:
        connection.send_error(
            message["id"],
            "no_route",
            "No journey with at least two distinct locations was found. The van may have been stationary, or Recorder may have purged this period.",
        )
        return None
    return route


async def _async_route_payload(
    hass: HomeAssistant, route: RouteResult
) -> dict[str, Any]:
    """Return a route in the shape the panel's map and summary expect."""
    rendered = await hass.async_add_executor_job(
        simplify_route, route.points, MAX_PREVIEW_POINTS
    )
    latitudes = [point.latitude for point in rendered]
    longitudes = [point.longitude for point in rendered]
    return {
        "points": [point.as_dict() for point in rendered],
        "raw_point_count": len(route.points),
        "rendered_point_count": len(rendered),
        "skipped_point_count": route.skipped_points,
        "distance_meters": route.distance_meters,
        "bounds": [
            min(latitudes),
            min(longitudes),
            max(latitudes),
            max(longitudes),
        ],
    }


@websocket_api.websocket_command(
    {vol.Required("type"): "travel_map/preview_trip", **TRIP_FIELDS}
)
@websocket_api.require_admin
@websocket_api.async_response
async def websocket_preview_trip(
    hass: HomeAssistant, connection: ActiveConnection, message: dict[str, Any]
) -> None:
    """Preview a selected Recorder interval."""
    route = await _async_derive_route(hass, connection, message)
    if route is None:
        return
    connection.send_result(message["id"], await _async_route_payload(hass, route))


@websocket_api.websocket_command(
    {vol.Required("type"): "travel_map/save_trip", **TRIP_FIELDS}
)
@websocket_api.require_admin
@websocket_api.async_response
async def websocket_save_trip(
    hass: HomeAssistant, connection: ActiveConnection, message: dict[str, Any]
) -> None:
    """Validate and persist a named trip with a permanent copy of its route."""
    errors = validate_trip_request(message)
    if not errors and datetime.fromisoformat(message["end"]) > datetime.now(UTC):
        connection.send_error(
            message["id"],
            "trip_not_finished",
            "This trip has not ended yet. Save it after its end time so the whole route is kept.",
        )
        return
    route = await _async_derive_route(hass, connection, message)
    if route is None:
        return
    name, entity_id, start, end = _trip_values(message)
    store = _loaded_store(hass, connection, message)
    if store is None:
        return
    try:
        trip = await store.async_create(
            name,
            entity_id,
            start,
            end,
            route,
        )
    except DuplicateTripNameError:
        connection.send_error(
            message["id"], "duplicate_name", "A trip with this name already exists."
        )
        return
    except RouteArchiveError:
        LOGGER.exception("Unable to archive a new Travel Map route")
        connection.send_error(
            message["id"],
            "archive_failed",
            "The route could not be stored, so the trip was not saved; check the Home Assistant logs.",
        )
        return
    connection.send_result(message["id"], trip.as_dict())


@websocket_api.websocket_command(
    {
        vol.Required("type"): "travel_map/get_trip",
        vol.Required("trip_id"): str,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def websocket_get_trip(
    hass: HomeAssistant, connection: ActiveConnection, message: dict[str, Any]
) -> None:
    """Return a saved trip with its archived route."""
    store = _loaded_store(hass, connection, message)
    if store is None:
        return
    trip = await store.async_get(message["trip_id"])
    if trip is None:
        connection.send_error(message["id"], "not_found", "Trip not found")
        return
    try:
        route = await async_get_trip_route(hass, store, trip)
    except HistoryPurgedError:
        connection.send_error(
            message["id"],
            "route_unavailable",
            "This trip's route was purged from Recorder before it was saved.",
        )
        return
    except Exception:
        LOGGER.exception("Unable to read the route for trip %s", trip.id)
        connection.send_error(
            message["id"],
            "route_error",
            "The trip's route could not be read; check the Home Assistant logs.",
        )
        return
    # Reading the route may have just archived it and updated the metadata.
    trip = await store.async_get(trip.id) or trip
    connection.send_result(
        message["id"],
        {"trip": trip.as_dict(), "route": await _async_route_payload(hass, route)},
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "travel_map/delete_trip",
        vol.Required("trip_id"): str,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def websocket_delete_trip(
    hass: HomeAssistant, connection: ActiveConnection, message: dict[str, Any]
) -> None:
    """Delete a saved trip and its archived route."""
    store = _loaded_store(hass, connection, message)
    if store is None:
        return
    deleted = await store.async_delete(message["trip_id"])
    if not deleted:
        connection.send_error(message["id"], "not_found", "Trip not found")
        return
    connection.send_result(message["id"], {"deleted": True})


@callback
def async_register_commands(hass: HomeAssistant) -> None:
    """Register the panel's WebSocket command surface."""
    for command in (
        websocket_list_trips,
        websocket_get_config,
        websocket_preview_trip,
        websocket_save_trip,
        websocket_get_trip,
        websocket_delete_trip,
    ):
        websocket_api.async_register_command(hass, command)
