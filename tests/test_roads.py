"""Trips over any road: the atlas, the services and the plan made of them."""

import asyncio
import copy
import json
from datetime import datetime, timedelta
from itertools import pairwise
from zoneinfo import ZoneInfo

import pytest
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, mock_component

from custom_components.travel_map import (
    online,
    plan_manager,
    plan_text,
    planner,
    roads,
)
from custom_components.travel_map.atlas import Atlas
from custom_components.travel_map.const import DOMAIN, PLAN_STORE_KEY
from custom_components.travel_map.plan_manager import PlanManager, _merge
from custom_components.travel_map.planner import Endpoint, PlanError, Prefs, Vehicle

from . import roads_data as data
from .conftest import SAMPLE_ROADS

KEY = "a-secret-key-for-tests"
SEARCH = f"{online.ORS_URL}/pelias/v1/autocomplete"
ROUTE = f"{online.ORS_URL}/openrouteservice/v2/directions/driving-car/geojson"
RUN = "2026-12-12-13-32-53"
OLDER = "2026-12-05-13-32-33"
MOAB = {"name": "Moab, UT", "lat": 38.573, "lon": -109.55}
BANFF = {"name": "Banff, AB", "lat": 51.176, "lon": -115.571}
ASK = {
    "from": MOAB,
    "to": BANFF,
    "leave": "2027-07-05T08:00",
    "longest": 600,
    "first": "hotel",
}


@pytest.fixture(name="atlas", scope="module")
def atlas_fixture() -> Atlas:
    """The atlas that ships with the integration."""
    return Atlas.load()


@pytest.fixture(name="files", scope="module")
def files_fixture(atlas) -> dict[str, bytes]:
    """The list files, as the open data project serves them."""
    return {k: data.geojson(v) for k, v in data.collections(atlas).items()}


@pytest.fixture(name="lists", scope="module")
def lists_fixture(files) -> tuple[list, list]:
    """Stations and hotels the way the store hands them over."""
    stations, hotels = [], []
    for source, body in files.items():
        for feature in json.loads(body)["features"]:
            item = online.read_item(source, feature)
            if item is None:
                continue
            ref, name, lat, lon, city, web, likely = item
            place = {
                "id": f"{source.split('_')[0]}:{ref}",
                "name": name,
                "brand": online.LISTS[source],
                "lat": lat,
                "lon": lon,
                "url": web,
                "city": city,
            }
            if source in online.HOTELS:
                hotels.append({**place, "code": ref, "dogs_likely": likely})
            else:
                stations.append(
                    {
                        **place,
                        "store": ref if source == "loves_us" else "",
                        "diesel": True,
                        "truck_stop": source in online.TRUCK_STOPS,
                    }
                )
    return stations, hotels


def _route(stops, atlas) -> dict:
    points, miles, steps = online.parse_route(json.dumps(data.answer(stops)).encode())
    return roads.read_route(points, miles, steps, atlas)


def _line(stops, atlas, lists) -> roads.RouteLine:
    known = planner.load_corridors(SAMPLE_ROADS)["sample"].stays
    route = roads.Route(_route(stops, atlas), atlas, *lists, known)
    return roads.RouteLine(
        route, Endpoint("Start", *stops[0][:2]), Endpoint("End", *stops[-1][:2])
    )


# --- The atlas --------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "name"),
    [
        ("moab", "Moab, UT"),
        ("Portland ME", "Portland, ME"),
        ("portland, maine", "Portland, ME"),
        ("St George, Utah", "Saint George, UT"),
        ("quebec", "Québec, QC"),
        ("Vancouver Canada", "Vancouver, BC"),
        ("san miguel de allende", "San Miguel de Allende, GTO"),
        ("key west", "Key West, FL"),
        ("halifax ns", "Halifax, NS"),
    ],
)
def test_towns_are_found_without_the_internet(atlas, text, name) -> None:
    """The way people type a town finds it."""
    assert atlas.search(text)[0]["name"] == name


def test_nonsense_finds_nothing(atlas) -> None:
    """No match is an empty list, and odd input is harmless."""
    assert atlas.search("zzqqxx") == []
    assert atlas.search("") == []
    assert atlas.search("%$#@") == []


@pytest.mark.parametrize(
    ("lat", "lon", "state", "tz"),
    [
        (38.57, -109.55, "UT", "America/Denver"),
        (51.17, -115.57, "AB", "America/Edmonton"),
        (29.1, -110.95, "SON", "America/Hermosillo"),
        (32.5, -116.9, "BC", "America/Tijuana"),
        (49.2, -122.8, "BC", "America/Vancouver"),
    ],
)
def test_every_place_has_a_state_and_a_clock(atlas, lat, lon, state, tz) -> None:
    """Borders and time zones hold in all three countries."""
    assert atlas.state_at(lat, lon)[0] == state
    assert atlas.nearest_town(lat, lon)["tz"] == tz


# --- A route ----------------------------------------------------------------


def test_a_line_survives_being_kept(atlas) -> None:
    """Encoding loses less than a few feet."""
    line = [(0.0, 38.5, -109.5), (12.34, 39.12345, -110.54321), (99.9, 51.1, -115.6)]
    back = roads.decode(roads.encode(line))
    assert back == [pytest.approx(point, abs=1e-5) for point in line]


def test_a_route_knows_its_states_roads_and_passes(atlas, lists) -> None:
    """The rough idea of a drive is right."""
    line = _line(data.MOAB_BANFF, atlas, lists)
    assert [s["state"] for s in line.states()] == ["UT", "ID", "MT", "AB"]
    assert line.states()[0]["start"] == 0
    assert line.states()[-1]["end"] == pytest.approx(line.miles, abs=0.1)
    names = [road[0] for road in line.route.data["roads"]]
    assert names[:3] == ["US-191", "US-6", "I-15"]
    assert max(point["feet"] for point in line.route.high_points) == 7500
    assert line.start_tz == "America/Denver"
    assert line.end_tz == "America/Edmonton"
    # Slow roads take longer than the same miles on an interstate.
    assert line.hours(0, 100) > line.hours(200, 300)
    assert line.clock(line.miles) == pytest.approx(
        sum(
            s["duration"]
            for s in data.answer(data.MOAB_BANFF)["features"][0]["properties"][
                "segments"
            ][0]["steps"]
        )
        / 3600
        * planner.STOP_FACTOR,
        rel=0.01,
    )


def test_a_position_finds_its_mile(atlas, lists) -> None:
    """GPS on the road gives the mile, and beside it the distance off."""
    line = _line(data.MOAB_BANFF, atlas, lists)
    for mile in (0.0, 10.0, 333.3, 800.0, line.miles):
        found, away = line.locate(*line.position(mile))
        assert found == pytest.approx(mile, abs=0.3)
        assert away < 0.2
    assert line.locate(40.76, -100.0)[1] > 300
    assert 20 < line.locate(43.5, -111.5)[1] < 40


@pytest.mark.parametrize("stops", [data.MOAB_BANFF, data.MEXICO, data.ACROSS])
@pytest.mark.parametrize("longest", [600, 800])
@pytest.mark.parametrize("first", [planner.FIRST_HOTEL, planner.FIRST_HOOKUP])
def test_plans_on_any_road_keep_their_rules(
    atlas, lists, stops, longest, first
) -> None:
    """Days fit, nights exist, and every stretch has fuel or says so."""
    line, van = _line(stops, atlas, lists), Vehicle()
    leave = datetime(2027, 7, 5, 8, tzinfo=ZoneInfo(line.start_tz))
    plan = planner.build_plan(line, leave, prefs=Prefs(longest, first), vehicle=van)
    assert sum(d["miles"] for d in plan["days"]) == pytest.approx(plan["miles"], abs=1)
    assert all(d["miles"] <= longest + 0.1 for d in plan["days"])
    assert not any(d["late"] or d["over"] for d in plan["days"])
    gaps = [(g["at"], g["at"] + g["miles"]) for g in plan["fuel"]["gaps"]]
    marks = [0, *(s["at"] for s in plan["fuel"]["stops"]), plan["miles"]]
    assert marks == sorted(marks)
    for one, two in pairwise(marks):
        named = any(a <= one + 0.2 and two <= b + 0.2 for a, b in gaps)
        assert named or two - one <= van.full_miles * 0.75 + 0.2
    json.dumps(plan)


def test_hotels_far_from_the_checked_list_ask_about_dogs(atlas, lists) -> None:
    """A known rule stays, and an unknown one is never made up."""
    line = _line(data.ACROSS, atlas, lists)
    hotels = [s for s in line.route.stays if s["kind"] == "hotel"]
    known = [s for s in hotels if "pet_limit_lb" in s]
    asked = [s for s in hotels if s.get("dogs") == "ask"]
    assert known
    assert asked
    assert len(known) + len(asked) == len(hotels)
    assert plan_text.pet_rule(asked[0]) == "Call about dogs"
    assert "Dogs to" in " ".join(plan_text.pet_rule(s) for s in known)


def test_campgrounds_close_for_the_winter(atlas, lists) -> None:
    """A season is kept to the day, one through the winter too."""
    line = _line(data.MOAB_BANFF, atlas, lists)
    camps = {s["id"] for s in planner.stays_on(line, 7, 5) if s["kind"] == "campground"}
    winter = {
        s["id"] for s in planner.stays_on(line, 1, 5) if s["kind"] == "campground"
    }
    assert winter < camps
    stay = {"season": ["09-01", "05-30"]}
    assert planner.is_open(stay, 1, 1)
    assert planner.is_open(stay, 9, 1)
    assert not planner.is_open(stay, 7, 1)
    assert planner.is_open({"season": None}, 7, 1)


def test_an_empty_road_can_still_be_split_into_days(atlas) -> None:
    """The far north has no hotels listed. The plan says so and holds."""
    line = _line(data.ACROSS[-4:], atlas, ([], []))
    leave = datetime(2027, 7, 5, 8, tzinfo=ZoneInfo(line.start_tz))
    plan = planner.build_plan(line, leave, prefs=Prefs(300))
    assert len(plan["days"]) >= 2
    assert plan["fuel"]["gaps"][0]["miles"] > 300
    assert "No listed diesel" in plan_text.message(plan)


# --- The services -----------------------------------------------------------


def _find(name: str, layer: str, lat: float, lon: float, **more) -> dict:
    return {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [lon, lat]},
        "properties": {"name": name, "layer": layer, **more},
    }


FOUND = {
    "type": "FeatureCollection",
    "features": [
        _find("Moab", "locality", 38.57, -109.55, region_a="UT", country_a="USA"),
        _find(
            "Moab Valley RV Resort",
            "venue",
            38.6,
            -109.57,
            locality="Moab",
            region_a="UT",
            country_a="USA",
        ),
        {"type": "Feature", "geometry": None, "properties": {}},
    ],
}


async def _manager(hass, key: str | None = KEY, **options) -> PlanManager:
    entry = MockConfigEntry(
        domain=DOMAIN,
        options={
            "latitude_entity": "sensor.gps_latitude",
            "longitude_entity": "sensor.gps_longitude",
            "weather": False,
            **({"openrouteservice_key": key} if key else {}),
            **options,
        },
    )
    entry.add_to_hass(hass)
    manager = PlanManager(hass, entry)
    await manager.async_load()
    return manager


def _serve(mock, files, stops=data.MOAB_BANFF) -> None:
    """Answer like the real services on a good day."""
    mock.post(ROUTE, json=data.answer(stops))
    mock.get(SEARCH, json=FOUND)
    mock.get(
        online.LISTS_URL,
        json=[
            {"run_id": "../../evil", "output_url": "https://example.com"},
            {"run_id": OLDER, "output_url": "https://example.com/o.zip"},
            {"run_id": RUN, "output_url": "https://example.com/n.zip"},
            {"run_id": "2026-12-19-13-33-01"},  # Still running.
        ],
    )
    for name, body in files.items():
        url = online.LISTS_FILE_URL
        if name == "marriott_hotels":
            # A bad week: the newest file is there, but empty.
            mock.get(
                url.format(run=RUN, name=f"{name}.geojson"),
                content=b'{"type":"FeatureCollection","features":[]}',
            )
            mock.get(url.format(run=OLDER, name=f"{name}.geojson"), content=body)
        else:
            mock.get(url.format(run=RUN, name=f"{name}.geojson"), content=body)


async def test_search_joins_towns_and_addresses(hass, aioclient_mock, files) -> None:
    """Saved places, the towns on disk and the service answer as one list."""
    _serve(aioclient_mock, files)
    manager = await _manager(hass)
    await manager.async_save_place("Moab storage", 38.5, -109.5)
    out = await manager.async_search("Moab")
    names = [place["name"] for place in out["results"]]
    assert names[:3] == ["Moab storage", "Moab, UT", "Moab Valley RV Resort"]
    assert names.count("Moab, UT") == 1
    assert out["results"][2]["detail"] == "Moab, UT"
    assert out["problem"] is None
    method, url, _, headers = aioclient_mock.mock_calls[-1]
    assert (method, headers["Authorization"]) == ("GET", KEY)
    assert KEY not in str(url)
    assert url.query["boundary.country"] == "US,CA,MX"
    calls = aioclient_mock.call_count
    await manager.async_search("moab")
    await manager.async_search("mo")
    assert aioclient_mock.call_count == calls  # Remembered, or too short to ask.


async def test_search_works_without_internet_or_key(hass, aioclient_mock) -> None:
    """Towns come from disk whatever happens."""
    aioclient_mock.get(SEARCH, exc=TimeoutError())
    manager = await _manager(hass)
    out = await manager.async_search("Whitehorse")
    assert out["results"][0]["name"] == "Whitehorse, YT"
    assert out["problem"]["code"] == "offline"
    plain = await _manager(hass, key=None)
    out = await plain.async_search("Whitehorse")
    assert out["results"][0]["name"] == "Whitehorse, YT"
    assert out["problem"] is None


async def test_a_trip_anywhere_is_planned_and_kept(
    hass, hass_storage, aioclient_mock, files, freezer
) -> None:
    """From a search to a drive, through a power cut without internet."""
    freezer.move_to("2027-07-03T09:00:00-06:00")
    _serve(aioclient_mock, files)
    manager = await _manager(hass)
    assert manager.lists.due(dt_util.utcnow())
    await manager._async_fetch_lists()
    assert manager.lists.ready
    assert not manager.lists.due(dt_util.utcnow())
    assert len(manager.lists.hotels) > 3000  # From the older, whole file.

    plan = await manager.async_save_plan(ASK)
    assert "route" not in plan
    assert "route" not in manager.snapshot()["plan"]
    assert (plan["way"], plan["ways"]) == ("fastest", False)
    assert plan["leave"] == "2027-07-05T08:00:00-06:00"
    assert plan["nights"][0]["kind"] == "hotel"
    assert plan["fuel"]["stops"][0]["exit"] is None
    options = manager.night_options(0)
    assert options["near"][0]["kind"] == "hotel"
    other = next(s for s in options["near"] if not s["chosen"])
    updated = await manager.async_set_night(0, other["id"])
    assert updated["nights"][0]["id"] == other["id"]

    # The clock and the road reach the drive itself.
    leave = datetime.fromisoformat(plan["leave"])
    for hours, mile in ((-20, 0), (2, 100)):
        freezer.move_to(leave + timedelta(hours=hours))
        lat, lon = manager._line.position(mile)
        hass.states.async_set("sensor.gps_latitude", lat, force_update=True)
        hass.states.async_set("sensor.gps_longitude", lon, force_update=True)
        await manager.async_update(dt_util.utcnow())
    before = manager.live()
    assert before["phase"] == "driving"
    assert before["at"] == pytest.approx(100, abs=1)

    aioclient_mock.clear_requests()  # From here on nothing answers.
    for name in ("latitude", "longitude"):
        hass.states.async_set(f"sensor.gps_{name}", "unavailable")
    again = PlanManager(hass, manager.entry)
    await again.async_load()
    await again.async_update(dt_util.utcnow())
    after = again.live()
    assert after["at"] == before["at"]
    assert after["next_fuel"] == before["next_fuel"]
    assert again.reach(200)["options"]
    # Changing the days ahead needs no internet either.
    ask = {**again.data["plan"]["request"], "longest": 400}
    changed = await again.async_preview(ask)
    assert len(changed["days"]) > len(plan["days"])
    assert hass_storage[PLAN_STORE_KEY]["data"]["plan"]["route"]["line"]
    assert KEY not in json.dumps(hass_storage[PLAN_STORE_KEY])


async def test_other_dates_need_no_second_route(
    hass, aioclient_mock, files, freezer
) -> None:
    """A saved trip can move to another day while offline."""
    freezer.move_to("2027-07-03T09:00:00-06:00")
    _serve(aioclient_mock, files)
    manager = await _manager(hass)
    await manager.async_save_plan(ASK)
    aioclient_mock.clear_requests()
    aioclient_mock.post(ROUTE, exc=TimeoutError())
    plan = await manager.async_preview({**ASK, "leave": "2027-07-09T07:00"})
    assert plan["leave"].startswith("2027-07-09T07:00")
    freezer.move_to("2027-07-20T09:00:00-06:00")  # The copy is old, but it's all.
    again = PlanManager(hass, manager.entry)
    await again.async_load()
    assert (await again.async_preview({**ASK, "leave": "2027-07-25T07:00"}))["days"]
    with pytest.raises(PlanError) as error:
        await again.async_preview({**ASK, "to": {**BANFF, "lat": 52.0}})
    assert error.value.code == "offline"


@pytest.mark.parametrize("name", ["my_stop", "", "stop-", "loves-1234-extra"])
def test_any_id_in_a_persons_own_file_will_do(atlas, lists, name) -> None:
    """How someone names a stop must not break trips on other roads."""
    known = [{"id": name, "kind": "travel_stop", "url": ""}]
    route = roads.Route(_route(data.ACROSS, atlas), atlas, *lists, known)
    assert route.stays


async def test_the_usual_roads_stay_the_first_choice(
    hass, aioclient_mock, files
) -> None:
    """Between places beside a person's usual roads, their own file is used."""
    _serve(aioclient_mock, files, data.ACROSS)
    manager = await _manager(hass)
    ask = {**ASK, "from": "Seattle, WA", "to": "Janesville, WI"}
    plan = await manager.async_preview(ask)
    assert (plan["way"], plan["ways"]) == ("usual", True)
    assert aioclient_mock.call_count == 0
    assert plan["fuel"]["stops"][0]["exit"]
    plan = await manager.async_preview({**ask, "way": "fastest"})
    assert plan["way"] == "fastest"
    offline = await _manager(hass, key=None)
    plan = await offline.async_preview(ask)
    assert (plan["way"], plan["ways"]) == ("usual", False)
    with pytest.raises(PlanError) as error:
        await offline.async_preview(ASK)
    assert error.value.code == "no_key"


async def test_the_van_itself_can_be_the_start(hass, aioclient_mock, files) -> None:
    """A trip from here keeps where here was."""
    _serve(aioclient_mock, files)
    manager = await _manager(hass)
    with pytest.raises(PlanError):
        await manager.async_preview({**ASK, "from": "van"})
    hass.states.async_set("sensor.gps_latitude", 38.6)
    hass.states.async_set("sensor.gps_longitude", -109.6)
    await manager.async_update(dt_util.utcnow())
    plan = await manager.async_preview({**ASK, "from": "van"})
    assert plan["from"]["name"] == "Near Moab, UT"
    assert plan["request"]["from"] == {
        "name": "Near Moab, UT",
        "lat": 38.6,
        "lon": -109.6,
    }


@pytest.mark.parametrize(
    ("status", "error", "code"),
    [
        (401, "Authorization field missing", "bad_key"),
        (403, "Daily quota reached or API key unauthorized", "bad_key"),
        (429, "Rate limit exceeded", "busy"),
        (404, {"code": 2009, "message": "Route could not be found"}, "no_road"),
        (
            404,
            {"code": 2010, "message": "Could not find routable point: coordinate 1"},
            "no_road",
        ),
        (400, {"code": 2004, "message": "Request parameters exceed"}, "too_far"),
        (500, "<html>", "service_error"),
        (503, None, "service_error"),
    ],
)
async def test_problems_come_in_plain_words(
    hass, aioclient_mock, status, error, code
) -> None:
    """Every refusal has its own words, and none repeats the key."""
    aioclient_mock.post(ROUTE, status=status, json={"error": error})
    manager = await _manager(hass)
    with pytest.raises(PlanError) as raised:
        await manager.async_preview(ASK)
    assert raised.value.code == code
    assert KEY not in str(raised.value)
    if isinstance(error, dict) and error["code"] == 2010:
        assert "Banff" in str(raised.value)


@pytest.mark.parametrize("body", [b"", b"[]", b"{}", b'{"features":[]}', b"<html>"])
async def test_a_broken_answer_is_no_road(hass, aioclient_mock, body) -> None:
    """Anything unreadable is an error on the page, not in the log."""
    aioclient_mock.post(ROUTE, content=body)
    manager = await _manager(hass)
    with pytest.raises(PlanError):
        await manager.async_preview(ASK)


# --- The lists --------------------------------------------------------------


async def test_a_bad_list_never_replaces_a_good_one(
    hass, aioclient_mock, files, freezer
) -> None:
    """Half a file, no file or no internet leaves the old list alone."""
    freezer.move_to("2027-01-03T09:00:00-06:00")
    _serve(aioclient_mock, files)
    manager = await _manager(hass)
    await manager._async_fetch_lists()
    stations, hotels = len(manager.lists.stations), len(manager.lists.hotels)
    freezer.move_to("2027-06-03T09:00:00-06:00")
    assert manager.lists.due(dt_util.utcnow())
    aioclient_mock.clear_requests()
    short = {k: v[: len(v) // 4] for k, v in files.items()}
    _serve(aioclient_mock, short)
    await manager._async_fetch_lists()
    assert len(manager.lists.stations) == stations
    assert len(manager.lists.hotels) == hotels
    assert not manager.lists.due(dt_util.utcnow())  # Not at once.
    freezer.move_to("2027-06-13T09:00:00-06:00")  # A week later.
    assert manager.lists.due(dt_util.utcnow())
    aioclient_mock.clear_requests()
    aioclient_mock.get(online.LISTS_URL, exc=TimeoutError())
    await manager._async_fetch_lists()
    again = await _manager(hass)
    assert len(again.lists.stations) == stations


async def test_lists_arrive_after_the_trip(hass, aioclient_mock, files) -> None:
    """A trip planned before the first download gets its fuel stops later."""
    _serve(aioclient_mock, files)
    manager = await _manager(hass)
    plan = await manager._async_plan(ASK)
    assert plan["listed"] is False
    await manager._async_adopt(plan | {"id": "a", "saved": "b", "started": None})
    await hass.async_block_till_done(wait_background_tasks=True)
    assert manager.data["plan"]["fuel"]["stops"]
    assert manager.data["plan"]["listed"] is True
    assert manager.data["plan"]["nights"][0]["kind"] == "hotel"
    assert any("Marriott" in item["summary"] for item in manager.data["prep"])


async def test_a_picked_night_stays_when_the_lists_arrive(
    hass, aioclient_mock, files
) -> None:
    """New lists never undo a choice."""
    _serve(aioclient_mock, files)
    manager = await _manager(hass)
    plan = await manager._async_plan(ASK)
    own = {"id": "a", "saved": "b", "started": None, "picked": True}
    await manager._async_adopt(plan | own)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert manager.data["plan"]["hotels_listed"] is True
    assert [n["id"] for n in manager.data["plan"]["nights"]] == [
        n["id"] for n in plan["nights"]
    ]


async def test_missing_hotels_dont_hide_the_fuel(hass, aioclient_mock, files) -> None:
    """Truck stops count without the hotel list."""
    empty = b'{"type":"FeatureCollection","features":[]}'
    _serve(aioclient_mock, {**files, "marriott_hotels": empty})
    manager = await _manager(hass)
    await manager._async_fetch_lists()
    plan = await manager.async_preview(ASK)
    assert (plan["listed"], plan["hotels_listed"]) == (True, False)
    assert plan["fuel"]["stops"]


async def test_a_stopped_download_keeps_what_came(
    hass, aioclient_mock, files, monkeypatch
) -> None:
    """Each list is kept as it arrives."""
    _serve(aioclient_mock, files)
    manager, real = await _manager(hass), online.async_list

    async def stops(session, name, runs):
        if name == "marriott_hotels":
            raise asyncio.CancelledError
        return await real(session, name, runs)

    monkeypatch.setattr(online, "async_list", stops)
    with pytest.raises(asyncio.CancelledError):
        await manager.lists.async_refresh()
    again = await _manager(hass)
    assert again.lists.stations
    assert again.lists._stale(dt_util.utcnow()) == ["marriott_hotels"]


async def test_taps_share_one_request(hass, aioclient_mock, files) -> None:
    """A road that is on its way isn't asked for twice."""
    _serve(aioclient_mock, files)
    manager = await _manager(hass)
    await asyncio.gather(*(manager.async_preview(ASK) for _ in range(5)))
    assert sum(c[0] == "POST" for c in aioclient_mock.mock_calls) == 1
    assert not manager._fetching


async def test_nothing_is_saved_after_a_reload(hass, aioclient_mock, files) -> None:
    """A slow save must not write over the next manager's file."""
    _serve(aioclient_mock, files)
    manager = await _manager(hass)
    manager.closed = True
    with pytest.raises(PlanError) as raised:
        await manager.async_save_plan(ASK)
    assert raised.value.code == "restarting"


def test_road_names_carry_no_markup() -> None:
    """Map data is written by anyone, so only a road number gets through."""
    assert roads._road("Main Street, US 191") == "US-191"
    assert roads._road("I 70 East; US 6") == "I-70" or roads._road("US 6") == "US-6"
    assert roads._road("AB-2") == "AB-2"
    assert roads._road("MEX 15D") == "MEX-15D"
    assert roads._road("A 1<img/src=x/onerror=alert(1)>") == ""


def test_the_same_street_in_two_towns_is_two_places() -> None:
    """Only a town is found twice under one name."""
    one = {"name": "123 Main Street", "kind": "address", "lat": 40.7, "lon": -111.9}
    two = {**one, "lat": 40.65}
    town = {"name": "Moab, UT", "kind": "town", "lat": 38.57, "lon": -109.55}
    found = _merge("moab", [], [town], [{**town, "lat": 38.6}, one, two, dict(one)])
    assert [p["lat"] for p in found] == [38.57, 40.7, 40.65]


async def test_the_other_end_puts_near_places_first(
    hass, aioclient_mock, files
) -> None:
    """The service hears the other end of the trip, never where the van is."""
    _serve(aioclient_mock, files)
    manager = await _manager(hass)
    manager.data["position"] = {"lat": 33.5, "lon": -117.1, "time": "x"}
    await manager.async_search("walmart")
    await manager.async_search("walmart", near=MOAB)
    asked = [dict(c[1].query) for c in aioclient_mock.mock_calls if c[0] == "GET"]
    assert "focus.point.lat" not in asked[0]
    assert (asked[1]["focus.point.lat"], asked[1]["focus.point.lon"]) == (
        "38.6",
        "-109.5",
    )


def test_a_season_counts_on_the_night_of_the_visit(atlas, lists) -> None:
    """A campground that closes while the van drives is left out."""
    line = _line(data.MOAB_BANFF, atlas, lists)
    camp = {"season": ["04-15", "10-31"], "at": 900.0}
    assert planner._open_when_there(camp, 10, 28, 600)
    assert not planner._open_when_there(camp, 10, 31, 600)
    assert planner._open_when_there({**camp, "at": 100.0}, 10, 31, 600)
    late = {s["id"] for s in planner.stays_on(line, 10, 31, 400)}
    assert late <= {s["id"] for s in planner.stays_on(line, 10, 31)} | {
        s["id"] for s in planner.stays_on(line, 10, 31, 400) if s["kind"] == "town"
    }


def test_list_entries_are_read_with_care(files) -> None:
    """Shops beside the pumps, gasoline-only stations and far places are out."""
    chevron = json.loads(files["chevron_us"])["features"]
    assert [online.read_item("chevron_us", f) is not None for f in chevron] == [
        True,
        False,
    ]
    good = chevron[0]
    bad = copy.deepcopy(good)
    bad["properties"]["fuel:diesel"] = "no"
    assert online.read_item("chevron_us", bad) is None
    bad = copy.deepcopy(good)
    bad["geometry"]["coordinates"] = [2.35, 48.85]
    assert online.read_item("chevron_us", bad) is None
    bad = copy.deepcopy(good)
    bad["properties"]["website"] = "javascript:alert(1)"
    assert online.read_item("chevron_us", bad)[5] == ""
    assert online.read_item("chevron_us", {"properties": {}}) is None
    hotel = json.loads(files["marriott_hotels"])["features"][0]
    assert "by Marriott" not in online.read_item("marriott_hotels", hotel)[1]


# --- Settings ---------------------------------------------------------------


async def _options(hass, entry, **answers):
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert KEY not in str(result)
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"tank_gallons": 24.5, "mpg": 15.0, **answers}
    )


async def test_the_key_goes_in_and_never_comes_out(
    hass, aioclient_mock, enable_custom_integrations
) -> None:
    """The settings page takes a key, checks it and keeps it to itself."""
    for part in ("frontend", "panel_custom", "recorder"):
        mock_component(hass, part)
    entry = MockConfigEntry(domain=DOMAIN, options={"mpg": 15.0})
    entry.add_to_hass(hass)
    aioclient_mock.get(SEARCH, status=403, json={"error": "no"})
    result = await _options(hass, entry, openrouteservice_key=" wrong ")
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"openrouteservice_key": "bad_key"}
    aioclient_mock.clear_requests()
    aioclient_mock.get(SEARCH, json=FOUND)
    result = await _options(hass, entry, openrouteservice_key=f" {KEY} ")
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["openrouteservice_key"] == KEY
    await _options(hass, entry)  # An empty field changes nothing.
    assert entry.options["openrouteservice_key"] == KEY
    await _options(hass, entry, forget_openrouteservice_key=True)
    assert "openrouteservice_key" not in entry.options
    aioclient_mock.clear_requests()
    aioclient_mock.get(SEARCH, exc=TimeoutError())
    await _options(hass, entry, openrouteservice_key=KEY)  # Offline: on trust.
    assert entry.options["openrouteservice_key"] == KEY


async def test_no_network_at_all_still_finds_towns(hass, monkeypatch) -> None:
    """With every interface down, even opening a session fails."""
    manager = await _manager(hass)

    def broken(_hass):
        raise OSError(19, "No such device")

    monkeypatch.setattr(plan_manager, "async_get_clientsession", broken)
    out = await manager.async_search("moab")
    assert out["results"][0]["name"] == "Moab, UT"
    assert out["problem"]["code"] == "offline"
    with pytest.raises(PlanError) as raised:
        await manager.async_preview(ASK)
    assert raised.value.code == "offline"


def test_a_shop_beats_a_town_that_only_starts_like_it() -> None:
    """Seen for real: Walmart Center, FL came before the store down the road."""
    town = {"name": "Walmart Center, FL", "kind": "town", "lat": 28.5, "lon": -82.6}
    shop = {"name": "Walmart Supercenter", "kind": "venue", "lat": 39.1, "lon": -108.6}
    assert _merge("walmart", [], [town], [shop])[0]["name"] == "Walmart Supercenter"
    assert _merge("walmart", [], [], [town, shop])[0]["name"] == "Walmart Supercenter"
    moab = {"name": "Moab, UT", "kind": "town", "lat": 38.57, "lon": -109.55}
    for words in ("mo", "moab", "moab utah"):
        assert _merge(words, [], [moab], [shop])[0] == moab


def test_a_town_with_two_state_codes_is_one_town() -> None:
    """The service writes GUA where the file has GTO."""
    ours = {"name": "San Miguel de Allende, GTO", "kind": "town"}
    ours |= {"lat": 20.915, "lon": -100.744}
    theirs = {**ours, "name": "San Miguel de Allende, GUA", "lat": 20.914}
    far = {**ours, "name": "San Miguel de Allende, DUR", "lat": 24.986}
    found = _merge("san miguel de allende", [], [ours], [theirs, far])
    assert [p["name"][-3:] for p in found] == ["GTO", "DUR"]
