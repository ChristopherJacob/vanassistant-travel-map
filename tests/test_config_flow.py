"""Tests for UI setup."""

from homeassistant.data_entry_flow import FlowResultType

from custom_components.travel_map.config_flow import TravelMapConfigFlow


async def test_user_flow_creates_single_route_entity_entry(
    hass,
) -> None:
    """The integration can be configured entirely from the HA UI."""
    flow = TravelMapConfigFlow()
    flow.hass = hass
    flow.context = {"source": "user"}
    result = await flow.async_step_user({"route_entity_id": "zone.home"})

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Travel Map"
    assert result["data"] == {"route_entity_id": "zone.home"}
