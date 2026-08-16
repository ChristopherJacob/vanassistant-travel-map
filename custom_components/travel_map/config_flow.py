"""UI configuration for Travel Map."""

from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResult

from .const import CONF_ROUTE_ENTITY_ID, DEFAULT_ROUTE_ENTITY_ID, DOMAIN


class TravelMapConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Configure one Travel Map instance."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Create the single config entry."""
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        errors: dict[str, str] = {}
        if user_input is not None:
            entity_id = str(user_input.get(CONF_ROUTE_ENTITY_ID, "")).strip()
            if "." not in entity_id:
                errors[CONF_ROUTE_ENTITY_ID] = "invalid_entity"
            else:
                return self.async_create_entry(
                    title="Travel Map",
                    data={CONF_ROUTE_ENTITY_ID: entity_id.lower()},
                )
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_ROUTE_ENTITY_ID,
                    default=DEFAULT_ROUTE_ENTITY_ID,
                ): str
            }
        )
        return self.async_show_form(
            step_id="user", data_schema=schema, errors=errors
        )
