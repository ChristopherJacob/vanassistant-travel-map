"""Tests for the Home Assistant frontend registration boundary."""

from unittest.mock import create_autospec, patch

from homeassistant.components import panel_custom

from custom_components.travel_map.const import (
    PANEL_ELEMENT_NAME,
    PANEL_URL_PATH,
    STATIC_URL,
)
from custom_components.travel_map.frontend import async_register_frontend


async def test_panel_registration_uses_supported_home_assistant_signature(hass) -> None:
    """The panel is registered using arguments accepted by Home Assistant."""
    register_panel = create_autospec(panel_custom.async_register_panel)

    with patch(
        "custom_components.travel_map.frontend.panel_custom.async_register_panel",
        register_panel,
    ):
        await async_register_frontend(hass)

    register_panel.assert_awaited_once_with(
        hass,
        frontend_url_path=PANEL_URL_PATH,
        webcomponent_name=PANEL_ELEMENT_NAME,
        sidebar_title="Travel Map",
        sidebar_icon="mdi:map-marker-path",
        module_url=f"{STATIC_URL}/travel-map-panel.js?v=0.2.1",
        require_admin=True,
        config_panel_domain="travel_map",
    )
