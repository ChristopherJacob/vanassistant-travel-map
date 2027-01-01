"""UI configuration for Travel Map."""

from asyncio import timeout
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from . import online
from .const import (
    CONF_ANYONE_CAN_PLAN,
    CONF_ENGINE_FUEL_ENTITY,
    CONF_ENGINE_ON_ENTITY,
    CONF_FORGET_KEY,
    CONF_FUEL_ENTITY,
    CONF_LATITUDE_ENTITY,
    CONF_LONGITUDE_ENTITY,
    CONF_MPG,
    CONF_MPG_ENTITY,
    CONF_NOTIFY_SERVICE,
    CONF_ORS_KEY,
    CONF_ROUTE_ENTITY_ID,
    CONF_TANK_GALLONS,
    CONF_WEATHER,
    DEFAULT_MPG,
    DEFAULT_ROUTE_ENTITY_ID,
    DEFAULT_TANK_GALLONS,
    DOMAIN,
)

SENSOR_FIELDS = (
    CONF_LATITUDE_ENTITY,
    CONF_LONGITUDE_ENTITY,
    CONF_ENGINE_FUEL_ENTITY,
    CONF_FUEL_ENTITY,
    CONF_MPG_ENTITY,
)


class TravelMapConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Configure one Travel Map instance."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        """Offer the trip planner settings."""
        return TripPlannerOptionsFlow()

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
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)


class TripPlannerOptionsFlow(config_entries.OptionsFlow):
    """Tell the trip planner which sensors and phone to use."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Show and save the one page of settings."""
        errors: dict[str, str] = {}
        have = self.config_entry.options.get(CONF_ORS_KEY)
        if user_input is not None:
            # The key never travels back to the page. Empty means no change.
            key = str(user_input.pop(CONF_ORS_KEY, "") or "").strip()
            forget = user_input.pop(CONF_FORGET_KEY, False)
            if bool(user_input.get(CONF_LATITUDE_ENTITY)) != bool(
                user_input.get(CONF_LONGITUDE_ENTITY)
            ):
                errors["base"] = "need_both"
            elif key and not await self._key_works(key):
                errors[CONF_ORS_KEY] = "bad_key"
            else:
                keep = key or (None if forget else have)
                if keep:
                    user_input[CONF_ORS_KEY] = keep
                return self.async_create_entry(data=user_input)
        phones = sorted(
            name
            for name in self.hass.services.async_services().get("notify", {})
            if name.startswith("mobile_app_")
        )
        schema: dict[Any, Any] = {
            vol.Optional(key): EntitySelector(EntitySelectorConfig(domain="sensor"))
            for key in SENSOR_FIELDS
        }
        schema |= {
            vol.Optional(CONF_ENGINE_ON_ENTITY): EntitySelector(
                EntitySelectorConfig(domain="binary_sensor")
            ),
            vol.Required(CONF_TANK_GALLONS, default=DEFAULT_TANK_GALLONS): (
                NumberSelector(
                    NumberSelectorConfig(
                        min=5, max=150, step=0.1, mode=NumberSelectorMode.BOX
                    )
                )
            ),
            vol.Required(CONF_MPG, default=DEFAULT_MPG): NumberSelector(
                NumberSelectorConfig(
                    min=5, max=60, step=0.1, mode=NumberSelectorMode.BOX
                )
            ),
            vol.Optional(CONF_NOTIFY_SERVICE): SelectSelector(
                SelectSelectorConfig(
                    options=phones,
                    custom_value=True,
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Optional(CONF_ORS_KEY): TextSelector(
                TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="off")
            ),
            **(
                {vol.Optional(CONF_FORGET_KEY, default=False): BooleanSelector()}
                if have
                else {}
            ),
            vol.Required(CONF_WEATHER, default=True): BooleanSelector(),
            vol.Required(CONF_ANYONE_CAN_PLAN, default=False): BooleanSelector(),
        }
        shown = {
            key: value
            for key, value in (user_input or self.config_entry.options).items()
            if key != CONF_ORS_KEY
        }
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(vol.Schema(schema), shown),
            errors=errors,
            description_placeholders={
                "account": "account.heigit.org",
                "state": "A key is saved." if have else "No key is saved yet.",
            },
        )

    async def _key_works(self, key: str) -> bool:
        """Try the key once. Without internet it's taken on trust."""
        if len(key) > 2000 or not key.isascii() or not key.isprintable():
            return False
        try:
            service = online.RoadService(async_get_clientsession(self.hass), key)
            async with timeout(12):
                await service.async_search("Moab, Utah")
        except online.OnlineError as error:
            return error.code != "bad_key"
        except OSError:  # Timeouts too.
            return True
        return True
