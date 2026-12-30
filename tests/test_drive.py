"""Drive the whole corridor eastbound, minute by minute, with no internet.

The van burns real fuel, stops where the page says, sleeps where the plan says
and loses power once in the middle of a day. Nothing may surprise the driver.
"""

from datetime import datetime, timedelta
from itertools import pairwise

import pytest
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
)

from custom_components.travel_map import planner
from custom_components.travel_map.const import DOMAIN, EVENT_REMINDER
from custom_components.travel_map.plan_manager import PlanManager

OPTIONS = {
    "latitude_entity": "sensor.lat",
    "longitude_entity": "sensor.lon",
    "engine_fuel_entity": "sensor.fuel",
    "engine_on_entity": "binary_sensor.engine",
    "tank_gallons": 24.5,
    "mpg": 15.0,
    "weather": False,
}
STEP = timedelta(minutes=2)
MPH = 66.0
TANK = 24.5


@pytest.mark.parametrize(("true_mpg", "longest"), [(15.0, 800), (13.5, 600)])
async def test_drive_the_whole_way_without_internet(
    hass, freezer, true_mpg, longest
) -> None:
    """From the first mile to the last."""
    freezer.move_to("2027-01-04T07:58:00-08:00")
    entry = MockConfigEntry(domain=DOMAIN, options=OPTIONS)
    entry.add_to_hass(hass)
    events = async_capture_events(hass, EVENT_REMINDER)
    manager = PlanManager(hass, entry)
    await manager.async_load()
    plan = await manager.async_save_plan(
        {
            "from": "Seattle, WA",
            "to": "Janesville, WI",
            "leave": "2027-01-04T08:00:00-08:00",
            "longest": longest,
            "first": "hotel",
        }
    )
    line = manager._line
    gallons, mile, lowest, fills = TANK, 0.0, TANK, []
    cut = False
    drift: list[float] = []

    async def tick(on: bool) -> None:
        lat, lon = line.position(mile)
        if on:
            hass.states.async_set("sensor.lat", lat, force_update=True)
            hass.states.async_set("sensor.lon", lon, force_update=True)
            hass.states.async_set("sensor.fuel", round(gallons / TANK * 100, 1))
        hass.states.async_set("binary_sensor.engine", "on" if on else "off")
        await manager.async_update(dt_util.utcnow())

    for day in plan["days"]:
        start = datetime.fromisoformat(day["leave"])
        freezer.move_to(max(start, dt_util.utcnow()))
        promised = None
        while mile < day["to"] - 0.01:
            stop = manager.live().get("next_fuel")
            step = min(MPH * STEP.total_seconds() / 3600, day["to"] - mile)
            if stop and mile < stop["at"] <= mile + step:
                mile = stop["at"]
                gallons -= 0
                fills.append((mile, stop["town"]))
                freezer.tick(timedelta(minutes=12))
                gallons = TANK
                await tick(True)
                continue
            mile += step
            gallons -= step / true_mpg
            lowest = min(lowest, gallons)
            freezer.tick(STEP)
            await tick(True)
            live = manager.live()
            assert live["phase"] in ("driving", "planned", "done")
            if live["phase"] == "driving":
                assert live["at"] == pytest.approx(mile, abs=1.5)
                assert live["fuel_gap_after"] is None
                assert not live["fuel_tight"]
                if promised is None:
                    promised = datetime.fromisoformat(live["arrive"])
            if not cut and mile > plan["miles"] * 0.45:
                cut = True
                manager = PlanManager(hass, entry)
                await manager.async_load()
                assert manager.live()["at"] == pytest.approx(mile, abs=1.5)
        arrived = dt_util.utcnow()
        if promised is not None:
            drift.append(abs((arrived - promised).total_seconds()) / 3600)
        await tick(False)

    assert cut
    assert manager.live()["phase"] == "done"
    assert lowest >= TANK * 0.25, "the tank went below the reserve"
    assert len(fills) <= len(plan["fuel"]["stops"]) + 2
    assert all(b[0] - a[0] > 30 for a, b in pairwise(fills))
    assert max(drift) < 1.6, "the first arrival time of a day was far off"
    kinds = [event.data["kind"] for event in events]
    assert kinds.count("fuel") == len(fills)
    assert "gap" not in kinds
    assert (
        manager._line.miles == planner.Line(line.corridor, line.start, line.end).miles
    )
