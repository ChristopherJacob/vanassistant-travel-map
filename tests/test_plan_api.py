"""The planner through Home Assistant's own doors: WebSocket and entities."""

import re
from datetime import timedelta
from unittest.mock import AsyncMock, Mock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, mock_component
from pytest_homeassistant_custom_component.test_util.aiohttp import mock_aiohttp_client

from custom_components.travel_map.const import DOMAIN

ASK = {
    "from": "Seattle, WA",
    "to": "Janesville, WI",
    "leave": "2027-01-04T08:00",
    "longest": 700,
}


@pytest.fixture(name="no_panel", autouse=True)
def no_panel_fixture():
    """The panel needs Home Assistant's own web files, which tests don't have."""
    with (
        patch("custom_components.travel_map.async_register_frontend", new=AsyncMock()),
        patch("custom_components.travel_map.async_unregister_frontend", new=Mock()),
        patch("custom_components.travel_map.async_register_static", new=AsyncMock()),
    ):
        yield


@pytest.fixture(name="entry")
async def entry_fixture(
    recorder_mock, hass, enable_custom_integrations
) -> MockConfigEntry:
    """Set the whole integration up."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"route_entity_id": "zone.home"},
        options={"weather": False},
    )
    entry.add_to_hass(hass)
    mock_component(hass, "frontend")
    mock_component(hass, "panel_custom")
    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(hass, "http", {})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def _ask(client, kind: str, **fields):
    await client.send_json_auto_id({"type": f"{DOMAIN}/plan/{kind}", **fields})
    while True:
        answer = await client.receive_json()
        if answer["type"] == "result":
            return answer


async def test_plan_fills_the_calendar_and_the_list(
    entry, hass, hass_ws_client, freezer
) -> None:
    """Saving a trip shows it everywhere Home Assistant looks."""
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": f"{DOMAIN}/plan/subscribe"})
    assert (await client.receive_json())["success"]
    first = (await client.receive_json())["event"]
    assert first["plan"] is None
    assert first["can_change"] is True
    assert first["anywhere"] is False

    saved = (await _ask(client, "save", **ASK))["result"]
    nights = len(saved["nights"])
    events = await hass.services.async_call(
        "calendar",
        "get_events",
        {
            "entity_id": "calendar.van_trips",
            "start_date_time": "2027-01-01T00:00:00Z",
            "end_date_time": "2027-02-01T00:00:00Z",
        },
        blocking=True,
        return_response=True,
    )
    assert len(events["calendar.van_trips"]["events"]) == 2 * nights + 1
    items = await hass.services.async_call(
        "todo",
        "get_items",
        {"entity_id": "todo.trip_prep"},
        blocking=True,
        return_response=True,
    )
    assert len(items["todo.trip_prep"]["items"]) == nights + 1
    await hass.services.async_call(
        "todo",
        "add_item",
        {"entity_id": "todo.trip_prep", "item": "Dog food", "due_date": "2027-01-03"},
        blocking=True,
    )
    await hass.services.async_call(
        "todo",
        "update_item",
        {"entity_id": "todo.trip_prep", "item": "Dog food", "status": "completed"},
        blocking=True,
    )
    assert hass.states.get("todo.trip_prep").state == str(nights + 1)


async def test_errors_are_plain(entry, hass, hass_ws_client) -> None:
    """Bad input gets a code and a sentence, never a stack trace."""
    client = await hass_ws_client(hass)
    for kind, fields, code in (
        ("save", {**ASK, "to": "Atlantis"}, "unknown_place"),
        ("save", {**ASK, "leave": "soon"}, "bad_date"),
        ("save", {**ASK, "to": "Seattle, WA"}, "same_place"),
        ("save", {**ASK, "longest": 5000}, "invalid_format"),
        ("set_night", {"index": 0, "stay": "x"}, "no_plan"),
        ("reach", {"miles": 400}, "no_plan"),
        ("send_to_phone", {}, "no_plan"),
    ):
        answer = await _ask(client, kind, **fields)
        assert answer["success"] is False
        assert answer["error"]["code"] == code


async def test_a_reader_can_look_but_not_change(
    entry, hass, hass_ws_client, hass_read_only_access_token
) -> None:
    """The shared tablet shows the trip, and the settings decide who edits."""
    client = await hass_ws_client(hass, hass_read_only_access_token)
    assert (await _ask(client, "preview", **ASK))["success"]
    answer = await _ask(client, "save", **ASK)
    assert answer["error"]["code"] == "not_allowed"
    hass.config_entries.async_update_entry(
        entry, options={"weather": False, "anyone_can_plan": True}
    )
    await hass.async_block_till_done()
    assert (await _ask(client, "save", **ASK))["success"]


async def test_a_reload_keeps_the_plan(entry, hass, hass_ws_client) -> None:
    """Changing a setting reloads the integration, not the trip."""
    client = await hass_ws_client(hass)
    saved = (await _ask(client, "save", **ASK))["result"]
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    options = (await _ask(client, "night_options", index=0))["result"]
    assert any(s["id"] == saved["nights"][0]["id"] for s in options["near"])


async def test_settings_page(entry, hass) -> None:
    """Half a position is refused, and a full page is saved."""
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    page = {
        "latitude_entity": "sensor.a",
        "tank_gallons": 24.5,
        "mpg": 15,
        "weather": False,
        "anyone_can_plan": True,
    }
    flow = await hass.config_entries.options.async_configure(flow["flow_id"], page)
    assert flow["errors"] == {"base": "need_both"}
    flow = await hass.config_entries.options.async_configure(
        flow["flow_id"], {**page, "longitude_entity": "sensor.b"}
    )
    assert flow["type"] == "create_entry"
    await hass.async_block_till_done()
    assert entry.options["longitude_entity"] == "sensor.b"


async def test_snow_on_the_way_is_shown(
    recorder_mock, hass, enable_custom_integrations, hass_ws_client
) -> None:
    """A forecast is read, kept with its age, and only asks about towns."""
    now = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    base = "https://api.weather.gov"
    periods = [
        {
            "startTime": (now + timedelta(hours=h)).isoformat(),
            "endTime": (now + timedelta(hours=h + 1)).isoformat(),
            "temperature": 20 + h % 5,
            "temperatureUnit": "F",
            "probabilityOfPrecipitation": {"value": 80},
            "shortForecast": "Heavy Snow",
        }
        for h in range(156)
    ]
    with mock_aiohttp_client() as web:
        web.get(
            re.compile(rf"{base}/points/.*"),
            json={"properties": {"forecastHourly": f"{base}/gridpoints/X/1,1/hourly"}},
        )
        web.get(
            f"{base}/gridpoints/X/1,1/hourly", json={"properties": {"periods": periods}}
        )
        entry = MockConfigEntry(domain=DOMAIN, data={"route_entity_id": "zone.home"})
        entry.add_to_hass(hass)
        mock_component(hass, "frontend")
        mock_component(hass, "panel_custom")
        assert await async_setup_component(hass, "http", {})
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        client = await hass_ws_client(hass)
        leave = (now + timedelta(hours=3)).isoformat()
        assert (await _ask(client, "save", **{**ASK, "leave": leave}))["success"]
        await hass.async_block_till_done(wait_background_tasks=True)
        await client.send_json_auto_id({"type": f"{DOMAIN}/plan/subscribe"})
        assert (await client.receive_json())["success"]
        event = (await client.receive_json())["event"]
    names = {w["name"] for w in event["weather"]}
    assert "Snoqualmie Pass, WA" in names
    assert all(w["snow"] and w["low"] <= 24 for w in event["weather"])
    assert all(w["fetched"] for w in event["weather"])


async def test_an_open_page_survives_a_reload(entry, hass, hass_ws_client) -> None:
    """Changing a setting must not leave the wall tablet frozen."""
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": f"{DOMAIN}/plan/subscribe"})
    assert (await client.receive_json())["success"]
    assert (await client.receive_json())["event"]["plan"] is None
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert (await client.receive_json())["event"]["plan"] is None
    other = await hass_ws_client(hass)
    assert (await _ask(other, "save", **ASK))["success"]
    while True:
        event = (await client.receive_json())["event"]
        if event["plan"]:
            break
    assert event["plan"]["to"]["name"] == "Janesville, WI"
