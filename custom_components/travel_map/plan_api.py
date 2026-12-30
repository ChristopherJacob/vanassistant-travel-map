"""WebSocket commands for the Trip page.

Anyone signed in may read the plan, because the page hangs on a shared tablet.
Changing it takes an administrator, unless the settings let everyone.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import datetime
from functools import wraps
from typing import Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.components.websocket_api import ActiveConnection
from homeassistant.core import HomeAssistant, callback

from .const import DATA_PLAN_LISTENERS, DATA_PLANNER, DOMAIN
from .plan_manager import FASTEST, MAX_NAME, USUAL, PlanManager
from .planner import FIRST_HOOKUP, FIRST_HOTEL, PlanError

API_VERSION = 2

TEXT = vol.All(str, vol.Length(min=1, max=MAX_NAME))
STAY = vol.All(str, vol.Length(min=1, max=120))
PLACE = vol.Any(
    TEXT,
    vol.Schema(
        {
            vol.Required("name"): TEXT,
            vol.Required("lat"): vol.All(vol.Coerce(float), vol.Range(-90, 90)),
            vol.Required("lon"): vol.All(vol.Coerce(float), vol.Range(-180, 180)),
        }
    ),
)
REQUEST = {
    vol.Required("from"): PLACE,
    vol.Required("to"): PLACE,
    vol.Required("leave"): vol.All(str, vol.Length(max=40)),
    vol.Optional("arrive_by"): vol.Any(None, vol.All(str, vol.Length(max=10))),
    vol.Optional("longest"): vol.All(vol.Coerce(float), vol.Range(200, 1000)),
    vol.Optional("first"): vol.In([FIRST_HOTEL, FIRST_HOOKUP]),
    vol.Optional("way"): vol.Any(None, vol.In([USUAL, FASTEST])),
    vol.Optional("nights"): vol.All([STAY], vol.Length(max=14)),
}

Handler = Callable[[PlanManager, dict[str, Any]], Awaitable[Any]]


def _may_change(manager: PlanManager, connection: ActiveConnection) -> bool:
    return connection.user.is_admin or manager.anyone_can_plan


def _command(
    name: str, fields: dict[Any, Any], *, changes: bool
) -> Callable[[Handler], Any]:
    """Turn a handler into a command with the checks they all share."""

    def wrap(handler: Handler) -> Any:
        @websocket_api.websocket_command(
            {vol.Required("type"): f"{DOMAIN}/plan/{name}", **fields}
        )
        @websocket_api.async_response
        @wraps(handler)
        async def run(
            hass: HomeAssistant, connection: ActiveConnection, message: dict[str, Any]
        ) -> None:
            manager = hass.data.get(DOMAIN, {}).get(DATA_PLANNER)
            if manager is None:
                connection.send_error(
                    message["id"], "not_loaded", "Travel Map is not loaded."
                )
                return
            if changes and not _may_change(manager, connection):
                connection.send_error(
                    message["id"],
                    "not_allowed",
                    "Ask an administrator to change the trip.",
                )
                return
            try:
                result = await handler(manager, message)
            except PlanError as error:
                connection.send_error(message["id"], error.code, str(error))
                return
            connection.send_result(message["id"], result)

        return run

    return wrap


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/plan/subscribe"})
@callback
def subscribe(
    hass: HomeAssistant, connection: ActiveConnection, message: dict[str, Any]
) -> None:
    """Send the whole state now and again after every change.

    The page stays subscribed through a reload of the integration, so the
    manager is looked up for every message instead of being kept.
    """
    listeners = hass.data.setdefault(DOMAIN, {}).setdefault(DATA_PLAN_LISTENERS, set())

    @callback
    def send() -> None:
        manager = hass.data[DOMAIN].get(DATA_PLANNER)
        if manager is None:
            return  # Reloading. The state follows when it's back.
        connection.send_event(
            message["id"],
            {
                "api": API_VERSION,
                "can_change": _may_change(manager, connection),
                **manager.snapshot(),
            },
        )

    listeners.add(send)
    connection.subscriptions[message["id"]] = lambda: listeners.discard(send)
    connection.send_result(message["id"])
    send()


@_command("preview", REQUEST, changes=False)
async def preview(manager: PlanManager, message: dict[str, Any]) -> Any:
    """Work a trip out without keeping it."""
    return await manager.async_preview(message)


@_command(
    "search",
    {
        vol.Required("text"): vol.All(str, vol.Length(min=1, max=MAX_NAME)),
        vol.Optional("far", default=True): bool,
        vol.Optional("near"): vol.Any(None, PLACE),
    },
    changes=False,
)
async def search(manager: PlanManager, message: dict[str, Any]) -> Any:
    """Find a place by name."""
    return await manager.async_search(
        message["text"], far=message["far"], near=message.get("near")
    )


@_command("save", REQUEST, changes=True)
async def save(manager: PlanManager, message: dict[str, Any]) -> Any:
    """Make a trip the active one."""
    return await manager.async_save_plan(message)


@_command("clear", {}, changes=True)
async def clear(manager: PlanManager, _: dict[str, Any]) -> Any:
    """Put the active trip away."""
    await manager.async_clear_plan()


@_command("night_options", {vol.Required("index"): int}, changes=False)
async def night_options(manager: PlanManager, message: dict[str, Any]) -> Any:
    """List every place to stay near one night."""
    return manager.night_options(message["index"])


@_command(
    "set_night",
    {
        vol.Required("index"): int,
        vol.Required("stay"): STAY,
        vol.Optional("instead_of"): STAY,
    },
    changes=True,
)
async def set_night(manager: PlanManager, message: dict[str, Any]) -> Any:
    """Swap one night."""
    return await manager.async_set_night(
        message["index"], message["stay"], message.get("instead_of")
    )


@_command(
    "reach",
    {
        vol.Required("miles"): vol.All(vol.Coerce(float), vol.Range(50, 1000)),
        vol.Optional("leave"): vol.All(str, vol.Length(max=40)),
        vol.Optional("first"): vol.In([FIRST_HOTEL, FIRST_HOOKUP]),
    },
    changes=False,
)
async def reach(manager: PlanManager, message: dict[str, Any]) -> Any:
    """Say where tonight could be."""
    leave = None
    if message.get("leave"):
        try:
            leave = datetime.fromisoformat(message["leave"])
        except ValueError as error:
            raise PlanError("bad_date", "Pick a valid time.") from error
        if leave.tzinfo is None:
            raise PlanError("no_offset", "The leaving time needs a time zone.")
    return manager.reach(message["miles"], leave, message.get("first"))


@_command("set_tonight", {vol.Required("stay"): STAY}, changes=True)
async def set_tonight(manager: PlanManager, message: dict[str, Any]) -> Any:
    """Sleep somewhere else tonight."""
    return await manager.async_set_tonight(message["stay"])


@_command("filled_up", {}, changes=True)
async def filled_up(manager: PlanManager, _: dict[str, Any]) -> Any:
    """Set the tank to full."""
    await manager.async_filled_up()


@_command(
    "save_place",
    {
        vol.Required("name"): TEXT,
        vol.Optional("place_id"): TEXT,
        vol.Optional("latitude"): vol.Coerce(float),
        vol.Optional("longitude"): vol.Coerce(float),
    },
    changes=True,
)
async def save_place(manager: PlanManager, message: dict[str, Any]) -> Any:
    """Save a named place."""
    key = await manager.async_save_place(
        message["name"],
        message.get("latitude"),
        message.get("longitude"),
        message.get("place_id"),
    )
    return {"id": key}


@_command("delete_place", {vol.Required("place_id"): TEXT}, changes=True)
async def delete_place(manager: PlanManager, message: dict[str, Any]) -> Any:
    """Forget a saved place."""
    await manager.async_delete_place(message["place_id"])


@_command("send_to_phone", {}, changes=True)
async def send_to_phone(manager: PlanManager, _: dict[str, Any]) -> Any:
    """Send the plan to the phone."""
    return await manager.async_send_to_phone()


@callback
def async_register_plan_commands(hass: HomeAssistant) -> None:
    """Register every plan command once per Home Assistant process."""
    for command in (
        subscribe,
        preview,
        search,
        save,
        clear,
        night_options,
        set_night,
        reach,
        set_tonight,
        filled_up,
        save_place,
        delete_place,
        send_to_phone,
    ):
        websocket_api.async_register_command(hass, command)
