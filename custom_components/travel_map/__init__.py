"""VanAssistant Travel Map integration."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import DATA_STORE, DOMAIN
from .frontend import async_register_frontend, async_unregister_frontend
from .trip_store import TripStore
from .views import async_register_view
from .websocket import async_register_commands


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Travel Map from a config entry."""
    store = TripStore(hass)
    await store.async_load()
    hass.data.setdefault(DOMAIN, {})[DATA_STORE] = store
    async_register_commands(hass)
    async_register_view(hass)
    await async_register_frontend(hass)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload the visible integration surface."""
    async_unregister_frontend(hass)
    hass.data.pop(DOMAIN, None)
    return True
