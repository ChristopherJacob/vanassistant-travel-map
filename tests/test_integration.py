"""Integration-level checks for the administrator command surface."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.travel_map import async_setup_entry, async_unload_entry
from custom_components.travel_map.const import DATA_STORE, DOMAIN
from custom_components.travel_map.history import RouteResult
from custom_components.travel_map.models import RoutePoint, Trip
from custom_components.travel_map.websocket import async_register_commands


async def test_preview_command_returns_a_route(hass, hass_ws_client) -> None:
    """An authenticated administrator can preview a Recorder interval."""
    points = [
        RoutePoint(datetime(2026, 8, 1, 12, tzinfo=UTC), 35.0, -82.0),
        RoutePoint(datetime(2026, 8, 1, 13, tzinfo=UTC), 35.1, -82.1),
    ]
    async_register_commands(hass)
    client = await hass_ws_client(hass)

    with patch(
        "custom_components.travel_map.websocket.async_get_route",
        new=AsyncMock(return_value=RouteResult(points, 0, 14_370.0)),
    ):
        await client.send_json(
            {
                "id": 1,
                "type": "travel_map/preview_trip",
                "name": "Blue Ridge",
                "entity_id": "zone.home",
                "start": "2026-08-01T12:00:00+00:00",
                "end": "2026-08-01T13:00:00+00:00",
            }
        )
        response = await client.receive_json()

    assert response["success"] is True
    assert response["result"]["raw_point_count"] == 2
    assert response["result"]["points"][0]["latitude"] == 35.0


async def test_reload_only_registers_permanent_http_routes_once(hass) -> None:
    """Config-entry reload does not duplicate immutable HTTP registrations."""
    store = SimpleNamespace(
        async_load=AsyncMock(), async_list=AsyncMock(return_value=[])
    )
    commands = Mock()
    view = Mock()
    frontend = AsyncMock()
    static = AsyncMock()
    remove_frontend = Mock()
    plan_commands = Mock()
    planner = SimpleNamespace(async_load=AsyncMock(), async_start=Mock())
    entry = MockConfigEntry(domain=DOMAIN)

    with (
        patch("custom_components.travel_map.TripStore", return_value=store),
        patch("custom_components.travel_map.async_register_commands", commands),
        patch("custom_components.travel_map.async_register_view", view),
        patch(
            "custom_components.travel_map.async_register_plan_commands",
            plan_commands,
        ),
        patch("custom_components.travel_map.PlanManager", return_value=planner),
        patch.object(hass.config_entries, "async_forward_entry_setups", AsyncMock()),
        patch.object(
            hass.config_entries,
            "async_unload_platforms",
            AsyncMock(return_value=True),
        ),
        patch("custom_components.travel_map.async_register_frontend", frontend),
        patch("custom_components.travel_map.async_register_static", static),
        patch(
            "custom_components.travel_map.async_unregister_frontend",
            remove_frontend,
        ),
    ):
        assert await async_setup_entry(hass, entry) is True
        assert await async_unload_entry(hass, entry) is True
        await entry._async_process_on_unload(hass)
        assert await async_setup_entry(hass, entry) is True
        await entry._async_process_on_unload(hass)

    commands.assert_called_once_with(hass)
    view.assert_called_once_with(hass)
    plan_commands.assert_called_once_with(hass)
    assert frontend.await_count == 2
    static.assert_awaited_once_with(hass)


async def test_preview_then_save_flow_persists_trip_metadata(
    hass, hass_ws_client
) -> None:
    """The administrator flow previews Recorder data before saving metadata."""
    start = datetime(2026, 8, 1, 12, tzinfo=UTC)
    end = datetime(2026, 8, 1, 13, tzinfo=UTC)
    points = [
        RoutePoint(start, 35.0, -82.0),
        RoutePoint(end, 35.1, -82.1),
    ]
    trip = Trip(
        id="saved-trip",
        name="Blue Ridge",
        entity_id="zone.home",
        start=start,
        end=end,
        point_count=2,
        distance_meters=14_370.0,
        created_at=end,
    )
    store = SimpleNamespace(async_create=AsyncMock(return_value=trip))
    hass.data[DOMAIN] = {DATA_STORE: store}
    async_register_commands(hass)
    client = await hass_ws_client(hass)
    request = {
        "name": "Blue Ridge",
        "entity_id": "zone.home",
        "start": start.isoformat(),
        "end": end.isoformat(),
    }

    with patch(
        "custom_components.travel_map.websocket.async_get_route",
        new=AsyncMock(return_value=RouteResult(points, 0, 14_370.0)),
    ):
        await client.send_json({"id": 1, "type": "travel_map/preview_trip", **request})
        assert (await client.receive_json())["success"] is True
        await client.send_json({"id": 2, "type": "travel_map/save_trip", **request})
        response = await client.receive_json()

    assert response["success"] is True
    assert response["result"]["id"] == "saved-trip"
    store.async_create.assert_awaited_once()


async def test_non_admin_websocket_cannot_list_trips(
    hass, hass_ws_client, hass_read_only_access_token
) -> None:
    """The hidden panel's command surface independently enforces admin access."""
    async_register_commands(hass)
    client = await hass_ws_client(hass, hass_read_only_access_token)

    await client.send_json({"id": 1, "type": "travel_map/list_trips"})
    response = await client.receive_json()

    assert response["success"] is False
    assert response["error"]["code"] == "unauthorized"
