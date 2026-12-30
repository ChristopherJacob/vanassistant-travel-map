"""Tests for the trip arithmetic. No Home Assistant and no network."""

from datetime import date, datetime, timedelta
from itertools import pairwise
from zoneinfo import ZoneInfo

import pytest

from custom_components.travel_map import plan_text, planner
from custom_components.travel_map.planner import (
    Endpoint,
    Line,
    PlanError,
    Prefs,
    Vehicle,
    build_plan,
)

from .conftest import SAMPLE_ROADS

EAST = Endpoint("Janesville, WI", 42.68, -89.02)
WEST = Endpoint("Seattle, WA", 47.59, -122.32)
OUT = datetime(2027, 3, 1, 9, tzinfo=ZoneInfo("America/Chicago"))
BACK = datetime(2027, 3, 1, 8, tzinfo=ZoneInfo("America/Los_Angeles"))


@pytest.fixture(name="corridor", scope="module")
def corridor_fixture() -> planner.Corridor:
    """Made-up places along a real interstate."""
    return planner.load_corridors(SAMPLE_ROADS)["sample"]


def _town(corridor, name: str) -> dict:
    return next(t for t in corridor.towns if t["name"] == name)


@pytest.mark.parametrize(
    ("one", "two", "routed"),
    [
        ("Sioux Falls, SD", "Rapid City, SD", 337),
        ("Rapid City, SD", "Billings, MT", 371),
        ("Missoula, MT", "Spokane, WA", 197),
    ],
)
def test_exit_miles_match_routed_miles(corridor, one, two, routed) -> None:
    """Exit numbers alone stay within 2% of a routing service."""
    miles = abs(_town(corridor, one)["mile"] - _town(corridor, two)["mile"])
    assert miles == pytest.approx(routed, rel=0.02)


def test_corridor_file_is_consistent(corridor) -> None:
    """Every item sits inside the corridor, and ids are unique."""
    ids = [stay["id"] for stay in corridor.stays]
    assert len(ids) == len(set(ids))
    for group in (corridor.towns, corridor.stations, corridor.stays):
        assert all(-1 <= item["mile"] <= corridor.total + 1 for item in group)
        assert all(ZoneInfo(item["tz"]) for item in group)


@pytest.mark.parametrize("first", [planner.FIRST_HOTEL, planner.FIRST_HOOKUP])
@pytest.mark.parametrize("longest", [500, 600, 700, 800, 900])
@pytest.mark.parametrize(
    ("start", "end", "leave"), [(EAST, WEST, OUT), (WEST, EAST, BACK)]
)
def test_every_plan_keeps_its_rules(
    corridor, start, end, leave, longest, first
) -> None:
    """Days, nights and fuel hold in both directions at every pace."""
    vehicle = Vehicle()
    plan = build_plan(
        Line(corridor, start, end), leave, prefs=Prefs(longest, first), vehicle=vehicle
    )
    assert sum(d["miles"] for d in plan["days"]) == pytest.approx(plan["miles"], abs=1)
    assert all(d["miles"] <= longest + 0.1 for d in plan["days"])
    assert not any(d["late"] or d["over"] for d in plan["days"])
    assert plan["fuel"]["gap_after"] is None
    marks = [0, *(s["at"] for s in plan["fuel"]["stops"]), plan["miles"]]
    legs = [b - a for a, b in pairwise(marks)]
    assert max(legs) <= vehicle.full_miles * 0.75 + 0.5
    for night in plan["nights"]:
        last = max(m for m in marks if m <= night["at"])
        assert vehicle.full_miles - (night["at"] - last) >= vehicle.full_miles / 3 - 0.5
    days = [d["date"] for d in plan["days"]]
    assert days == sorted(set(days))


def test_preferred_kind_wins_and_the_other_fills_in(corridor) -> None:
    """Hotels first still uses a campground where no hotel fits."""
    hotels = build_plan(Line(corridor, EAST, WEST), OUT, prefs=Prefs(800, "hotel"))
    hookups = build_plan(Line(corridor, EAST, WEST), OUT, prefs=Prefs(800, "hookup"))
    assert {n["kind"] for n in hotels["nights"]} == {"hotel"}
    assert "hotel" not in {n["kind"] for n in hookups["nights"]}


def test_weight_limits_never_hide_a_hotel(corridor) -> None:
    """Every listed hotel is offered with its limit, whatever it is."""
    line = Line(corridor, EAST, WEST)
    shown = {s["id"] for s in planner.stays_on(line, 12) if s["kind"] == "hotel"}
    assert shown == {s["id"] for s in corridor.stays if s["kind"] == "hotel"}
    assert any((s.get("pet_limit_lb") or 999) <= 30 for s in corridor.stays)


def test_closed_campgrounds_are_left_out_in_winter(corridor) -> None:
    """A seasonal campground shows only in its open months."""
    line = Line(corridor, EAST, WEST)
    seasonal = {s["id"] for s in corridor.stays if s.get("months")}
    assert seasonal
    assert not seasonal & {s["id"] for s in planner.stays_on(line, 1)}
    assert seasonal <= {s["id"] for s in planner.stays_on(line, 6)}


def test_eastbound_days_pay_for_lost_hours(corridor) -> None:
    """Arrival times use each town's own clock."""
    plan = build_plan(Line(corridor, WEST, EAST), BACK, prefs=Prefs(800))
    first = plan["days"][0]
    leave, arrive = (datetime.fromisoformat(first[k]) for k in ("leave", "arrive"))
    assert leave.utcoffset() != arrive.utcoffset()
    assert (arrive - leave).total_seconds() / 3600 == pytest.approx(
        first["hours"], abs=0.02
    )


def test_arizona_keeps_standard_time_in_summer() -> None:
    """Arizona matches California in July and Denver in January."""
    zone = "America/Phoenix"
    summer = datetime(2027, 7, 1, 12, tzinfo=ZoneInfo("America/Los_Angeles"))
    winter = datetime(2027, 1, 1, 12, tzinfo=ZoneInfo("America/Los_Angeles"))
    assert planner.local(summer, zone).hour == 12
    assert planner.local(winter, zone).hour == 13


def test_a_missed_date_suggests_a_longer_day(corridor) -> None:
    """The page can say what would make the date work."""
    plan = build_plan(
        Line(corridor, EAST, WEST), OUT, arrive_by=date(2027, 3, 4), prefs=Prefs(500)
    )
    fit = plan["fit"]
    assert fit["days_late"] > 0
    better = build_plan(
        Line(corridor, EAST, WEST),
        OUT,
        arrive_by=date(2027, 3, 4),
        prefs=Prefs(fit["suggest_longest"]),
    )
    assert better["fit"]["days_late"] <= 0


def test_a_fuel_gap_is_named_not_hidden(corridor) -> None:
    """A thirsty van gets the place after which nothing is in reach."""
    plan = build_plan(Line(corridor, EAST, WEST), OUT, vehicle=Vehicle(mpg=8))
    gaps, stops = plan["fuel"]["gaps"], plan["fuel"]["stops"]
    assert gaps
    assert plan["fuel"]["gap_after"] == gaps[0]["at"]
    assert plan["fuel"]["gap_near"] == gaps[0]["from"]
    # The rest of the drive still gets its stops, one where each gap ends.
    marks = {stop["at"] for stop in stops}
    assert all(
        any(abs(gap["at"] + gap["miles"] - m) < 0.2 for m in marks) for gap in gaps[:-1]
    )
    assert [s["at"] for s in stops] == sorted(marks)


def test_an_almost_empty_tank_is_a_gap_from_here(corridor) -> None:
    """Live fuel below the reserve asks for fuel now."""
    line = Line(corridor, EAST, WEST)
    fuel = planner.plan_fuel(line, Vehicle(), start=900.0, range_miles=60.0)
    assert fuel.gap_after == 900.0


def test_pulling_in_at_a_station_is_not_a_gap(corridor) -> None:
    """The last half mile before the pump used to look like running dry."""
    line = Line(corridor, WEST, EAST)
    vehicle = Vehicle()
    for station in line.on(corridor.stations):
        for offset in (-0.4, 0.0, 0.4):
            fuel = planner.plan_fuel(
                line,
                vehicle,
                start=station["at"] + offset,
                range_miles=vehicle.full_miles / 4 + 1,
            )
            assert fuel.gap_after is None
            assert fuel.stops[0]["at"] - station["at"] == pytest.approx(0, abs=0.5)


def test_a_gap_still_names_the_next_pump(corridor) -> None:
    """Below the reserve, the closest station is worth more than a rule."""
    line = Line(corridor, WEST, EAST)
    pump = next(s for s in line.on(corridor.stations) if s["town"] == "Billings, MT")
    here = pump["at"] - 41
    live = planner.progress(
        line,
        [],
        Vehicle(),
        Prefs(),
        here=here,
        now=BACK,
        range_miles=70.0,
    )
    assert live["fuel_gap_after"] == pytest.approx(here, abs=0.1)
    assert live["closest_fuel"]["town"] == "Billings, MT"
    assert live["closest_fuel"]["in_range"] is True


def test_places_beside_the_interstate_get_an_approach(corridor) -> None:
    """Miles count from the driveway, and a far-off place is refused."""
    beside = Endpoint("Beside", 42.3, -88.8)
    line = Line(corridor, beside, WEST)
    assert 15 < line.approach < 60
    here, away = line.locate(beside.latitude, beside.longitude)
    assert (here, away) == (0.0, 0.0)
    with pytest.raises(PlanError, match="miles from") as error:
        Line(corridor, Endpoint("Miami", 25.8, -80.2), WEST)
    assert error.value.code == "off_corridor"


def test_the_usual_roads_are_optional(tmp_path) -> None:
    """Most people have no such file, and that is fine."""
    assert planner.load_corridors(tmp_path / "none.json") == {}


def test_same_place_is_refused(corridor) -> None:
    """A trip needs two places."""
    with pytest.raises(PlanError) as error:
        Line(corridor, WEST, WEST)
    assert error.value.code == "same_place"


def test_reach_offers_one_of_each_kind_and_the_next_hotel(corridor) -> None:
    """Eight hundred miles from Mitchell."""
    line = Line(corridor, EAST, WEST)
    here = line.at(_town(corridor, "Mitchell, SD")["mile"])
    leave = datetime(2026, 12, 19, 8, tzinfo=ZoneInfo("America/Chicago"))
    out = planner.reach(
        line,
        planner.stays_on(line, 12),
        Prefs(800),
        here=here,
        miles=800,
        leave=leave,
    )
    assert [o["kind"] for o in out["options"]] == ["hotel", "campground", "travel_stop"]
    assert out["options"][2]["town"] == "Bozeman, MT"
    assert out["ahead"]["town"] == "Butte, MT"
    assert out["home_stretch"] is False


def test_pinned_nights_are_kept_and_unknown_ones_refused(corridor) -> None:
    """A person's own choice wins over the evenest split."""
    plan = build_plan(
        Line(corridor, EAST, WEST),
        OUT,
        nights=["Buffalo, WY", "La Crosse, WI", "Spokane, WA"],
    )
    assert [n["town"] for n in plan["nights"]] == [
        "La Crosse, WI",
        "Buffalo, WY",
        "Spokane, WA",
    ]
    assert plan["days"][1]["over"] is True
    with pytest.raises(PlanError) as error:
        build_plan(Line(corridor, EAST, WEST), OUT, nights=["Nowhere, XX"])
    assert error.value.code == "unknown_night"


def test_a_naive_leaving_time_is_refused(corridor) -> None:
    """A time without a zone would shift silently."""
    with pytest.raises(PlanError):
        build_plan(Line(corridor, EAST, WEST), datetime(2027, 3, 1, 9))  # noqa: DTZ001


def test_phone_message_holds_the_whole_trip(corridor) -> None:
    """The text works without the van."""
    plan = build_plan(Line(corridor, EAST, WEST), OUT, prefs=Prefs(800))
    text = plan_text.message(plan)
    for night in plan["nights"]:
        assert plan_text.stay_name(night) in text
    for stop in plan["fuel"]["stops"]:
        assert plan_text.stop_name(stop) in text
    assert text.count("https://maps.apple.com/directions?") == len(plan["days"])


def test_a_very_late_night_still_leaves_time_to_sleep() -> None:
    """Eight o'clock is the rule, unless that means three hours of sleep."""
    tz = "America/Denver"
    for hour, start in ((21, 8), (1, 9), (5, 13), (9, 8)):
        arrive = datetime(2027, 1, 5, hour, tzinfo=ZoneInfo(tz))
        assert planner.next_start(arrive, tz, Prefs()).hour == start


@pytest.mark.parametrize(
    ("leave", "shift"),
    [
        ("2027-03-14T00:00:00-08:00", 1),  # The night the clocks go forward.
        ("2027-11-07T00:00:00-07:00", -1),  # And back.
        ("2027-06-01T00:00:00-07:00", 0),
    ],
)
def test_a_drive_takes_as_long_when_the_clocks_change(corridor, leave, shift) -> None:
    """Hours on the road are real hours, whatever the clock on the wall does."""
    leave = datetime.fromisoformat(leave).astimezone(ZoneInfo("America/Los_Angeles"))
    spokane = Endpoint("Spokane, WA", 47.65, -117.42)
    day = build_plan(Line(corridor, WEST, spokane), leave)["days"][0]
    start, end = (datetime.fromisoformat(day[key]) for key in ("leave", "arrive"))
    assert (end - start).total_seconds() / 3600 == pytest.approx(day["hours"], abs=0.02)
    wall = end.replace(tzinfo=None) - start.replace(tzinfo=None)
    assert wall.total_seconds() / 3600 == pytest.approx(day["hours"] + shift, abs=0.02)


def test_rest_is_eight_real_hours_when_the_clocks_change() -> None:
    """A late arrival that night still gets its sleep."""
    tz = "America/Denver"
    arrive = datetime(2027, 3, 14, 1, tzinfo=ZoneInfo(tz))
    start = planner.next_start(arrive, tz, Prefs())
    assert (start.hour, start.utcoffset()) == (10, timedelta(hours=-6))


def test_leaving_in_the_evening_is_possible(corridor) -> None:
    """Ninety miles after dinner is a trip, not an error."""
    leave = datetime(2027, 3, 1, 21, 30, tzinfo=ZoneInfo("America/Chicago"))
    plan = build_plan(
        Line(
            corridor,
            Endpoint("Mitchell, SD", 43.71, -98.02),
            Endpoint("Sioux Falls, SD", 43.61, -96.77),
        ),
        leave,
    )
    assert plan["nights"] == []
    assert plan["days"][0]["late"] is True
