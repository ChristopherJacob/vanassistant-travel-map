"""VanAssistant Travel Map integration."""

from datetime import datetime, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.start import async_at_started

from .archive import async_archive_saved_trips
from .const import (
    DATA_COMMANDS_REGISTERED,
    DATA_PLANNER,
    DATA_STATIC_REGISTERED,
    DATA_STORE,
    DATA_VIEW_REGISTERED,
    DOMAIN,
)
from .frontend import (
    async_register_frontend,
    async_register_static,
    async_unregister_frontend,
)
from .plan_api import async_register_plan_commands
from .plan_manager import PlanManager
from .trip_store import TripStore
from .views import async_register_view
from .websocket import async_register_commands

PLATFORMS = [Platform.CALENDAR, Platform.TODO]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Travel Map from a config entry."""
    store = TripStore(hass)
    await store.async_load()
    data = hass.data.setdefault(DOMAIN, {})
    data[DATA_STORE] = store
    manager = PlanManager(hass, entry)
    await manager.async_load()
    data[DATA_PLANNER] = manager
    if not data.get(DATA_COMMANDS_REGISTERED, False):
        async_register_commands(hass)
        async_register_plan_commands(hass)
        data[DATA_COMMANDS_REGISTERED] = True
    if not data.get(DATA_VIEW_REGISTERED, False):
        async_register_view(hass)
        data[DATA_VIEW_REGISTERED] = True
    if not data.get(DATA_STATIC_REGISTERED, False):
        await async_register_static(hass)
        data[DATA_STATIC_REGISTERED] = True
    await async_register_frontend(hass)

    @callback
    def archive_saved_trips(_: HomeAssistant | datetime) -> None:
        entry.async_create_background_task(
            hass,
            async_archive_saved_trips(hass, store),
            "travel_map_archive_saved_trips",
        )

    entry.async_on_unload(async_at_started(hass, archive_saved_trips))
    entry.async_on_unload(
        async_track_time_interval(hass, archive_saved_trips, timedelta(days=1))
    )
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    manager.async_start()
    return True


async def _async_reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Apply changed settings."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload the visible integration surface."""
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    async_unregister_frontend(hass)
    hass.data[DOMAIN].pop(DATA_STORE, None)
    if manager := hass.data[DOMAIN].pop(DATA_PLANNER, None):
        manager.closed = True
    return True
