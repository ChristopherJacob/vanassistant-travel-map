"""VanAssistant Travel Map integration."""

from datetime import datetime, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.start import async_at_started

from .archive import async_archive_saved_trips
from .const import (
    DATA_COMMANDS_REGISTERED,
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
from .trip_store import TripStore
from .views import async_register_view
from .websocket import async_register_commands


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Travel Map from a config entry."""
    store = TripStore(hass)
    await store.async_load()
    data = hass.data.setdefault(DOMAIN, {})
    data[DATA_STORE] = store
    if not data.get(DATA_COMMANDS_REGISTERED, False):
        async_register_commands(hass)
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
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload the visible integration surface."""
    async_unregister_frontend(hass)
    hass.data[DOMAIN].pop(DATA_STORE, None)
    return True
