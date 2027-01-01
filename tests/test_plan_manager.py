import copy

"""Tests for the active trip: following the van, reminders and power loss."""

from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
    async_mock_service,
)

from custom_components.travel_map import planner
from custom_components.travel_map.const import DOMAIN, EVENT_REMINDER, PLAN_STORE_KEY
from custom_components.travel_map.plan_manager import PlanManager
from custom_components.travel_map.planner import PlanError

OPTIONS = {
    "latitude_entity": "sensor.gps_latitude",
    "longitude_entity": "sensor.gps_longitude",
    "engine_fuel_entity": "sensor.engine_fuel",
    "engine_on_entity": "binary_sensor.engine",
    "fuel_entity": "sensor.cloud_fuel",
    "tank_gallons": 24.5,
    "mpg": 15.0,
    "notify_service": "mobile_app_phone",
    "weather": False,
}
ASK = {
    "from": "Seattle, WA",
    "to": "Janesville, WI",
    "leave": "2027-01-04T08:00:00-08:00",
    "arrive_by": "2027-01-08",
    "longest": 700,
    "first": "hotel",
}


async def _manager(hass, **options) -> PlanManager:
    entry = MockConfigEntry(domain=DOMAIN, options={**OPTIONS, **options})
    entry.add_to_hass(hass)
    manager = PlanManager(hass, entry)
    await manager.async_load()
    return manager


def _at(hass, manager: PlanManager, mile: float) -> None:
    lat, lon = manager._line.position(mile)
    hass.states.async_set("sensor.gps_latitude", lat, force_update=True)
    hass.states.async_set("sensor.gps_longitude", lon, force_update=True)


def _engine(hass, percent: float, on: bool = True) -> None:
    hass.states.async_set("sensor.engine_fuel", percent)
    hass.states.async_set("binary_sensor.engine", "on" if on else "off")


async def _drive(hass, freezer, manager, when: datetime, mile: float) -> None:
    freezer.move_to(when)
    _at(hass, manager, mile)
    await manager.async_update(dt_util.utcnow())


async def test_a_trip_starts_and_ends_by_itself(hass, freezer) -> None:
    """Position alone moves a trip from planned to driving to done."""
    freezer.move_to("2027-01-03T12:00:00-08:00")
    manager = await _manager(hass)
    plan = await manager.async_save_plan(ASK)
    leave = datetime.fromisoformat(plan["leave"])
    await _drive(hass, freezer, manager, leave - timedelta(hours=20), 0)
    assert manager.live()["phase"] == "planned"
    await _drive(hass, freezer, manager, leave + timedelta(hours=1), 60)
    live = manager.live()
    assert live["phase"] == "driving"
    assert live["at"] == pytest.approx(60, abs=3)
    assert live["tonight"]["id"] == plan["nights"][0]["id"]
    await _drive(hass, freezer, manager, leave + timedelta(days=4), plan["miles"] - 1)
    assert manager.live()["phase"] == "done"


async def test_the_plan_survives_a_power_cut(hass, hass_storage, freezer) -> None:
    """A new process carries on from the file alone, with the sensors asleep."""
    freezer.move_to("2027-01-04T09:00:00-08:00")
    manager = await _manager(hass)
    await manager.async_save_plan(ASK)
    _engine(hass, 60)
    await _drive(hass, freezer, manager, dt_util.utcnow() + timedelta(hours=2), 180)
    before = manager.live()
    assert hass_storage[PLAN_STORE_KEY]["data"]["plan"]["started"]

    for name in ("gps_latitude", "gps_longitude", "engine_fuel"):
        hass.states.async_set(f"sensor.{name}", "unavailable")
    hass.states.async_set("binary_sensor.engine", "unavailable")
    # A restart gives the home zone a new time, wherever it was left.
    hass.states.async_set("zone.home", "0", {"latitude": 40.0, "longitude": -100.0})
    again = PlanManager(hass, manager.entry)
    await again.async_load()
    await again.async_update(dt_util.utcnow())
    after = again.live()
    assert after["phase"] == "driving"
    assert after["at"] == before["at"]
    assert after["range_miles"] == before["range_miles"]
    assert after["next_fuel"] == before["next_fuel"]


async def test_a_broken_file_does_not_stop_home_assistant(hass, hass_storage) -> None:
    """A plan that can't be read is put aside, and saved places stay."""
    hass_storage[PLAN_STORE_KEY] = {
        "version": 1,
        "key": PLAN_STORE_KEY,
        "data": {
            "plan": {"corridor": "gone"},
            "places": {"a": {"name": "Cabin", "lat": 35.0, "lon": -100.0}},
        },
    }
    manager = await _manager(hass)
    assert manager.data["plan"] is None
    assert manager.data["places"]["a"]["name"] == "Cabin"


@pytest.mark.parametrize("text", [None, "{", "[]", '{"id": "x"}'])
async def test_a_missing_or_broken_roads_file_is_left_out(
    hass, tmp_path, monkeypatch, text
) -> None:
    """The planner starts either way, and says what a trip then needs."""
    roads = tmp_path / "roads.json"
    if text is not None:
        roads.write_text(text)
    monkeypatch.setattr(
        "custom_components.travel_map.plan_manager.ROADS_FILE", str(roads)
    )
    manager = await _manager(hass)
    assert manager.corridors == {}
    assert manager.data["plan"] is None
    with pytest.raises(PlanError) as error:
        await manager.async_save_plan(ASK)
    assert error.value.code == "no_key"


async def test_engine_fuel_counts_only_while_the_engine_is_awake(hass, freezer) -> None:
    """The engine computer keeps its last number when the key is off."""
    freezer.move_to("2027-01-04T09:00:00-08:00")
    manager = await _manager(hass)
    await manager.async_save_plan(ASK)
    _at(hass, manager, 0)
    _engine(hass, 80)
    await manager.async_update(dt_util.utcnow())
    assert manager.data["fuel"]["source"] == "engine"
    freezer.tick(600)
    _engine(hass, 20, on=False)
    await manager.async_update(dt_util.utcnow())
    assert manager.data["fuel"]["percent"] == 80
    freezer.tick(600)
    hass.states.async_set("sensor.cloud_fuel", "64")
    await manager.async_update(dt_util.utcnow())
    assert manager.data["fuel"]["source"] == "vehicle"
    assert manager.data["fuel"]["percent"] == 64


async def test_filled_up_is_not_undone_by_an_old_reading(hass, freezer) -> None:
    """The car maker's old number comes back after a restart."""
    freezer.move_to("2027-01-04T09:00:00-08:00")
    manager = await _manager(hass)
    await manager.async_save_plan(ASK)
    _at(hass, manager, 0)
    hass.states.async_set("sensor.cloud_fuel", "31")
    await manager.async_update(dt_util.utcnow())
    freezer.tick(300)
    await manager.async_filled_up()
    freezer.tick(300)
    hass.states.async_set("sensor.cloud_fuel", "unknown")
    hass.states.async_set("sensor.cloud_fuel", "31")
    await manager.async_update(dt_util.utcnow())
    assert manager.data["fuel"]["percent"] == 100
    freezer.tick(300)
    hass.states.async_set("sensor.cloud_fuel", "97")
    await manager.async_update(dt_util.utcnow())
    assert manager.data["fuel"]["percent"] == 97


async def test_range_shrinks_while_the_fuel_sensor_sleeps(hass, freezer) -> None:
    """Miles driven since the last reading come off the range."""
    freezer.move_to("2027-01-04T09:00:00-08:00")
    manager = await _manager(hass)
    await manager.async_save_plan(ASK)
    _engine(hass, 100)
    await _drive(hass, freezer, manager, dt_util.utcnow(), 10)
    full = manager.live()["range_miles"]
    _engine(hass, 100, on=False)
    await _drive(hass, freezer, manager, dt_util.utcnow() + timedelta(hours=2), 130)
    assert full - manager.live()["range_miles"] == pytest.approx(120, abs=8)


async def test_reminders_fire_once(hass, freezer) -> None:
    """The evening before, near fuel, and when tonight runs late."""
    freezer.move_to("2027-01-02T12:00:00-08:00")
    calls = async_mock_service(hass, "notify", "mobile_app_phone")
    events = async_capture_events(hass, EVENT_REMINDER)
    manager = await _manager(hass)
    plan = await manager.async_save_plan(ASK)
    leave = datetime.fromisoformat(plan["leave"])
    _engine(hass, 100)
    await _drive(hass, freezer, manager, leave - timedelta(hours=16), 0)
    assert not events
    for minutes in (0, 1, 30):
        await _drive(
            hass,
            freezer,
            manager,
            leave.replace(hour=18) - timedelta(days=1) + timedelta(minutes=minutes),
            0,
        )
    assert [e.data["kind"] for e in events] == ["leave"]
    assert "Leaving tomorrow at 8:00 AM" in calls[0].data["title"]

    await _drive(hass, freezer, manager, leave + timedelta(hours=1), 60)
    _engine(hass, 95)
    await _drive(hass, freezer, manager, leave + timedelta(hours=2), 90)
    stop = manager.live()["next_fuel"]
    _engine(hass, 48)
    await _drive(hass, freezer, manager, leave + timedelta(hours=3), stop["at"] - 25)
    await _drive(
        hass, freezer, manager, leave + timedelta(hours=3, minutes=5), stop["at"] - 20
    )
    fuel = [e.data["message"] for e in events if e.data["kind"] == "fuel"]
    assert len(fuel) == len(set(fuel)) > 0
    assert "Fuel in 25" in events[-1].data["title"]

    await _drive(hass, freezer, manager, leave + timedelta(hours=13), stop["at"] - 10)
    await _drive(
        hass, freezer, manager, leave + timedelta(hours=13, minutes=1), stop["at"] - 9
    )
    assert [e.data["kind"] for e in events].count("late") == 1


async def test_a_reminder_missed_during_a_power_cut_still_comes(hass, freezer) -> None:
    """Back up two hours late, the evening reminder is still useful."""
    freezer.move_to("2027-01-03T12:00:00-08:00")
    events = async_capture_events(hass, EVENT_REMINDER)
    manager = await _manager(hass)
    await manager.async_save_plan(ASK)
    freezer.move_to("2027-01-03T20:00:00-08:00")
    again = PlanManager(hass, manager.entry)
    await again.async_load()
    await again.async_update(dt_util.utcnow())
    await again.async_update(dt_util.utcnow())
    assert len(events) == 1


async def test_a_dead_phone_does_not_stop_the_trip(hass, freezer) -> None:
    """A failing phone service is logged and the rest goes on."""
    freezer.move_to("2027-01-03T19:00:00-08:00")

    async def fail(_call) -> None:
        raise TimeoutError

    hass.services.async_register("notify", "mobile_app_phone", fail)
    events = async_capture_events(hass, EVENT_REMINDER)
    manager = await _manager(hass)
    await manager.async_save_plan(ASK)
    await manager.async_update(dt_util.utcnow())
    assert len(events) == 1
    out = await manager.async_send_to_phone()
    assert out["sent"] is False
    assert "Seattle" in out["text"]


async def test_off_the_route_stops_the_countdown(hass, freezer) -> None:
    """No false miles, and no reminder, from somewhere else entirely."""
    freezer.move_to("2027-01-04T09:00:00-08:00")
    manager = await _manager(hass)
    await manager.async_save_plan(ASK)
    await _drive(hass, freezer, manager, dt_util.utcnow() + timedelta(hours=1), 60)
    freezer.tick(3600)
    hass.states.async_set("sensor.gps_latitude", 36.17)
    hass.states.async_set("sensor.gps_longitude", -115.14)
    await manager.async_update(dt_util.utcnow())
    live = manager.live()
    assert live["off_route_miles"] > 40
    assert "next_fuel" not in live


async def test_swapping_a_night_keeps_ticks_on_the_others(hass, freezer) -> None:
    """The prep list follows the plan without losing what was done."""
    freezer.move_to("2027-01-02T09:00:00-08:00")
    manager = await _manager(hass)
    plan = await manager.async_save_plan(ASK)
    kept = f"auto-night-{plan['nights'][1]['id']}"
    await manager.async_put_prep({"uid": kept, "done": True})
    await manager.async_put_prep({"uid": "mine", "summary": "Dog food"})
    await manager.async_delete_prep(["auto-fill"])
    options = manager.night_options(0)
    other = next(
        s for s in options["near"] + options["elsewhere"] if not s.get("chosen")
    )
    updated = await manager.async_set_night(0, other["id"])
    assert updated["nights"][0]["id"] == other["id"]
    items = {i["uid"]: i for i in manager.data["prep"]}
    assert items[kept]["done"] is True
    assert "mine" in items
    assert "auto-fill" not in items
    assert f"auto-night-{plan['nights'][0]['id']}" not in items
    assert f"auto-night-{other['id']}" in items


async def test_tonight_somewhere_else_replans_the_days_after(hass, freezer) -> None:
    """Stopping short keeps driven days and moves the later nights."""
    freezer.move_to("2027-01-04T08:00:00-08:00")
    manager = await _manager(hass)
    plan = await manager.async_save_plan(ASK)
    first = plan["nights"][0]
    leave = datetime.fromisoformat(plan["days"][1]["leave"])
    await _drive(hass, freezer, manager, leave - timedelta(hours=20), 100)
    await _drive(hass, freezer, manager, leave + timedelta(hours=3), first["at"] + 170)
    out = manager.reach(150)
    assert out["options"]
    pick = out["options"][0]
    was = manager.data["plan"]
    updated = await manager.async_set_tonight(pick["id"])
    assert updated["nights"][0]["id"] == first["id"]
    assert updated["nights"][1]["id"] == pick["id"]
    assert updated["days"][0] == was["days"][0]
    assert updated["days"][1]["from"] == was["days"][1]["from"]
    assert updated["days"][1]["leave"] == was["days"][1]["leave"]
    total = sum(d["miles"] for d in updated["days"])
    assert total == pytest.approx(plan["miles"], abs=2)
    dates = [d["date"] for d in updated["days"]]
    assert dates == sorted(set(dates))
    with pytest.raises(PlanError) as error:
        await manager.async_set_tonight(first["id"])
    assert error.value.code == "night_passed"


async def test_places_and_a_time_without_a_zone(hass, freezer) -> None:
    """A saved place works as an end, on its own wall clock."""
    freezer.move_to("2027-01-02T09:00:00-08:00")
    manager = await _manager(hass)
    with pytest.raises(PlanError):
        await manager.async_save_place("Here", None, None)
    key = await manager.async_save_place("Cabin", 42.3, -88.8)
    assert await manager.async_save_place("cabin", 42.4, -88.8) == key
    plan = await manager.async_preview(
        {
            **ASK,
            "from": key,
            "to": "Seattle, WA",
            "leave": "2027-01-04T08:00",
            "arrive_by": None,
        }
    )
    assert plan["leave"] == "2027-01-04T08:00:00-06:00"
    await manager.async_delete_place(key)
    with pytest.raises(PlanError):
        await manager.async_preview({**ASK, "from": key})


async def test_parked_and_unchanged_writes_nothing(hass, freezer) -> None:
    """The card in the Pi is spared overnight."""
    freezer.move_to("2027-01-04T09:00:00-08:00")
    manager = await _manager(hass)
    await manager.async_save_plan(ASK)
    _at(hass, manager, 0)
    await manager.async_update(dt_util.utcnow())
    with patch.object(manager._store, "async_save", AsyncMock()) as save:
        for _ in range(5):
            freezer.tick(60)
            _at(hass, manager, 0)
            await manager.async_update(dt_util.utcnow())
    save.assert_not_called()


async def _under_way(hass, freezer, mile: float, **options) -> PlanManager:
    """Return a trip that left on time and has come this far on day one or two."""
    freezer.move_to("2027-01-03T12:00:00-08:00")
    manager = await _manager(hass, **options)
    plan = await manager.async_save_plan(ASK)
    leave = datetime.fromisoformat(plan["leave"])
    _engine(hass, 90)
    await _drive(hass, freezer, manager, leave, 0)
    for day in plan["days"]:
        start = datetime.fromisoformat(day["leave"])
        for part in (12, 60, 200, 400, day["miles"]):
            at = min(day["from"] + part, day["to"], mile)
            when = start + timedelta(hours=planner.hours_for(at - day["from"]))
            await _drive(hass, freezer, manager, max(when, dt_util.utcnow()), at)
        if day["to"] >= mile:
            break
    return manager


async def test_a_night_behind_the_van_cannot_be_picked(hass, freezer) -> None:
    """It used to save a plan that broke every page."""
    manager = await _under_way(hass, freezer, 600)
    options = manager.night_options(0)
    assert all(s["at"] > 600 for s in options["near"] + options["elsewhere"])
    with pytest.raises(PlanError) as error:
        await manager.async_set_night(0, "camp-wallace")
    assert error.value.code == "night_passed"
    assert len(manager.data["plan"]["days"]) == len(manager.data["plan"]["nights"]) + 1


async def test_a_plan_that_does_not_add_up_is_put_aside(
    hass, hass_storage, freezer
) -> None:
    """A damaged file must not take the page away for good."""
    manager = await _under_way(hass, freezer, 100)
    hass_storage[PLAN_STORE_KEY]["data"]["plan"]["days"].pop()
    again = PlanManager(hass, manager.entry)
    await again.async_load()
    assert again.data["plan"] is None
    assert again.snapshot()["plan"] is None


async def test_a_broken_page_does_not_hold_up_a_reminder(hass, freezer) -> None:
    """The reminder goes out whatever a listener does."""
    freezer.move_to("2027-01-03T19:00:00-08:00")
    events = async_capture_events(hass, EVENT_REMINDER)
    manager = await _manager(hass)

    def broken() -> None:
        raise RuntimeError

    manager.async_listen(broken)
    await manager.async_save_plan(ASK)
    await manager.async_update(dt_util.utcnow())
    assert len(events) == 1


async def test_leaving_the_evening_before(hass, freezer) -> None:
    """The dates follow, and changing tonight keeps the calendar valid."""
    freezer.move_to("2027-01-02T12:00:00-08:00")
    manager = await _manager(hass)
    plan = copy.deepcopy(await manager.async_save_plan(ASK))
    early = datetime.fromisoformat("2027-01-03T20:30:00-08:00")
    await _drive(hass, freezer, manager, early, 0)
    for minutes in (20, 40, 60, 90, 120):
        await _drive(
            hass, freezer, manager, early + timedelta(minutes=minutes), minutes
        )
    now = manager.data["plan"]
    assert manager.live()["phase"] == "driving"
    assert now["days"][0]["date"] == "2027-01-03"
    assert [n["id"] for n in now["nights"]] == [n["id"] for n in plan["nights"]]
    pick = manager.reach(180)["options"][0]
    updated = await manager.async_set_tonight(pick["id"])
    for day in updated["days"]:
        assert day["leave"] < day["arrive"] or datetime.fromisoformat(
            day["leave"]
        ) < datetime.fromisoformat(day["arrive"])


async def test_leaving_a_day_early_or_late_moves_the_dates(hass, freezer) -> None:
    """No page that says "planned" 600 miles into the drive."""
    for shift in (-24, 26):
        freezer.move_to("2027-01-02T12:00:00-08:00")
        manager = await _manager(hass)
        plan = copy.deepcopy(await manager.async_save_plan(ASK))
        begin = datetime.fromisoformat(plan["leave"]) + timedelta(hours=shift)
        await _drive(hass, freezer, manager, begin, 0)
        for minutes in range(20, 140, 20):
            await _drive(
                hass, freezer, manager, begin + timedelta(minutes=minutes), minutes
            )
        now = manager.data["plan"]
        assert manager.live()["phase"] == "driving"
        assert now["days"][0]["date"] == begin.date().isoformat()
        assert now["fit"]["arrive"] != plan["fit"]["arrive"]
        assert now["leave"] == now["days"][0]["leave"]
        await manager.async_clear_plan()
        for name in ("sensor.gps_latitude", "sensor.gps_longitude"):
            hass.states.async_remove(name)


async def test_an_errand_the_day_before_is_not_the_trip(hass, freezer) -> None:
    """Ten miles along the route and back starts nothing."""
    freezer.move_to("2027-01-02T12:00:00-08:00")
    manager = await _manager(hass)
    plan = await manager.async_save_plan(ASK)
    day_before = datetime.fromisoformat(plan["leave"]) - timedelta(hours=20)
    for minutes, mile in ((0, 0), (15, 12), (60, 12), (80, 0)):
        await _drive(
            hass, freezer, manager, day_before + timedelta(minutes=minutes), mile
        )
        assert manager.live()["phase"] == "planned"


async def test_no_fuel_reading_counts_miles_from_a_full_tank(hass, freezer) -> None:
    """Without a sensor the tank must still run down."""
    manager = await _under_way(
        hass, freezer, 150, engine_fuel_entity="", fuel_entity=""
    )
    live = manager.live()
    assert live["fuel_source"] == "assumed"
    assert live["range_miles"] == pytest.approx(330.75 - 150, abs=8)


async def test_an_old_cloud_number_does_not_replace_the_engine(hass, freezer) -> None:
    """The cloud repeats yesterday's level after losing its connection."""
    freezer.move_to("2027-01-04T07:00:00-08:00")
    hass.states.async_set("sensor.cloud_fuel", "95")
    manager = await _under_way(hass, freezer, 200)
    _engine(hass, 35)
    await _drive(hass, freezer, manager, dt_util.utcnow() + timedelta(minutes=5), 205)
    _engine(hass, 35, on=False)
    freezer.tick(600)
    hass.states.async_set("sensor.cloud_fuel", "unavailable")
    await manager.async_update(dt_util.utcnow())
    freezer.tick(600)
    hass.states.async_set("sensor.cloud_fuel", "95")
    await manager.async_update(dt_util.utcnow())
    assert manager.data["fuel"]["percent"] == 35


async def test_a_stuck_engine_reading_still_uses_up_range(hass, freezer) -> None:
    """Ninety percent for five hundred miles is not ninety percent."""
    manager = await _under_way(hass, freezer, 260)
    assert manager.live()["range_miles"] < 60


async def test_off_the_route_nothing_is_rewritten(hass, freezer) -> None:
    """From off the route there is no mile to plan from."""
    manager = await _under_way(hass, freezer, 500)
    before = manager.data["plan"]["days"]
    freezer.tick(3600)
    hass.states.async_set("sensor.gps_latitude", 33.45)
    hass.states.async_set("sensor.gps_longitude", -110.8)
    await manager.async_update(dt_util.utcnow())
    for change in (
        lambda: manager.async_set_night(1, "camp-buffalo"),
        lambda: manager.async_set_tonight("camp-buffalo"),
    ):
        with pytest.raises(PlanError) as error:
            await change()
        assert error.value.code == "off_route"
    with pytest.raises(PlanError):
        manager.reach(300)
    assert manager.data["plan"]["days"] == before


async def test_changing_the_pace_on_the_road_keeps_driven_days(hass, freezer) -> None:
    """Only what is ahead changes."""
    manager = await _under_way(hass, freezer, 950)
    before = copy.deepcopy(manager.data["plan"])
    after = await manager.async_save_plan({**ASK, "longest": 450})
    assert after["id"] == before["id"]
    assert after["days"][0] == before["days"][0]
    assert after["nights"][0]["id"] == before["nights"][0]["id"]
    assert all(night["at"] > 950 for night in after["nights"][1:])
    assert all(day["miles"] <= 450.5 for day in after["days"][2:])
    assert sum(d["miles"] for d in after["days"]) == pytest.approx(
        after["miles"], abs=2
    )


async def test_the_same_trip_next_month_starts_fresh(hass, freezer) -> None:
    """A new date far ahead is a new trip."""
    manager = await _under_way(hass, freezer, 300)
    after = await manager.async_save_plan({**ASK, "leave": "2027-02-08T08:00:00-08:00"})
    assert after["started"] is None
    assert after["days"][0]["from"] == 0
    assert manager.live()["phase"] == "planned"


async def test_parked_for_the_night_is_not_running_late(hass, freezer) -> None:
    """Tomorrow's arrival counts from tomorrow morning."""
    events = async_capture_events(hass, EVENT_REMINDER)
    manager = await _under_way(hass, freezer, 10)
    plan = manager.data["plan"]
    night = plan["nights"][0]
    arrive = datetime.fromisoformat(plan["days"][0]["arrive"])
    await _drive(hass, freezer, manager, arrive - timedelta(hours=1), night["at"] - 50)
    for minutes in (0, 5, 60, 180):
        await _drive(
            hass, freezer, manager, arrive + timedelta(minutes=minutes), night["at"]
        )
    live = manager.live()
    assert live["tonight"]["id"] == plan["nights"][1]["id"]
    assert live["arrive_late"] is False
    assert live["leaving"] == plan["days"][1]["leave"]
    assert "late" not in [e.data["kind"] for e in events]


async def test_a_slow_clock_does_not_freeze_the_position(hass, freezer) -> None:
    """After a power cut without internet the clock can be hours behind."""
    manager = await _under_way(hass, freezer, 300)
    again = PlanManager(hass, manager.entry)
    await again.async_load()
    await _drive(hass, freezer, again, dt_util.utcnow() - timedelta(hours=6), 400)
    assert again.live()["at"] == pytest.approx(400, abs=2)


async def test_two_screens_cannot_swap_the_wrong_night(hass, freezer) -> None:
    """The second screen is told, and nothing changes."""
    freezer.move_to("2027-01-02T09:00:00-08:00")
    manager = await _manager(hass)
    plan = await manager.async_save_plan(ASK)
    with pytest.raises(PlanError) as error:
        await manager.async_set_night(1, "camp-buffalo", plan["nights"][0]["id"])
    assert error.value.code == "changed"
