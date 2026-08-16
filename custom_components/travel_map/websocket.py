"""Administrator-only WebSocket commands for the Travel Map panel."""

from datetime import datetime
from typing import Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.components.websocket_api import ActiveConnection
from homeassistant.core import HomeAssistant, callback

from .const import (
    CONF_ROUTE_ENTITY_ID,
    DATA_STORE,
    DEFAULT_ROUTE_ENTITY_ID,
    DOMAIN,
    MAX_PREVIEW_POINTS,
)
from .history import async_get_route
from .route import simplify_route
from .trip_store import DuplicateTripNameError, TripStore

TRIP_FIELDS = {
    vol.Required("name"): str,
    vol.Required("entity_id"): str,
    vol.Required("start"): str,
    vol.Required("end"): str,
}


def validate_trip_request(message: dict[str, Any]) -> dict[str, str]:
    """Return field-specific errors for user-supplied trip values."""
    errors: dict[str, str] = {}
    if not str(message.get("name", "")).strip():
        errors["name"] = "Trip name is required"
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
    return errors


def _store(hass: HomeAssistant) -> TripStore:
    return hass.data[DOMAIN][DATA_STORE]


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
    connection.send_result(
        message["id"],
        [trip.as_dict() for trip in await _store(hass).async_list()],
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
    route = await async_get_route(hass, entity_id, start, end)
    if len(route.points) < 2:
        connection.send_error(
            message["id"],
            "no_route",
            "No journey with at least two distinct locations was recorded in this period.",
        )
        return None
    return route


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
    rendered = simplify_route(route.points, MAX_PREVIEW_POINTS)
    connection.send_result(
        message["id"],
        {
            "points": [point.as_dict() for point in rendered],
            "raw_point_count": len(route.points),
            "rendered_point_count": len(rendered),
            "skipped_point_count": route.skipped_points,
            "distance_meters": route.distance_meters,
        },
    )


@websocket_api.websocket_command(
    {vol.Required("type"): "travel_map/save_trip", **TRIP_FIELDS}
)
@websocket_api.require_admin
@websocket_api.async_response
async def websocket_save_trip(
    hass: HomeAssistant, connection: ActiveConnection, message: dict[str, Any]
) -> None:
    """Validate and persist a named trip."""
    route = await _async_derive_route(hass, connection, message)
    if route is None:
        return
    name, entity_id, start, end = _trip_values(message)
    try:
        trip = await _store(hass).async_create(
            name,
            entity_id,
            start,
            end,
            len(route.points),
            route.distance_meters,
        )
    except DuplicateTripNameError:
        connection.send_error(
            message["id"], "duplicate_name", "A trip with this name already exists."
        )
        return
    connection.send_result(message["id"], trip.as_dict())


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
    """Delete saved trip metadata."""
    deleted = await _store(hass).async_delete(message["trip_id"])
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
        websocket_delete_trip,
    ):
        websocket_api.async_register_command(hass, command)
