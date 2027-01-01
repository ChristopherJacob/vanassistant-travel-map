"""Keep one active trip plan, follow the van along it and remind in time.

Everything here works without the internet. The whole state is one small file,
written atomically, so a power cut in the middle of a drive costs at most the
last minute of position and never the plan.
"""

from __future__ import annotations

import asyncio
import itertools
import logging
import math
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, State, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from . import online, plan_text, plan_weather, planner
from .atlas import COUNTRIES, Atlas, plain
from .const import (
    CONF_ANYONE_CAN_PLAN,
    CONF_ENGINE_FUEL_ENTITY,
    CONF_ENGINE_ON_ENTITY,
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
    DATA_PLAN_LISTENERS,
    DEFAULT_MPG,
    DEFAULT_ROUTE_ENTITY_ID,
    DEFAULT_TANK_GALLONS,
    DOMAIN,
    EVENT_REMINDER,
    MAX_PLACES,
    MAX_PREP_ITEMS,
    PLAN_STORE_KEY,
    PLAN_STORE_VERSION,
    ROADS_FILE,
)
from .places import PlaceLists
from .planner import Endpoint, Line, PlanError, Prefs, Vehicle
from .roads import Route, RouteLine, read_route

LOGGER = logging.getLogger(__name__)

TICK = timedelta(seconds=60)
WEATHER_EVERY = timedelta(hours=3)
WEATHER_RETRY = timedelta(minutes=20)
OFF_ROUTE_MILES = 40.0
FUEL_AHEAD_MILES = 30.0
STARTED_MILES = 8.0
STARTED_EARLY_MILES = 40.0
STARTED_NEAR_HOURS = timedelta(hours=2)
BACK_HOME_MILES = 2.0
OFF_SCHEDULE = timedelta(hours=1)
STANDING_STILL = timedelta(minutes=15)
CLOCK_SLIP = timedelta(minutes=5)
ARRIVED_MILES = 6.0
MOVED_MILES = 0.25
REMIND_WITHIN = timedelta(hours=6)
MAX_NAME = 80
ROUTE_KEEPS = timedelta(days=7)
MAX_ROUTES = 6
MAX_SEARCHES = 100
MAX_NEAR = 14
MAX_FOUND = 8
THE_VAN = "van"
USUAL = "usual"
FASTEST = "fastest"


def _empty() -> dict[str, Any]:
    return {
        "plan": None,
        "places": {},
        "prep": [],
        "dismissed": [],
        "position": None,
        "fuel": None,
        "weather": {},
        "fired": {},
    }


def _time(item: dict[str, Any] | None, now: datetime) -> datetime | None:
    """Return when a reading was taken.

    After a power cut without internet the clock can run behind. A reading from
    the future then says nothing about age, so any new one may replace it.
    """
    if item is None:
        return None
    moment = datetime.fromisoformat(item["time"])
    return None if moment > now + CLOCK_SLIP else moment


def _number(state: State | None) -> float | None:
    if state is None:
        return None
    try:
        value = float(state.state)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def public(plan: dict[str, Any]) -> dict[str, Any]:
    """Return a plan for a page, without the road's long line of points."""
    return {key: value for key, value in plan.items() if key != "route"}


def _bare(place: dict[str, Any]) -> str:
    """Return a place's name to compare by, for a town without its state."""
    name = str(place["name"])
    return plain(name.rpartition(", ")[0] or name if place["kind"] == "town" else name)


def _meant(town: dict[str, Any], words: str) -> bool:
    """Return whether the words are this town's name, whole or still being typed.

    "Walmart" is not a wish for a place called Walmart Center.
    """
    bare = _bare(town)
    return words.startswith(bare) or (
        bare.startswith(words) and bare[len(words)] != " "
    )


def _merge(
    words: str,
    saved: list[dict[str, Any]],
    towns: list[dict[str, Any]],
    found: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Return one list of places, each once, best first.

    A town on disk whose name is being typed goes on top. Otherwise the
    service knows better what an address or the name of a park means.
    """
    first = [town for town in towns if _meant(town, words)][:3]
    rest = [place for place in [*found, *towns] if place not in first]
    # The service, too, puts towns that only start alike before the shops.
    rest.sort(key=lambda place: place["kind"] == "town" and not _meant(place, words))
    out = [*saved, *first, *rest]
    kept: list[dict[str, Any]] = []
    for place in out:
        # A town is one town. The same street or shop name is not one place.
        if any(
            _bare(place) == _bare(other)
            and planner.distance_miles(
                place["lat"], place["lon"], other["lat"], other["lon"]
            )
            < (12 if place["kind"] == other["kind"] == "town" else 0.1)
            for other in kept
        ):
            continue
        kept.append({k: v for k, v in place.items() if k != "short"})
    return kept[:MAX_FOUND]


class PlanManager:
    """The one place that reads and changes the active trip."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.data = _empty()
        self.corridors: dict[str, planner.Corridor] = {}
        self._store = Store[dict[str, Any]](
            hass,
            PLAN_STORE_VERSION,
            PLAN_STORE_KEY,
            private=True,
            atomic_writes=True,
        )
        # Kept outside this object, so an open page survives a reload.
        self._listeners: set[Callable[[], None]] = hass.data.setdefault(
            DOMAIN, {}
        ).setdefault(DATA_PLAN_LISTENERS, set())
        self._moved_at: datetime | None = None
        self._line: Line | None = None
        self.atlas = Atlas(
            {k: [] for k in ("zones", "towns", "borders", "koas", "loves_hookups")}
            | {"updated": ""}
        )
        self.lists = PlaceLists(hass)
        self._routes: dict[tuple[float, ...], dict[str, Any]] = {}
        self._fetching: dict[tuple[float, ...], asyncio.Task[dict[str, Any]]] = {}
        self._searches: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
        self.closed = False  # Set when a reload has put a new manager in charge.
        self._weather_busy = False
        self._weather_next: datetime | None = None

    # --- Life cycle ---------------------------------------------------------

    async def async_load(self) -> None:
        """Read the usual roads, if there are any, and the saved state."""
        roads = Path(self.hass.config.path(ROADS_FILE))
        try:
            self.corridors = await self.hass.async_add_executor_job(
                planner.load_corridors, roads
            )
        except (
            OSError,
            ValueError,
            LookupError,
            TypeError,
            AttributeError,
        ) as error:
            LOGGER.warning("Can't use %s, so it is left out: %r", roads.name, error)
        self.atlas = await self.hass.async_add_executor_job(Atlas.load)
        await self.lists.async_load()
        saved = await self._store.async_load()
        if isinstance(saved, dict):
            self.data = {**_empty(), **saved}
        plan = self.data["plan"]
        if plan is not None:
            try:
                self._line = await self._async_line(plan)
                if len(plan["days"]) != len(plan["nights"]) + 1:
                    raise PlanError("broken", "Days and nights don't match.")
                self.snapshot()
            except (KeyError, TypeError, ValueError, IndexError, PlanError):
                LOGGER.exception("The saved trip can't be read, so it was put aside")
                self.data["plan"] = None
                self._line = None

    @callback
    def async_start(self) -> None:
        """Follow the van once Home Assistant is up."""

        @callback
        def begin(_: HomeAssistant) -> None:
            self.entry.async_on_unload(
                async_track_time_interval(self.hass, self._async_tick, TICK)
            )
            self.hass.async_create_task(self._async_tick(dt_util.utcnow()))

        self.entry.async_on_unload(async_at_started(self.hass, begin))
        self._changed()  # For pages that stayed open through a reload.

    @callback
    def async_listen(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Call a listener after every change."""
        self._listeners.add(listener)
        return lambda: self._listeners.discard(listener)

    @callback
    def _changed(self) -> None:
        for listener in list(self._listeners):
            try:
                listener()
            except Exception:  # One broken page must not hold up a reminder.
                LOGGER.exception("A page or entity could not take the new trip state")

    async def _async_save(self) -> None:
        if self.closed:  # The file belongs to the next manager now.
            raise PlanError(
                "restarting", "Travel Map was restarting. Try that once more."
            )
        await self._store.async_save(self.data)
        self._changed()

    # --- Settings -----------------------------------------------------------

    def _option(self, key: str, default: Any = None) -> Any:
        value = self.entry.options.get(key)
        return default if value in (None, "") else value

    @property
    def anyone_can_plan(self) -> bool:
        """Return whether people who aren't administrators may change the plan."""
        return bool(self._option(CONF_ANYONE_CAN_PLAN, False))

    def vehicle(self) -> Vehicle:
        """Return the tank and mileage the fuel rules use."""
        mpg = float(self._option(CONF_MPG, DEFAULT_MPG))
        entity = self._option(CONF_MPG_ENTITY)
        measured = _number(self.hass.states.get(entity)) if entity else None
        if measured is not None and 8 <= measured <= 40:
            mpg = measured
        return Vehicle(
            tank_gallons=float(self._option(CONF_TANK_GALLONS, DEFAULT_TANK_GALLONS)),
            mpg=mpg,
        )

    # --- What the van knows -------------------------------------------------

    def _read_position(self) -> dict[str, Any] | None:
        """Return the newest position, or the last good one."""
        found = None
        last = self.data["position"]
        lat_id = self._option(CONF_LATITUDE_ENTITY)
        lon_id = self._option(CONF_LONGITUDE_ENTITY)
        if lat_id and lon_id:
            one, two = self.hass.states.get(lat_id), self.hass.states.get(lon_id)
            lat, lon = _number(one), _number(two)
            if one and two and lat is not None and lon is not None:
                found = (lat, lon, min(one.last_reported, two.last_reported))
        # With sensors of its own, the van's last good position beats a tracker:
        # after a restart that one is new by the clock but may be days old.
        if found is None and not (lat_id and lon_id and last):
            tracker = self.hass.states.get(
                self.entry.data.get(CONF_ROUTE_ENTITY_ID, DEFAULT_ROUTE_ENTITY_ID)
            )
            if tracker is not None:
                lat = tracker.attributes.get("latitude")
                lon = tracker.attributes.get("longitude")
                if isinstance(lat, int | float) and isinstance(lon, int | float):
                    found = (float(lat), float(lon), tracker.last_reported)
        if (
            found is None
            or not (-90 <= found[0] <= 90 and -180 <= found[1] <= 180)
            or (abs(found[0]) < 0.01 and abs(found[1]) < 0.01)
        ):
            return last
        seen = _time(last, dt_util.utcnow())
        if last and seen and found[2] <= seen:
            return last
        return {"lat": found[0], "lon": found[1], "time": found[2].isoformat()}

    def _read_fuel(
        self, position: dict[str, Any] | None, now: datetime
    ) -> dict[str, Any] | None:
        """Return the newest fuel level and where the van was at the time.

        The engine's own reading counts only while the engine computer is
        awake, because it keeps its last number when the key is off. The car
        maker's reading is next. Otherwise the last good one stands.
        """
        last = self.data["fuel"]
        where = {
            "lat": position["lat"] if position else None,
            "lon": position["lon"] if position else None,
        }
        fuel_id = self._option(CONF_FUEL_ENTITY)
        state = self.hass.states.get(fuel_id) if fuel_id else None
        cloud = _number(state)
        if cloud is None and last is not None:
            cloud = last.get("vehicle")
        engine_id = self._option(CONF_ENGINE_FUEL_ENTITY)
        on_id = self._option(CONF_ENGINE_ON_ENTITY)
        if engine_id:
            awake = on_id is None or self.hass.states.is_state(on_id, "on")
            level = _number(self.hass.states.get(engine_id)) if awake else None
            if level is not None and 0 < level <= 100:
                if last and last["source"] == "engine" and last["percent"] == level:
                    # The same number again. Miles driven since it first showed
                    # still count, in case the sensor is stuck.
                    return {**last, "vehicle": cloud}
                return {
                    "percent": level,
                    "time": now.isoformat(),
                    "source": "engine",
                    "vehicle": cloud,
                    **where,
                }
        level = _number(state)
        if state is not None and level is not None and 0 <= level <= 100:
            seen = state.last_updated
            before = _time(last, now)
            newer = before is None or seen > before
            # A restart repeats an old number with a new time. It must not undo
            # a "Filled up" or a reading from the engine.
            repeat = last is not None and last.get("vehicle") == level
            if newer and not repeat:
                return {
                    "percent": level,
                    "time": seen.isoformat(),
                    "source": "vehicle",
                    "vehicle": level,
                    **where,
                }
        return last

    def range_miles(
        self, position: dict[str, Any] | None, vehicle: Vehicle
    ) -> float | None:
        """Return the planned miles left in the tank, or None when unknown."""
        fuel = self.data["fuel"]
        if fuel is None:
            return None
        left = vehicle.full_miles * fuel["percent"] / 100
        if position and fuel.get("lat") is not None:
            left -= self._driven(fuel, position)
        return max(0.0, left)

    def _driven(self, one: dict[str, Any], two: dict[str, Any]) -> float:
        straight = planner.distance_miles(
            one["lat"], one["lon"], two["lat"], two["lon"]
        )
        if self._line is not None and straight > 5:
            a, off_a = self._line.locate(one["lat"], one["lon"])
            b, off_b = self._line.locate(two["lat"], two["lon"])
            if max(off_a, off_b) <= OFF_ROUTE_MILES:
                return max(straight, abs(b - a))
        return straight * planner.APPROACH_FACTOR

    # --- Reading the plan ---------------------------------------------------

    def _line_for(self, plan: dict[str, Any]) -> Line:
        """Return a plan's road. For a fetched one this takes a moment."""
        start, end = (
            Endpoint(plan[key]["name"], plan[key]["lat"], plan[key]["lon"])
            for key in ("from", "to")
        )
        if plan.get("route"):
            return self._route_line(plan["route"], start, end)
        return Line(self.corridors[plan["corridor"]], start, end)

    async def _async_line(self, plan: dict[str, Any]) -> Line:
        return await self.hass.async_add_executor_job(self._line_for, plan)

    def _route_line(
        self, route: dict[str, Any], start: Endpoint, end: Endpoint
    ) -> RouteLine:
        known = [stay for c in self.corridors.values() for stay in c.stays]
        lists = self.lists
        return RouteLine(
            Route(route, self.atlas, lists.stations, lists.hotels, known), start, end
        )

    def _prefs(self, plan: dict[str, Any]) -> Prefs:
        ask = plan["request"]
        return Prefs(longest_miles=float(ask["longest"]), first=ask["first"])

    def live(self, now: datetime | None = None) -> dict[str, Any]:
        """Return where the van is on the trip and what is ahead."""
        now = now or dt_util.utcnow()
        plan, line = self.data["plan"], self._line
        position, fuel = self.data["position"], self.data["fuel"]
        vehicle = self.vehicle()
        left = self.range_miles(position, vehicle)
        out: dict[str, Any] = {
            "phase": "none",
            "position_time": position["time"] if position else None,
            "fuel_time": fuel["time"] if fuel else None,
            "fuel_source": fuel["source"] if fuel else None,
            "range_miles": None if left is None else round(left),
            "keep_miles": round(vehicle.full_miles / 4),
        }
        if plan is None or line is None:
            return out
        if plan.get("finished"):
            out["phase"] = "done"
            return out
        out["phase"] = "driving" if plan.get("started") else "planned"
        if position is None:
            return out
        here, away = line.locate(position["lat"], position["lon"])
        out["off_route_miles"] = round(away) if away > OFF_ROUTE_MILES else 0
        if away > OFF_ROUTE_MILES:
            return out
        if not plan.get("started"):
            return out
        # Parked where a day begins, the next one hasn't started. Its arrival
        # counts from when it's due to leave, not from the middle of the night.
        day = plan["days"][self._day_index(plan, here)]
        due = datetime.fromisoformat(day["leave"])
        depart = now
        if here - day["from"] < STARTED_MILES and due > now:
            depart = due
            out["leaving"] = day["leave"]
        out.update(
            planner.progress(
                line,
                self._stays(plan),
                vehicle,
                self._prefs(plan),
                here=here,
                now=depart,
                range_miles=left,
                planned=plan["fuel"]["stops"],
            )
        )
        return out

    @staticmethod
    def _day_index(plan: dict[str, Any], here: float) -> int:
        """Return which driving day a trip mile belongs to."""
        for day in plan["days"]:
            if here < day["to"] - 1:
                return int(day["index"])
        return len(plan["days"]) - 1

    @staticmethod
    def _stays(plan: dict[str, Any]) -> list[dict[str, Any]]:
        return plan["nights"]

    def snapshot(self) -> dict[str, Any]:
        """Return everything a page needs."""
        plan = self.data["plan"]
        now = dt_util.utcnow()
        wanted = (
            {
                place["key"]
                for place in plan_weather.places_to_check(plan)
                if datetime.fromisoformat(place["to"]) > now
            }
            if plan
            else set()
        )
        return {
            "plan": public(plan) if plan else None,
            "live": self.live(),
            "weather": [
                item for key, item in self.data["weather"].items() if key in wanted
            ],
            "places": [
                {"id": key, **place} for key, place in self.data["places"].items()
            ],
            "anywhere": bool(self._option(CONF_ORS_KEY)),
            "lists": {
                "ready": self.lists.ready,
                "hotels": bool(self.lists.hotels),
                "busy": self.lists.busy,
                "fetched": self.lists.fetched,
            },
            "located": self.data["position"] is not None,
            "prep_open": sum(1 for item in self.data["prep"] if not item["done"]),
            "phone": bool(self._option(CONF_NOTIFY_SERVICE)),
        }

    # --- Making and changing a plan -----------------------------------------

    def _endpoint(self, wanted: Any) -> Endpoint:
        """Return a place from the search, a saved one, a town or the van."""
        if isinstance(wanted, dict):
            return Endpoint(
                str(wanted["name"])[:MAX_NAME],
                float(wanted["lat"]),
                float(wanted["lon"]),
            )
        name = str(wanted or "").strip()
        if name == THE_VAN:
            position = self.data["position"]
            if position is None:
                raise PlanError("no_position", "The van's position isn't known yet.")
            town = self.atlas.nearest_town(position["lat"], position["lon"])
            return Endpoint(f"Near {town['name']}", position["lat"], position["lon"])
        place = self.data["places"].get(name)
        if place:
            return Endpoint(place["name"], place["lat"], place["lon"])
        old = self.data["plan"]
        for end in ("from", "to"):  # A saved place that has since been deleted.
            if old and name and old["request"].get(end) == name:
                return Endpoint(old[end]["name"], old[end]["lat"], old[end]["lon"])
        for corridor in self.corridors.values():
            for town in corridor.towns:
                if town["name"].casefold() == name.casefold():
                    return Endpoint(town["name"], town["lat"], town["lon"])
        for town in self.atlas.search(name, 3):
            if plain(town["name"]) == plain(name):
                return Endpoint(town["name"], town["lat"], town["lon"])
        raise PlanError("unknown_place", "Search for the place and pick it.")

    @staticmethod
    def _asked(wanted: Any, place: Endpoint) -> Any:
        """Return an end of a trip the way a request keeps it.

        The van moves on, so a trip from "the van" starts where it was then.
        """
        if isinstance(wanted, dict) or wanted == THE_VAN:
            return {
                "name": place.name,
                "lat": round(place.latitude, 5),
                "lon": round(place.longitude, 5),
            }
        return wanted

    def _usual(self, start: Endpoint, end: Endpoint) -> Line | None:
        """Return the trip on the interstates in the file, if it fits them."""
        for corridor in self.corridors.values():
            try:
                line = Line(corridor, start, end)
            except PlanError as error:
                if error.code == "same_place":
                    raise
                continue
            straight = planner.distance_miles(
                start.latitude, start.longitude, end.latitude, end.longitude
            )
            # Two places beside the same road can still be nearer another way.
            if straight * 0.95 - 1 <= line.miles <= straight * 1.6 + 25:
                return line
        return None

    async def _async_road(
        self, start: Endpoint, end: Endpoint, wanted: str | None
    ) -> tuple[Line, dict[str, Any]]:
        """Return the road for a trip, and what the plan keeps of it."""
        usual = self._usual(start, end)
        if usual is not None and wanted != FASTEST:
            return usual, {"way": USUAL, "ways": bool(self._option(CONF_ORS_KEY))}
        route = await self._async_route(start, end)
        line = await self.hass.async_add_executor_job(
            self._route_line, route, start, end
        )
        return line, {
            "way": FASTEST,
            "ways": usual is not None,
            "route": route,
            "roads": [road[0] for road in route["roads"]],
            "listed": self.lists.ready,
            "hotels_listed": bool(self.lists.hotels),
        }

    async def _async_route(self, start: Endpoint, end: Endpoint) -> dict[str, Any]:
        """Return a road from the service, or the copy a recent plan has."""
        key = tuple(
            round(value, 3)
            for place in (start, end)
            for value in (place.latitude, place.longitude)
        )
        plan = self.data["plan"]
        if key not in self._routes and plan and plan.get("route"):
            ends = [plan["from"], plan["to"]]
            if key == tuple(round(e[k], 3) for e in ends for k in ("lat", "lon")):
                self._routes[key] = plan["route"]
        have = self._routes.get(key)
        now = dt_util.utcnow()
        if have and abs(now - datetime.fromisoformat(have["fetched"])) < ROUTE_KEEPS:
            return have
        # Several taps while a road is on its way share the one request.
        task = self._fetching.get(key)
        if task is None:
            task = self.hass.async_create_task(self._async_fetch_route(key, start, end))
            self._fetching[key] = task
            task.add_done_callback(lambda _: self._fetching.pop(key, None))
        try:
            return await asyncio.shield(task)
        except online.OnlineError:
            if have:  # An older copy beats no plan.
                return have
            raise

    async def _async_fetch_route(
        self, key: tuple[float, ...], start: Endpoint, end: Endpoint
    ) -> dict[str, Any]:
        answer = await self._service().async_route(start, end)
        route = await self.hass.async_add_executor_job(self._read_route, answer["body"])
        route["fetched"] = dt_util.utcnow().isoformat()
        self._routes[key] = route
        while len(self._routes) > MAX_ROUTES:
            self._routes.pop(next(iter(self._routes)))
        return route

    def _read_route(self, body: bytes) -> dict[str, Any]:
        points, miles, steps = online.parse_route(body)
        return read_route(points, miles, steps, self.atlas)

    def _service(self) -> online.RoadService:
        key = self._option(CONF_ORS_KEY)
        if not key:
            raise online.OnlineError(
                "no_key",
                "A trip needs the road service. Its free key goes in Travel Map's "
                "settings.",
            )
        try:
            session = async_get_clientsession(self.hass)
        except OSError as error:  # Without any network, not even this opens.
            raise online.offline() from error
        return online.RoadService(session, str(key))

    async def async_search(
        self, text: str, *, far: bool = True, near: Any = None
    ) -> dict[str, Any]:
        """Return places by name: saved ones, towns on disk, then the service.

        Near is the other end of the trip, which puts places around it first.
        """
        words = plain(text)
        saved = [
            {
                "id": key,
                "name": place["name"],
                "detail": "Saved place",
                "kind": "saved",
                "lat": place["lat"],
                "lon": place["lon"],
            }
            for key, place in self.data["places"].items()
            if words and words in plain(place["name"])
        ]
        towns = [
            {
                "name": town["name"],
                "detail": COUNTRIES[town["country"]],
                "kind": "town",
                "lat": town["lat"],
                "lon": town["lon"],
            }
            for town in await self.hass.async_add_executor_job(self.atlas.search, text)
        ]
        found: list[dict[str, Any]] = []
        problem = None
        if far and len(words) >= 3 and self._option(CONF_ORS_KEY):
            try:
                found = await self._async_find(words, text, near)
            except online.OnlineError as error:
                problem = {"code": error.code, "message": str(error)}
        return {
            "results": _merge(words, saved, towns, found),
            "problem": problem,
        }

    async def _async_find(
        self, words: str, text: str, near: Any
    ) -> list[dict[str, Any]]:
        around = None
        if near:
            try:
                place = self._endpoint(near)
                around = (round(place.latitude, 1), round(place.longitude, 1))
            except PlanError:
                pass
        key = (words, around)
        if key in self._searches:
            return self._searches[key]
        found = await self._service().async_search(text.strip(), around)
        self._searches[key] = found
        while len(self._searches) > MAX_SEARCHES:
            self._searches.pop(next(iter(self._searches)))
        return found

    async def async_preview(self, ask: dict[str, Any]) -> dict[str, Any]:
        """Return a plan for a request without keeping it."""
        return public(await self._async_plan(ask))

    async def _async_plan(self, ask: dict[str, Any]) -> dict[str, Any]:
        """Return a whole plan for a request.

        For the trip that is under way it keeps the days already driven and
        plans only what is ahead.
        """
        try:
            leave = datetime.fromisoformat(str(ask["leave"]))
            by = date.fromisoformat(ask["arrive_by"]) if ask.get("arrive_by") else None
        except ValueError as error:
            raise PlanError("bad_date", "Pick a valid date and time.") from error
        start, end = self._endpoint(ask["from"]), self._endpoint(ask["to"])
        way = ask.get("way")
        request = {
            "from": self._asked(ask["from"], start),
            "to": self._asked(ask["to"], end),
            "leave": leave.isoformat(),
            "arrive_by": by.isoformat() if by else None,
            "longest": float(ask.get("longest") or 600),
            "first": ask.get("first") or planner.FIRST_HOTEL,
            "way": way,
        }
        old, line = self.data["plan"], self._line
        if (
            old is not None
            and line is not None
            and old.get("started")
            and not old.get("finished")
            and all(old["request"][k] == request[k] for k in ("from", "to"))
        ):
            if leave.tzinfo is None:
                leave = leave.replace(tzinfo=dt_util.get_time_zone(line.start_tz))
            if leave < dt_util.utcnow() + timedelta(hours=12):
                return self._replan_ahead(old, line, request, ask.get("nights"))
        line, keeps = await self._async_road(start, end, way)
        if leave.tzinfo is None:
            # A page sends the wall clock of the town the trip starts in.
            leave = leave.replace(tzinfo=dt_util.get_time_zone(line.start_tz))
            request["leave"] = leave.isoformat()
        prefs = Prefs(longest_miles=request["longest"], first=request["first"])

        def build() -> dict[str, Any]:
            return planner.build_plan(
                line,
                leave,
                arrive_by=by,
                prefs=prefs,
                vehicle=vehicle,
                nights=ask.get("nights"),
            )

        vehicle = self.vehicle()
        plan = await self.hass.async_add_executor_job(build)
        if keeps.get("route") and not self.lists.ready:
            self._maybe_fetch_lists()
        return {**plan, **keeps, "request": request}

    def _replan_ahead(
        self,
        old: dict[str, Any],
        line: Line,
        request: dict[str, Any],
        wanted: list[str] | None,
    ) -> dict[str, Any]:
        """Return the trip under way with new wishes for the days ahead."""
        here = self._here_or_stop(old, line)
        now = dt_util.utcnow()
        plan = {**old, "request": {**request, "leave": old["request"]["leave"]}}
        # The road stays the one the van is on.
        plan["request"]["way"] = old["request"].get("way")
        plan["ways"] = False
        prefs, stays = self._prefs(plan), self._all_stays(plan, line)
        behind = [night for night in old["nights"] if night["at"] <= here + 1]
        day = old["days"][self._day_index(old, here)]
        driven = here - day["from"]
        if wanted is not None:
            nights = [
                night
                for night in planner.resolve_nights(line, stays, wanted)
                if night["at"] > here + 1
            ]
        else:
            due = datetime.fromisoformat(day["leave"])
            leave = max(now, due) if driven < STARTED_MILES else now
            chosen = planner.choose_nights(line, stays, prefs, leave, here, driven)
            if chosen is None:
                raise PlanError(
                    "no_nights",
                    "From here, no set of nights keeps every day that short.",
                    longest=prefs.longest_miles,
                )
            nights = chosen
        return self._with_nights(plan, line, [*behind, *nights], now)

    async def async_save_plan(self, ask: dict[str, Any]) -> dict[str, Any]:
        """Make a plan the active one."""
        plan = await self._async_plan(ask)
        old = self.data["plan"]
        same = (
            old is not None
            and not old.get("finished")
            and all(old["request"][k] == plan["request"][k] for k in ("from", "to"))
            and (
                not old.get("started")
                or datetime.fromisoformat(plan["leave"])
                < dt_util.utcnow() + timedelta(hours=12)
            )
        )
        plan["id"] = old["id"] if same and old else uuid4().hex
        plan["saved"] = dt_util.utcnow().isoformat()
        plan["started"] = old.get("started") if same and old else None
        plan["finished"] = None
        plan["picked"] = bool(ask.get("nights"))
        await self._async_adopt(plan, fresh=not same)
        return public(plan)

    async def _async_adopt(self, plan: dict[str, Any], *, fresh: bool = False) -> None:
        old = self.data["plan"]
        if (
            self._line is None
            or old is None
            or any(old[k] != plan[k] for k in ("from", "to", "corridor"))
            or old.get("route") is not plan.get("route")
        ):
            self._line = await self._async_line(plan)
        self.data["plan"] = plan
        if fresh:
            self.data["fired"] = {}
            self.data["dismissed"] = []
            self.data["weather"] = {}
        self._sync_prep(plan)
        self._weather_next = None
        await self._async_save()
        self._maybe_fetch_weather()
        await self._async_use_lists()

    async def async_clear_plan(self) -> None:
        """Put the active plan away, with the prep items it made."""
        self.data["plan"] = None
        self._line = None
        self.data["prep"] = [item for item in self.data["prep"] if not item.get("auto")]
        self.data["fired"] = {}
        self.data["dismissed"] = []
        self.data["weather"] = {}
        await self._async_save()

    def _active(self) -> tuple[dict[str, Any], Line]:
        plan = self.data["plan"]
        if plan is None or self._line is None:
            raise PlanError("no_plan", "There is no trip planned.")
        return plan, self._line

    def _all_stays(self, plan: dict[str, Any], line: Line) -> list[dict[str, Any]]:
        leave = datetime.fromisoformat(plan["leave"])
        stays = planner.stays_on(
            line, leave.month, leave.day, self._prefs(plan).longest_miles
        )
        # A place already in the plan stays pickable when a newer list drops it.
        known = {stay["id"] for stay in stays}
        gone = [night for night in plan["nights"] if night["id"] not in known]
        return sorted([*stays, *gone], key=lambda stay: stay["at"]) if gone else stays

    def night_options(self, index: int) -> dict[str, Any]:
        """Return every place near one night's town, and other towns nearby."""
        plan, line = self._active()
        if not 0 <= index < len(plan["nights"]):
            raise PlanError("unknown_night", "That night isn't in the plan.")
        behind = self._here(plan, line) or 0.0
        if plan["nights"][index]["at"] <= behind + 1:
            raise PlanError("night_passed", "That night is already behind you.")
        stays = [s for s in self._all_stays(plan, line) if s["at"] > behind + 1]
        others = planner.alternatives(line, stays, plan["nights"], index, 200.0)
        here = plan["nights"][index]
        near = [
            {**planner.public_stay(stay), "chosen": stay["id"] == here["id"]}
            for stay in stays
            if abs(stay["at"] - here["at"]) <= 32 and stay["kind"] != "town"
        ]
        order = {"hotel": 0, "campground": 1, "travel_stop": 2}
        near.sort(
            key=lambda s: (
                order[s["kind"]],
                s.get("dogs") == "ask",
                bool(s.get("dogs")) and not s.get("dogs_likely"),
                abs(s["at"] - here["at"]) + 2 * (s.get("off") or 0),
            )
        )
        known = {stay["id"] for stay in near}
        # A big city has a hundred hotels. Show the best few of each kind.
        count: dict[str, int] = {}
        kept = []
        for stay in near:
            count[stay["kind"]] = count.get(stay["kind"], 0) + 1
            if count[stay["kind"]] <= MAX_NEAR or stay["chosen"]:
                kept.append(stay)
        more = len(near) - len(kept)
        near = kept
        return {
            "index": index,
            "near": near,
            "elsewhere": [s for s in others if s["id"] not in known],
            "more": more,
        }

    async def async_set_night(
        self, index: int, stay_id: str, instead_of: str | None = None
    ) -> dict[str, Any]:
        """Swap one night of the plan and work the rest out again."""
        plan, line = self._active()
        if not 0 <= index < len(plan["nights"]):
            raise PlanError("unknown_night", "That night isn't in the plan.")
        if instead_of and plan["nights"][index]["id"] != instead_of:
            raise PlanError(
                "changed", "The plan was changed on another screen. Look again."
            )
        here = self._here_or_stop(plan, line)
        if plan["nights"][index]["at"] <= here + 1:
            raise PlanError("night_passed", "That night is already behind you.")
        ids = [night["id"] for night in plan["nights"]]
        ids[index] = stay_id
        nights = planner.resolve_nights(line, self._all_stays(plan, line), ids)
        self._check_order(line, nights)
        if any(night["id"] == stay_id and night["at"] <= here + 1 for night in nights):
            raise PlanError("night_passed", "That place is already behind you.")
        updated = {**self._with_nights(plan, line, nights), "picked": True}
        await self._async_adopt(updated)
        return public(updated)

    @staticmethod
    def _check_order(line: Line, nights: list[dict[str, Any]]) -> None:
        marks = [0.0, *(night["at"] for night in nights), line.miles]
        if any(b - a < 1 for a, b in itertools.pairwise(marks)):
            raise PlanError("same_place", "Two nights would be in the same place.")

    def _here(self, plan: dict[str, Any], line: Line) -> float | None:
        position = self.data["position"]
        if position is None or not plan.get("started"):
            return None
        here, away = line.locate(position["lat"], position["lon"])
        return here if away <= OFF_ROUTE_MILES else None

    def _here_or_stop(self, plan: dict[str, Any], line: Line) -> float:
        """Return the van's trip mile, 0 before the start.

        A trip under way with the van off the route has no mile to count from.
        Working from the start again would rewrite the days already driven.
        """
        here = self._here(plan, line)
        if here is not None:
            return here
        if plan.get("started"):
            raise PlanError(
                "off_route",
                "The van is off the planned route. Try again when it's back on it.",
            )
        return 0.0

    def _with_nights(
        self,
        plan: dict[str, Any],
        line: Line,
        nights: list[dict[str, Any]],
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Return the plan with other nights, keeping the days already driven."""
        prefs, vehicle = self._prefs(plan), self.vehicle()
        here = self._here(plan, line)
        if here is None:
            days = planner.timeline(
                line, nights, datetime.fromisoformat(plan["leave"]), prefs
            )
        else:
            now = now or dt_util.utcnow()
            done = [d for d in plan["days"] if d["to"] <= here + 1]
            ahead = [night for night in nights if night["at"] > here + 1]
            today = plan["days"][min(len(done), len(plan["days"]) - 1)]
            due = datetime.fromisoformat(today["leave"])
            leave = max(now, due)
            on_the_way = here - today["from"] > STARTED_MILES
            days = done + planner.timeline(
                line, ahead, now if on_the_way else leave, prefs, start=here
            )
            first = days[len(done)]
            if on_the_way:
                # Count the whole day from where it began this morning.
                first["from"] = today["from"]
                first["miles"] = round(first["to"] - today["from"], 1)
                first["hours"] = round(line.hours(first["from"], first["to"]), 2)
                began = today["leave"]
                if due > now:  # Off before the planned hour.
                    began = planner.local(
                        now - timedelta(hours=line.hours(today["from"], here)),
                        line.tz(today["from"]),
                    ).isoformat()
                first["leave"], first["date"] = began, began[:10]
                first["over"] = first["miles"] > prefs.longest_miles + 0.5
            for index, day in enumerate(days):
                day["index"] = index
        fuel = planner.plan_fuel(line, vehicle, nights=[n["at"] for n in nights])
        by = plan["request"]["arrive_by"]
        return {
            **plan,
            "nights": [planner.public_stay(night) for night in nights],
            "days": days,
            "fit": planner.fit(days, date.fromisoformat(by) if by else None),
            "fuel": planner.public_fuel(line, vehicle, fuel),
            "saved": dt_util.utcnow().isoformat(),
        }

    def reach(
        self, miles: float, leave: datetime | None = None, first: str | None = None
    ) -> dict[str, Any]:
        """Return where tonight could be after so many miles from here."""
        plan, line = self._active()
        here = self._here_or_stop(plan, line)
        if not plan.get("started"):
            leave = leave or datetime.fromisoformat(plan["leave"])
        prefs = self._prefs(plan)
        if first:
            prefs = Prefs(longest_miles=prefs.longest_miles, first=first)
        now = leave or dt_util.utcnow()
        return {
            "from_miles": round(here, 1),
            "from_town": line.corridor.nearest_town(line.back(here))["name"],
            "leave": planner.local(now, line.tz(here)).isoformat(),
            **planner.reach(
                line,
                self._all_stays(plan, line),
                prefs,
                here=here,
                miles=miles,
                leave=now,
            ),
        }

    async def async_set_tonight(
        self, stay_id: str, now: datetime | None = None
    ) -> dict[str, Any]:
        """Sleep somewhere else tonight and work the days after it out again."""
        plan, line = self._active()
        now = now or dt_util.utcnow()
        stays, prefs = self._all_stays(plan, line), self._prefs(plan)
        tonight = planner.resolve_nights(line, stays, [stay_id])[0]
        here = self._here_or_stop(plan, line)
        if tonight["at"] <= here + 1:
            raise PlanError("night_passed", "That place is already behind you.")
        behind = [night for night in plan["nights"] if night["at"] <= here + 1]
        arrive = planner.local(
            now + timedelta(hours=line.hours(here, tonight["at"])),
            tonight["tz"],
        )
        morning = planner.next_start(arrive, tonight["tz"], prefs)
        rest = planner.choose_nights(line, stays, prefs, morning, tonight["at"])
        if rest is None:
            raise PlanError(
                "no_nights",
                "From there, no set of nights keeps every day that short.",
                longest=prefs.longest_miles,
            )
        nights = [*behind, tonight, *rest]
        updated = self._with_nights(plan, line, nights, now)
        await self._async_adopt(updated)
        return public(updated)

    async def async_filled_up(self) -> None:
        """Take the person's word that the tank is full."""
        position = self.data["position"]
        fuel_id = self._option(CONF_FUEL_ENTITY)
        self.data["fuel"] = {
            "percent": 100.0,
            "time": dt_util.utcnow().isoformat(),
            "source": "you",
            "vehicle": _number(self.hass.states.get(fuel_id)) if fuel_id else None,
            "lat": position["lat"] if position else None,
            "lon": position["lon"] if position else None,
        }
        await self._async_save()

    async def async_save_place(
        self, name: str, lat: float | None, lon: float | None, key: str | None = None
    ) -> str:
        """Save a named place, at the van's own position when none is given."""
        name = name.strip()[:MAX_NAME]
        if not name:
            raise PlanError("no_name", "Give the place a name.")
        if lat is None or lon is None:
            position = self.data["position"]
            if position is None:
                raise PlanError("no_position", "The van's position isn't known yet.")
            lat, lon = position["lat"], position["lon"]
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise PlanError("bad_position", "Those coordinates aren't valid.")
        places = self.data["places"]
        if key is None:
            key = next(
                (
                    k
                    for k, p in places.items()
                    if p["name"].casefold() == name.casefold()
                ),
                None,
            )
        if key is None or key not in places:
            if len(places) >= MAX_PLACES:
                raise PlanError("too_many", "Delete a saved place first.")
            key = uuid4().hex[:12]
        places[key] = {"name": name, "lat": float(lat), "lon": float(lon)}
        await self._async_save()
        return key

    async def async_delete_place(self, key: str) -> None:
        """Forget a saved place. A plan that uses it keeps working."""
        if self.data["places"].pop(key, None) is not None:
            await self._async_save()

    # --- Prep list ----------------------------------------------------------

    def _wanted_prep(self, plan: dict[str, Any]) -> list[dict[str, Any]]:
        leave = datetime.fromisoformat(plan["leave"])
        eve = (leave.date() - timedelta(days=1)).isoformat()
        items = [
            {
                "uid": "auto-fill",
                "summary": "Fill up before leaving",
                "due": eve,
                "description": "The fuel plan starts from a full tank.",
            }
        ]
        for index, stay in enumerate(plan["nights"]):
            when = plan["days"][index]["arrive"]
            place = plan_text.short(stay["town"])
            if stay["kind"] == "town":
                where = plan_text.place_of(stay["town"])
                summary = f"Find a place to stay {where}"
                if not where.startswith("near "):
                    summary = f"Find a place to stay in {place}"
                note = ""
            else:
                summary = f"Book {plan_text.stay_name(stay)}, {place}"
                note = ". ".join(
                    part
                    for part in (plan_text.pet_rule(stay), str(stay.get("url", "")))
                    if part
                )
            items.append(
                {
                    "uid": f"auto-night-{stay['id']}",
                    "summary": f"{summary}, {plan_text.day(when)}",
                    "due": eve,
                    "description": note,
                }
            )
        return items

    def _sync_prep(self, plan: dict[str, Any]) -> None:
        """Refresh the items a plan makes, keeping ticks and the person's own."""
        have = {item["uid"]: item for item in self.data["prep"]}
        wanted = {
            item["uid"]: item
            for item in self._wanted_prep(plan)
            if item["uid"] not in self.data["dismissed"]
        }
        kept = []
        for item in self.data["prep"]:
            if not item.get("auto"):
                kept.append(item)
            elif item["uid"] in wanted:
                kept.append({**item, **wanted[item["uid"]]})
        kept += [
            {**item, "auto": True, "done": False}
            for uid, item in wanted.items()
            if uid not in have
        ]
        self.data["prep"] = kept[:MAX_PREP_ITEMS]

    async def async_put_prep(self, item: dict[str, Any]) -> None:
        """Add or change one prep item."""
        prep = self.data["prep"]
        for index, old in enumerate(prep):
            if old["uid"] == item["uid"]:
                prep[index] = {**old, **item}
                break
        else:
            if len(prep) >= MAX_PREP_ITEMS:
                raise PlanError("too_many", "The prep list is full.")
            prep.append({"auto": False, "done": False, **item})
        await self._async_save()

    async def async_delete_prep(self, uids: list[str]) -> None:
        """Delete items, and don't bring back ones the plan made."""
        gone = set(uids)
        self.data["dismissed"] += [
            item["uid"]
            for item in self.data["prep"]
            if item.get("auto") and item["uid"] in gone
        ]
        self.data["prep"] = [i for i in self.data["prep"] if i["uid"] not in gone]
        await self._async_save()

    async def async_move_prep(self, uid: str, after: str | None) -> None:
        """Move an item behind another one, or to the top."""
        prep = self.data["prep"]
        item = next((i for i in prep if i["uid"] == uid), None)
        if item is None:
            return
        rest = [i for i in prep if i["uid"] != uid]
        at = next((n + 1 for n, i in enumerate(rest) if i["uid"] == after), 0)
        rest.insert(at, item)
        self.data["prep"] = rest
        await self._async_save()

    # --- Every minute -------------------------------------------------------

    async def _async_tick(self, _: datetime) -> None:
        await self.async_update(dt_util.utcnow())

    async def async_update(self, now: datetime) -> None:
        """Take in new readings, notice progress and send due reminders."""
        before = (self.data["position"], self.data["fuel"])
        position = self._read_position()
        moved = position != before[0] and (
            before[0] is None
            or position is None
            or planner.distance_miles(
                before[0]["lat"], before[0]["lon"], position["lat"], position["lon"]
            )
            >= MOVED_MILES
        )
        self.data["position"] = position
        if moved:
            self._moved_at = now
        fuel = self._read_fuel(position, now)
        refuelled = (fuel is None) != (before[1] is None) or (
            fuel is not None
            and before[1] is not None
            and abs(fuel["percent"] - before[1]["percent"]) >= 1
        )
        self.data["fuel"] = fuel
        noticed = self._notice(now)
        due = self._due(now)
        # Parked and unchanged means no write, to spare the card in the Pi.
        if moved or refuelled or noticed or due:
            await self._async_save()
        elif self.data["plan"] and self.data["plan"].get("started"):
            self._changed()  # Arrival times move with the clock.
        for reminder in due:
            await self._async_remind(reminder)
        self._maybe_fetch_weather()
        self._maybe_fetch_lists()
        await self._async_use_lists()

    def _notice(self, now: datetime) -> bool:
        """Follow the trip from where the van is.

        Marks it started and finished, and moves the dates when a day begins
        well before or after its hour.
        """
        plan, line, position = self.data["plan"], self._line, self.data["position"]
        if plan is None or line is None or position is None or plan.get("finished"):
            return False
        here, away = line.locate(position["lat"], position["lon"])
        if away > OFF_ROUTE_MILES:
            return False
        if not plan.get("started"):
            return self._notice_start(plan, line, here, now)
        if here >= line.miles - ARRIVED_MILES:
            plan["finished"] = now.isoformat()
            return True
        if here < BACK_HOME_MILES and now - datetime.fromisoformat(
            plan["started"]
        ) < timedelta(hours=24):
            # An errand along the route, or a false start. Back at the beginning.
            plan["started"] = None
            return True
        day = plan["days"][self._day_index(plan, here)]
        driven = here - day["from"]
        if driven <= STARTED_MILES or plan.get("began") == day["index"]:
            return False
        began = now - timedelta(hours=line.hours(day["from"], here))
        plan["began"] = day["index"]
        self._follow_clock(plan, line, day, began, now)
        return True

    def _notice_start(
        self, plan: dict[str, Any], line: Line, here: float, now: datetime
    ) -> bool:
        leave = datetime.fromisoformat(plan["leave"])
        seen = _time(self.data["position"], now)
        if here < STARTED_MILES:
            # Seen at the start, so getting far along the route is the trip.
            if plan.get("at_start"):
                return False
            plan["at_start"] = True
            return True
        near = now >= leave - STARTED_NEAR_HOURS
        need = STARTED_MILES if near else STARTED_EARLY_MILES
        if (
            seen is None
            or now - seen > STANDING_STILL
            or not (near or plan.get("at_start"))
            or not need < here < line.miles - ARRIVED_MILES
        ):
            return False
        plan["started"] = now.isoformat()
        plan["began"] = 0
        if self.data["fuel"] is None:
            # The plan starts from a full tank. Without any reading, count the
            # miles from there rather than assume a full tank all the way.
            lat, lon = line.position(0.0)
            self.data["fuel"] = {
                "percent": 100.0,
                "time": now.isoformat(),
                "source": "assumed",
                "vehicle": None,
                "lat": lat,
                "lon": lon,
            }
        began = now - timedelta(hours=line.hours(0.0, here))
        self._follow_clock(plan, line, plan["days"][0], began, now)
        return True

    def _follow_clock(
        self,
        plan: dict[str, Any],
        line: Line,
        day: dict[str, Any],
        began: datetime,
        now: datetime,
    ) -> None:
        """Move the dates of this day and later ones to when it really began."""
        if abs(began - datetime.fromisoformat(day["leave"])) < OFF_SCHEDULE:
            return
        five = timedelta(minutes=5)  # Drive times are estimates. Don't fake seconds.
        began = datetime.fromtimestamp(
            round(began.timestamp() / five.total_seconds()) * five.total_seconds(),
            tz=began.tzinfo,
        )
        moved = planner.local(began, line.tz(day["from"])).isoformat()
        day["leave"], day["date"] = moved, moved[:10]
        if day["index"] == 0:
            plan["leave"] = moved
        updated = self._with_nights(plan, line, plan["nights"], now)
        plan.update(updated)
        self._sync_prep(plan)
        self._weather_next = None

    def _due(self, now: datetime) -> list[dict[str, str]]:
        """Return reminders that are due and mark them sent."""
        plan = self.data["plan"]
        if plan is None or plan.get("finished"):
            return []
        found: list[tuple[str, str, str]] = []
        live = self.live(now)
        leave = datetime.fromisoformat(plan["leave"])
        eve = datetime.combine(leave.date() - timedelta(days=1), time(18), leave.tzinfo)
        if not plan.get("started") and eve <= now < min(eve + REMIND_WITHIN, leave):
            left = sum(1 for item in self.data["prep"] if not item["done"])
            rest = (
                f"{left} things are left on the prep list."
                if left > 1
                else "One thing is left on the prep list."
                if left
                else "The prep list is done."
            )
            found.append(
                (
                    f"leave:{leave.isoformat()}",
                    f"Leaving tomorrow at {plan_text.clock(leave.isoformat())}",
                    f"{plan['from']['name']} to {plan['to']['name']}. {rest}",
                )
            )
        fresh = self._moved_at is not None and now - self._moved_at <= STANDING_STILL
        if live["phase"] == "driving" and fresh and "at" in live:
            stop = live["next_fuel"]
            if stop and stop["at"] - live["at"] <= FUEL_AHEAD_MILES:
                found.append(
                    (
                        "fuel:" + ":".join(planner.exit_key(stop)),
                        f"Fuel in {stop['at'] - live['at']:.0f} miles",
                        plan_text.stop_name(stop) + ".",
                    )
                )
            if live["fuel_gap_after"] is not None:
                near = live["closest_fuel"]
                found.append(
                    (
                        f"gap:{round(live['at'], -2):.0f}",
                        "Get diesel soon",
                        (
                            f"The next listed station is {plan_text.stop_name(near)}, "
                            f"{near['miles']:.0f} miles ahead."
                            if near and near["in_range"]
                            else "No listed station is in reach. Take the next one "
                            "you see."
                        ),
                    )
                )
            tonight = live["tonight"]
            day = plan["days"][self._day_index(plan, live["at"])]
            under_way = live["at"] - day["from"] > STARTED_MILES
            if tonight and under_way and live["arrive_late"]:
                found.append(
                    (
                        f"late:{tonight['id']}:{live['arrive'][:10]}",
                        (
                            f"{plan_text.short(tonight['town'])} around "
                            f"{plan_text.clock(live['arrive'])}"
                        ),
                        (
                            "That's later than you planned. The Trip page shows "
                            "places that are nearer."
                        ),
                    )
                )
        out = []
        for key, title, text in found:
            if key not in self.data["fired"]:
                self.data["fired"][key] = now.isoformat()
                out.append({"kind": key.split(":")[0], "title": title, "message": text})
        return out

    async def _async_remind(self, reminder: dict[str, str]) -> None:
        self.hass.bus.async_fire(EVENT_REMINDER, reminder)
        persistent_notification.async_create(
            self.hass,
            reminder["message"],
            reminder["title"],
            f"{PLAN_STORE_KEY}.{reminder['kind']}",
        )
        await self._async_notify(reminder["title"], reminder["message"])

    async def _async_notify(
        self, title: str, message: str, data: dict[str, Any] | None = None
    ) -> bool:
        """Send to the phone picked in the settings. Report whether it went."""
        service = str(self._option(CONF_NOTIFY_SERVICE, "")).removeprefix("notify.")
        if not service or not self.hass.services.has_service("notify", service):
            return False
        try:
            await self.hass.services.async_call(
                "notify",
                service,
                {
                    "title": title,
                    "message": message,
                    **({"data": data} if data else {}),
                },
                blocking=True,
            )
        except Exception:  # A phone that can't be reached must not stop the trip.
            LOGGER.warning("The phone message could not be sent", exc_info=True)
            return False
        return True

    async def async_send_to_phone(self) -> dict[str, Any]:
        """Send the whole plan to the phone, and return it for copying."""
        plan, _ = self._active()
        text = plan_text.message(plan)
        index = len([d for d in plan["days"] if d["to"] <= self.live().get("at", -1)])
        link = plan_text.day_link(plan, min(index, len(plan["days"]) - 1))
        sent = await self._async_notify(
            f"{plan['from']['name']} to {plan['to']['name']}",
            text,
            {"url": link, "clickAction": link},
        )
        return {"sent": sent, "text": text, "link": link}

    # --- Truck stops and hotels ---------------------------------------------

    @callback
    def _maybe_fetch_lists(self) -> None:
        """Renew the lists a few times a year, once trips anywhere are set up."""
        if self._option(CONF_ORS_KEY) and self.lists.due(dt_util.utcnow()):
            self.entry.async_create_background_task(
                self.hass, self._async_fetch_lists(), "travel_map_place_lists"
            )

    async def _async_use_lists(self, *, renewed: bool = False) -> None:
        """Give the trip the newest lists.

        One made before the first download has no fuel stops yet, and nights
        without hotels. Any other keeps its stops and nights, and only finds
        more to pick from. A night the person picked is never changed.
        """
        plan = self.data["plan"]
        if not plan or not plan.get("route") or plan.get("finished"):
            return
        have = {"listed": self.lists.ready, "hotels_listed": bool(self.lists.hotels)}
        behind = any(new and not plan.get(key) for key, new in have.items())
        if not (renewed or behind):
            return
        line = await self._async_line(plan)
        if self.data["plan"] is not plan:
            return
        self._line = line
        if behind:
            nights = plan["nights"]
            if not plan.get("started") and not plan.get("picked"):
                leave, prefs = datetime.fromisoformat(plan["leave"]), self._prefs(plan)
                stays = self._all_stays(plan, line)
                better = planner.choose_nights(line, stays, prefs, leave)
                nights = nights if better is None else better
            self.data["plan"] = {**self._with_nights(plan, line, nights), **have}
            self._sync_prep(self.data["plan"])
            await self._async_save()

    async def _async_fetch_lists(self) -> None:
        try:
            if await self.lists.async_refresh():
                await self._async_use_lists(renewed=True)
        except Exception:  # A list is a help. It must never stop a trip.
            LOGGER.exception("The lists of truck stops and hotels had a problem")
        finally:
            self._changed()

    # --- Weather ------------------------------------------------------------

    @callback
    def _maybe_fetch_weather(self) -> None:
        now = dt_util.utcnow()
        plan = self.data["plan"]
        if (
            plan is None
            or plan.get("finished")
            or not self._option(CONF_WEATHER, True)
            or self._weather_busy
            or (self._weather_next and now < self._weather_next)
        ):
            return
        self._weather_busy = True
        self.entry.async_create_background_task(
            self.hass, self._async_fetch_weather(plan), "travel_map_plan_weather"
        )

    async def _async_fetch_weather(self, plan: dict[str, Any]) -> None:
        found: dict[str, Any] = {}
        try:
            found = await plan_weather.async_forecast(
                async_get_clientsession(self.hass), plan, plan_weather.NWS_URL
            )
        except Exception:  # With no network at all, even opening a session fails.
            LOGGER.debug("No forecast this time", exc_info=True)
        finally:
            self._weather_busy = False
            self._weather_next = dt_util.utcnow() + (
                WEATHER_EVERY if found else WEATHER_RETRY
            )
        now = self.data["plan"]
        if now is None or now["id"] != plan["id"] or now["saved"] != plan["saved"]:
            self._weather_next = None  # It changed meanwhile. Ask again soon.
            return
        if found:
            self.data["weather"] = {**self.data["weather"], **found}
            await self._async_save()
