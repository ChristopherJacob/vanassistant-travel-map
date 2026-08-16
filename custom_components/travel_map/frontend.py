"""Register the Travel Map frontend panel."""

from pathlib import Path

from homeassistant.components import frontend, panel_custom
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant

from .const import PANEL_ELEMENT_NAME, PANEL_URL_PATH, STATIC_URL


async def async_register_static(hass: HomeAssistant) -> None:
    """Register immutable frontend assets once per Home Assistant process."""
    assets = Path(__file__).parent / "frontend"
    await hass.http.async_register_static_paths(
        [StaticPathConfig(STATIC_URL, str(assets), True)]
    )


async def async_register_frontend(hass: HomeAssistant) -> None:
    """Register an administrator-only sidebar panel."""
    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=PANEL_URL_PATH,
        webcomponent_name=PANEL_ELEMENT_NAME,
        sidebar_title="Travel Map",
        sidebar_icon="mdi:map-marker-path",
        module_url=f"{STATIC_URL}/travel-map-panel.js?v=0.1.0",
        require_admin=True,
        config_panel_domain="travel_map",
        handle_safe_area=True,
    )


def async_unregister_frontend(hass: HomeAssistant) -> None:
    """Remove the panel during config-entry unload."""
    frontend.async_remove_panel(hass, PANEL_URL_PATH)
