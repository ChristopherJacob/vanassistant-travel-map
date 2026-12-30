"""Trip arithmetic for planned drives.

Nothing here touches Home Assistant or the network. Interstate exit numbers are
mile markers, so a corridor is a list of road segments and every town, station
and place to stay on it has a mile. A trip reads that corridor in either
direction, with an approach at each end for places beside the interstate.
"""

from __future__ import annotations

import bisect
import itertools
import json
import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

PACE_MPH = 67.0
STOP_FACTOR = 1.12  # Fuel, food and dog stops.
APPROACH_FACTOR = 1.2  # Straight line to road miles beside the interstate.
MAX_APPROACH_MILES = 60.0
MIN_DAY_MILES = 60.0
MAX_NIGHTS = 14
MAX_NODES = 150
THIN_MILES = 12.0
MIN_SPARE_MILES = 20.0
AT_STOP_MILES = 1.0
LATE_HOUR = time(22, 0)
LATE_START_HOURS = 4.0
REST_HOURS = 8.0

FIRST_HOTEL = "hotel"
FIRST_HOOKUP = "hookup"
KINDS = ("hotel", "campground", "travel_stop")
RANKS: dict[str, dict[str, int]] = {
    FIRST_HOTEL: {"hotel": 0, "campground": 1, "travel_stop": 2, "town": 4},
    FIRST_HOOKUP: {"campground": 0, "travel_stop": 0, "hotel": 2, "town": 4},
}
# How uneven, in square miles, a day may become to stay somewhere preferred.
RANK_COST = 90_000.0


class PlanError(ValueError):
    """A trip that cannot be planned, with a code the page can translate."""

    def __init__(self, code: str, message: str, **detail: Any) -> None:
        super().__init__(message)
        self.code = code
        self.detail = detail


def hours_for(miles: float) -> float:
    """Return hours on the road for a distance, ordinary stops included."""
    return miles / PACE_MPH * STOP_FACTOR


def distance_miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Return the straight-line distance between two points."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (
        math.sin((p2 - p1) / 2) ** 2
        + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    )
    return 3958.8 * 2 * math.asin(min(1.0, math.sqrt(a)))


@dataclass(frozen=True, slots=True)
class Endpoint:
    """Where a trip starts or ends."""

    name: str
    latitude: float
    longitude: float


@dataclass(frozen=True, slots=True)
class Vehicle:
    """What the fuel rules need to know."""

    tank_gallons: float = 24.5
    mpg: float = 15.0
    margin: float = 0.10

    @property
    def full_miles(self) -> float:
        """Return the planned range of a full tank."""
        return self.tank_gallons * self.mpg * (1 - self.margin)


@dataclass(frozen=True, slots=True)
class Prefs:
    """What the traveller prefers."""

    longest_miles: float = 800.0
    first: str = FIRST_HOTEL
    day_start: time = time(8, 0)
    latest_arrival: time = LATE_HOUR


@dataclass(slots=True)
class Corridor:
    """One chain of interstates and everything known along it."""

    id: str
    name: str
    segments: list[dict[str, Any]]
    towns: list[dict[str, Any]]
    stations: list[dict[str, Any]]
    stays: list[dict[str, Any]]
    high_points: list[dict[str, Any]]
    total: float = 0.0
    _starts: dict[tuple[str, str], tuple[float, float]] = field(default_factory=dict)
    _shape: list[tuple[float, float, float]] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Corridor:
        """Work out the mile of everything in a corridor file."""
        self = cls(
            id=data["id"],
            name=data["name"],
            segments=[dict(item) for item in data["segments"]],
            towns=[dict(item) for item in data["towns"]],
            stations=[dict(item) for item in data["stations"]],
            stays=[dict(item) for item in data["stays"]],
            high_points=[dict(item) for item in data["high_points"]],
        )
        at = 0.0
        for segment in self.segments:
            self._starts[(segment["road"], segment["state"])] = (at, segment["start"])
            segment["from"] = at
            at += segment["start"] - segment["end"]
            segment["to"] = at
        self.total = at
        for group in (self.towns, self.stations, self.stays, self.high_points):
            for item in group:
                item["mile"] = self.mile(item["road"], item["state"], item["exit"])
            group.sort(key=lambda item: item["mile"])
        # Towns draw the line. Bends are extra points where it turns between them.
        self._shape = sorted(
            [(t["mile"], t["lat"], t["lon"]) for t in self.towns]
            + [
                (self.mile(b["road"], b["state"], b["exit"]), b["lat"], b["lon"])
                for b in data.get("bends", [])
            ]
        )
        for group in (self.stations, self.stays):
            for item in group:
                town = self.nearest_town(item["mile"])
                item["tz"] = town["tz"]
                if "lat" not in item:
                    item["lat"], item["lon"] = self.position(item["mile"])
        return self

    def mile(self, road: str, state: str, exit_number: float) -> float:
        """Return the corridor mile of an exit."""
        start, marker = self._starts[(road, state)]
        return start + marker - exit_number

    def nearest_town(self, mile: float) -> dict[str, Any]:
        """Return the listed town closest to a corridor mile."""
        return min(self.towns, key=lambda town: abs(town["mile"] - mile))

    def position(self, mile: float) -> tuple[float, float]:
        """Return an approximate latitude and longitude for a corridor mile."""
        shape = self._shape
        if mile <= shape[0][0]:
            return shape[0][1], shape[0][2]
        for (m1, lat1, lon1), (m2, lat2, lon2) in itertools.pairwise(shape):
            if mile <= m2:
                part = (mile - m1) / ((m2 - m1) or 1)
                return lat1 + (lat2 - lat1) * part, lon1 + (lon2 - lon1) * part
        return shape[-1][1], shape[-1][2]

    def project(self, latitude: float, longitude: float) -> tuple[float, float]:
        """Return the nearest corridor mile and the straight-line miles to it."""
        best = (0.0, math.inf)
        scale = math.cos(math.radians(latitude))
        for (m1, lat1, lon1), (m2, lat2, lon2) in zip(
            self._shape, self._shape[1:], strict=False
        ):
            dx, dy = (lon2 - lon1) * scale, lat2 - lat1
            length = dx * dx + dy * dy
            part = (
                0.0
                if not length
                else ((longitude - lon1) * scale * dx + (latitude - lat1) * dy) / length
            )
            part = min(1.0, max(0.0, part))
            away = distance_miles(
                latitude, longitude, lat1 + dy * part, lon1 + (lon2 - lon1) * part
            )
            if away < best[1]:
                best = (m1 + (m2 - m1) * part, away)
        return best


def load_corridors(path: Path) -> dict[str, Corridor]:
    """Read a person's own corridor file, if there is one.

    Blocking: call it in an executor.
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    corridor = Corridor.from_dict(data)
    return {corridor.id: corridor}


class Line:
    """A corridor seen from one trip: mile 0 is the start, `miles` the end."""

    def __init__(self, corridor: Corridor, start: Endpoint, end: Endpoint) -> None:
        self.corridor = corridor
        self.start, self.end = start, end
        self._a, away_a = corridor.project(start.latitude, start.longitude)
        self._b, away_b = corridor.project(end.latitude, end.longitude)
        for place, away in ((start, away_a), (end, away_b)):
            if away > MAX_APPROACH_MILES:
                raise PlanError(
                    "off_corridor",
                    f"{place.name} is {away:.0f} miles from {corridor.name}.",
                    place=place.name,
                    miles=round(away),
                )
        # A town on the corridor file is "at" its exit, so ignore small offsets.
        self.approach = away_a * APPROACH_FACTOR if away_a > 6 else 0.0
        self.leave = away_b * APPROACH_FACTOR if away_b > 6 else 0.0
        self.forward = self._b >= self._a
        self.miles = self.approach + abs(self._b - self._a) + self.leave
        if self.miles < 1:
            raise PlanError("same_place", "Pick two different places.")
        self.start_tz = corridor.nearest_town(self._a)["tz"]
        self.end_tz = corridor.nearest_town(self._b)["tz"]

    def at(self, corridor_mile: float) -> float:
        """Return the trip mile of a corridor mile."""
        along = corridor_mile - self._a if self.forward else self._a - corridor_mile
        return self.approach + along

    def back(self, trip_mile: float) -> float:
        """Return the corridor mile of a trip mile."""
        along = min(max(trip_mile - self.approach, 0.0), abs(self._b - self._a))
        return self._a + along if self.forward else self._a - along

    def on(self, items: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
        """Return the items along this trip, in order, with their trip mile."""
        low, high = self.approach - 0.01, self.miles - self.leave + 0.01
        found = [{**item, "at": self.at(item["mile"])} for item in items]
        return sorted(
            (item for item in found if low <= item["at"] <= high),
            key=lambda item: item["at"],
        )

    def position(self, trip_mile: float) -> tuple[float, float]:
        """Return an approximate latitude and longitude for a trip mile."""
        near, far, part = None, None, 0.0
        if trip_mile < self.approach:
            near, far = self.start, self.corridor.position(self._a)
            part = trip_mile / self.approach
        elif self.leave and trip_mile > self.miles - self.leave:
            far = self.corridor.position(self._b)
            near = self.end
            part = (self.miles - trip_mile) / self.leave
        if near is None or far is None:
            return self.corridor.position(self.back(trip_mile))
        return (
            near.latitude + (far[0] - near.latitude) * part,
            near.longitude + (far[1] - near.longitude) * part,
        )

    def locate(self, latitude: float, longitude: float) -> tuple[float, float]:
        """Return the trip mile nearest a position, and how far off it is.

        A position beside the interstate near either end belongs to the
        approach, so that the miles count down from the driveway.
        """
        mile, away = self.corridor.project(latitude, longitude)
        trip = min(max(self.at(mile), 0.0), self.miles)
        if self.approach:
            gone = distance_miles(
                latitude, longitude, self.start.latitude, self.start.longitude
            )
            if gone * APPROACH_FACTOR < self.approach and away > 1:
                return gone * APPROACH_FACTOR, 0.0
        if self.leave:
            left = distance_miles(
                latitude, longitude, self.end.latitude, self.end.longitude
            )
            if left * APPROACH_FACTOR < self.leave and away > 1:
                return self.miles - left * APPROACH_FACTOR, 0.0
        return trip, away

    def clock(self, trip_mile: float) -> float:
        """Return the hours on the road from the start to a trip mile."""
        return hours_for(trip_mile)

    def hours(self, one: float, two: float) -> float:
        """Return the hours on the road between two trip miles."""
        return max(0.0, self.clock(two) - self.clock(one))

    def tz(self, trip_mile: float) -> str:
        """Return the time zone name at a trip mile."""
        return self.corridor.nearest_town(self.back(trip_mile))["tz"]

    def states(self) -> list[dict[str, Any]]:
        """Return the states crossed, with the trip miles of each border."""
        out: list[dict[str, Any]] = []
        for segment in (
            self.corridor.segments if self.forward else reversed(self.corridor.segments)
        ):
            one, two = sorted((self.at(segment["from"]), self.at(segment["to"])))
            one = max(one, self.approach)
            two = min(two, self.miles - self.leave)
            if two - one < 0.5:
                continue
            if out and out[-1]["state"] == segment["state"]:
                out[-1]["end"] = two
            else:
                out.append({"state": segment["state"], "start": one, "end": two})
        if out:
            out[0]["start"], out[-1]["end"] = 0.0, self.miles
        return [
            {"state": s["state"], "start": _r(s["start"]), "end": _r(s["end"])}
            for s in out
        ]


def _r(value: float) -> float:
    return round(value, 1)


# --- Places to stay ---------------------------------------------------------


def is_open(stay: dict[str, Any], month: int, day: int = 15) -> bool:
    """Return whether a place is open on a day of the year.

    A season is a first and last day such as 04-15 and 10-31. One that ends
    before it begins runs through the winter.
    """
    season = stay.get("season")
    if season and season != "all":
        today = f"{month:02}-{day:02}"
        first, last = season
        if first <= last:
            return bool(first <= today <= last)
        return bool(today >= first or today <= last)
    months = stay.get("months")
    return not months or months[0] <= month <= months[1]


def _open_when_there(
    stay: dict[str, Any], month: int, day: int, longest: float | None
) -> bool:
    """Return whether a place is open around the night the van gets there."""
    if not longest:
        return is_open(stay, month, day)
    leave = date(2028, month, day)  # A leap year, so any day exists.
    early = int(max(0.0, stay["at"] - 1) // longest)
    late = max(early, int(stay["at"] // (longest * 0.55)))
    nights = (leave + timedelta(days=after) for after in (early, late))
    return all(is_open(stay, night.month, night.day) for night in nights)


def stays_on(
    line: Line, month: int, day: int = 15, longest: float | None = None
) -> list[dict[str, Any]]:
    """Return places to stay in order, with bare towns where nothing is known.

    The file lists only hotels that take dogs. A weight limit never hides one:
    it is shown, and the traveller decides. In one town the roomiest rule
    comes first, so it is the one a plan starts from. With the longest day given,
    a season counts on the night of the visit instead of the day of leaving.
    """
    found = [
        stay
        for stay in line.on(line.corridor.stays)
        if _open_when_there(stay, month, day, longest)
    ]
    marks = [stay["at"] for stay in found]
    for town in line.on(line.corridor.towns):
        after = bisect.bisect_left(marks, town["at"] - 15)
        alone = after == len(marks) or marks[after] > town["at"] + 15
        if town["sleep"] and alone:
            found.append(
                {
                    "id": "town-" + _slug(town["name"]),
                    "kind": "town",
                    "name": "",
                    "town": town["name"],
                    **{
                        key: town[key]
                        for key in (
                            "road",
                            "state",
                            "exit",
                            "lat",
                            "lon",
                            "tz",
                            "mile",
                            "at",
                        )
                    },
                }
            )
    return sorted(found, key=lambda stay: (stay["at"], -_room(stay)))


def _room(stay: dict[str, Any]) -> float:
    limit = stay.get("pet_limit_lb")
    return math.inf if limit is None else float(limit)


def _slug(text: str) -> str:
    return "-".join("".join(c if c.isalnum() else " " for c in text.lower()).split())


def _offset(moment: datetime, tz: str) -> float:
    shift = local(moment, tz).utcoffset()
    return shift.total_seconds() / 3600 if shift else 0.0


def _thin(nodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep the first place of each kind in every few miles.

    A drive past big cities has hundreds of hotels. Comparing every pair would
    keep a small computer busy, and the choice between neighbours is made on
    the page anyway.
    """
    kept: dict[tuple[str, int], dict[str, Any]] = {}
    for stay in nodes:
        slot = (stay["kind"], int(stay["at"] // THIN_MILES))
        if slot not in kept or _worth(stay) < _worth(kept[slot]):
            kept[slot] = stay
    return sorted(kept.values(), key=lambda stay: stay["at"])


def _worth(stay: dict[str, Any]) -> tuple[bool, bool, float]:
    """Order neighbours: a known dog rule, then a likely one, then the detour."""
    ask = stay.get("dogs") == "ask"
    return ask, ask and not stay.get("dogs_likely"), float(stay.get("off") or 0)


def choose_nights(
    line: Line,
    stays: list[dict[str, Any]],
    prefs: Prefs,
    leave: datetime,
    start: float = 0.0,
    driven: float = 0.0,
) -> list[dict[str, Any]] | None:
    """Return the fewest nights that keep every day within reach.

    A day is in reach when it is no longer than the longest day wanted and ends
    before the latest arrival on the clock of the town it ends in, so an
    eastbound day pays for the hour it loses. Miles already driven today count
    toward the first one. Among equally short trips it takes
    the most even days, leaning toward the preferred kind of place. None means
    no such plan exists.
    """
    longest = prefs.longest_miles
    first_window = first_day_hours(leave, line.tz(start), prefs)
    window = _clock(prefs.latest_arrival) - _clock(prefs.day_start)
    ranks = RANKS[prefs.first]
    nodes = [
        stay
        for stay in stays
        if start + MIN_DAY_MILES < stay["at"] < line.miles - MIN_DAY_MILES
    ]
    if len(nodes) > MAX_NODES:
        nodes = _thin(nodes)
    costs = [
        (ranks[stay["kind"]] + (0.1 if stay.get("dogs") == "ask" else 0)) * RANK_COST
        for stay in nodes
    ]
    shift = [_offset(leave, stay["tz"]) for stay in nodes]
    start_shift = _offset(leave, line.tz(start))
    end_shift = _offset(leave, line.end_tz)

    clock = [line.clock(stay["at"]) for stay in nodes]
    start_clock, end_clock = line.clock(start), line.clock(line.miles)

    def fits(
        miles: float, road: float, lost: float, hours: float, cap: float = longest
    ) -> bool:
        return miles <= cap and road + lost <= hours

    today = max(MIN_DAY_MILES, longest - driven)
    if fits(
        line.miles - start,
        end_clock - start_clock,
        end_shift - start_shift,
        first_window,
        today,
    ):
        return []
    # A late start leaves fewer hours, so its miles weigh more in the balance.
    # Without this an afternoon start gets a full day's drive into the night.
    weigh = 1 + min(1.0, max(0.0, window / max(first_window, 1.0) - 1) / 2)
    row: list[tuple[float, tuple[int, ...]] | None] = [
        (((stay["at"] - start) * weigh) ** 2 + costs[i], (i,))
        if fits(
            stay["at"] - start,
            clock[i] - start_clock,
            shift[i] - start_shift,
            first_window,
            today,
        )
        else None
        for i, stay in enumerate(nodes)
    ]
    for _ in range(MAX_NIGHTS):
        ends = [
            (best[0] + (line.miles - nodes[i]["at"]) ** 2, best[1])
            for i, best in enumerate(row)
            if best
            and fits(
                line.miles - nodes[i]["at"],
                end_clock - clock[i],
                end_shift - shift[i],
                window,
            )
        ]
        if ends:
            return [nodes[i] for i in min(ends)[1]]
        following: list[tuple[float, tuple[int, ...]] | None] = [None] * len(nodes)
        for j, stay in enumerate(nodes):
            options = [
                (best[0] + (stay["at"] - nodes[i]["at"]) ** 2 + costs[j], (*best[1], j))
                for i, best in enumerate(row)
                if best
                and stay["at"] - nodes[i]["at"] > MIN_DAY_MILES
                and fits(
                    stay["at"] - nodes[i]["at"],
                    clock[j] - clock[i],
                    shift[j] - shift[i],
                    window,
                )
            ]
            if options:
                following[j] = min(options)
        row = following
    return None


# --- Fuel -------------------------------------------------------------------


def exit_key(stop: dict[str, Any]) -> tuple[str, ...]:
    """Return what identifies a station: its id, or its road, state and exit."""
    if stop.get("id"):
        return (str(stop["id"]),)
    return stop["road"], stop["state"], f"{float(stop['exit']):g}"


@dataclass(slots=True)
class FuelPlan:
    """Fuel stops, and the stretches where no known station is in reach.

    A gap is the mile of the last stop before it and the mile where the next
    known station, or the end, is.
    """

    stops: list[dict[str, Any]]
    gaps: list[tuple[float, float]]
    tight: bool
    left: float

    @property
    def gap_after(self) -> float | None:
        """Return the mile after which the first gap begins."""
        return self.gaps[0][0] if self.gaps else None


def plan_fuel(
    line: Line,
    vehicle: Vehicle,
    *,
    start: float = 0.0,
    range_miles: float | None = None,
    nights: Iterable[float] = (),
    planned: Iterable[dict[str, Any]] = (),
) -> FuelPlan:
    """Pick fuel stops, first with every margin, then with the bare minimum.

    1. Never plan below a quarter tank.
    2. Reach every night with at least a third.
    3. Keep a second station in reach at every stop, in case one is closed.
    Fewest stops that hold, then the most even spacing. A plan that only works
    without rules 2 and 3 is marked tight. Where even that fails, the stretch
    is named, and planning goes on from the next station after it.

    On the road, `planned` holds the stops already on the page. They win over
    others that are only as good, so the next stop doesn't jump around.
    """
    known = {exit_key(stop) for stop in planned}
    strict = _fuel(line, vehicle, start, range_miles, list(nights), known, True)
    if not strict.gaps:
        return strict
    whole = FuelPlan([], [], True, 0.0)
    at, level = start, range_miles
    while True:
        part = _fuel(line, vehicle, at, level, list(nights), known, False)
        whole.stops += part.stops
        whole.left = part.left
        if not part.gaps:
            return whole
        last = part.gaps[0][0]
        after = next(
            (
                station
                for station in line.on(line.corridor.stations)
                if station["at"] > max(last, at) + AT_STOP_MILES
            ),
            None,
        )
        if after is None or after["at"] >= line.miles:
            whole.gaps.append((last, line.miles))
            return whole
        whole.gaps.append((last, after["at"]))
        whole.stops.append(
            {**after, "leg": after["at"] - last, "left": 0.0, "backup": None}
        )
        at, level = after["at"], None


def _fuel(
    line: Line,
    vehicle: Vehicle,
    start: float,
    range_miles: float | None,
    nights: list[float],
    known: set[tuple[str, ...]],
    strict: bool,
) -> FuelPlan:
    full = vehicle.full_miles
    keep = full / 4
    sleep = full / 3 if strict else keep
    end = line.miles
    stations = [
        # Pulling in counts as being there, so the last half mile isn't a gap.
        {**s, "at": max(s["at"], start)}
        for s in line.on(line.corridor.stations)
        if start - AT_STOP_MILES < s["at"] < end and (start or s["at"] > 1)
    ]
    level = full if range_miles is None else min(full, range_miles)
    where = [start, *(s["at"] for s in stations)]
    other = [
        0.0,
        *(1e7 if known and exit_key(s) not in known else 0.0 for s in stations),
    ]
    have = [level, *([full] * len(stations))]

    def okay(i: int, to: float) -> bool:
        left = have[i] - (to - where[i])
        return left >= keep and all(
            have[i] - (night - where[i]) >= sleep
            for night in nights
            if where[i] < night <= to
        )

    best: list[tuple[int, float, int] | None] = [None] * len(where)
    best[0] = (0, 0.0, -1)
    done: tuple[int, float, int] | None = None
    for i, at in enumerate(where):
        state = best[i]
        if state is None:
            continue
        for j in range(i + 1, len(where)):
            if have[i] - (where[j] - at) < keep:
                break  # Everything further on is out of reach too.
            if not okay(i, where[j]):
                continue
            if strict and not (
                any(have[i] - (x - at) >= MIN_SPARE_MILES for x in where[j + 1 :])
                or have[i] - (end - at) >= MIN_SPARE_MILES
            ):
                continue
            value = (state[0] + 1, state[1] + (where[j] - at) ** 2 + other[j], i)
            if best[j] is None or value < best[j]:  # type: ignore[operator]
                best[j] = value
        if okay(i, end):
            value = (state[0], state[1] + (end - at) ** 2, i)
            if done is None or value < done:
                done = value
    gaps: list[tuple[float, float]] = []
    if done is None:
        i = max(i for i, state in enumerate(best) if state is not None)
        gaps = [(where[i], end)]
    else:
        i = done[2]
    order: list[int] = []
    while i > 0:
        order.insert(0, i)
        i = best[i][2]  # type: ignore[index]
    stops, previous = [], 0
    for i in order:
        backup = stations[i] if i < len(stations) else None
        stops.append(
            {
                **stations[i - 1],
                "leg": where[i] - where[previous],
                "left": have[previous] - (where[i] - where[previous]),
                "backup": backup,
            }
        )
        previous = i
    return FuelPlan(stops, gaps, False, have[previous] - (end - where[previous]))


# --- The whole trip ---------------------------------------------------------


def later(moment: datetime, hours: float) -> datetime:
    """Return the moment some hours on, also through a change of the clocks.

    Python adds to a local time what the clock on the wall would show.
    """
    return moment.astimezone(UTC) + timedelta(hours=hours)


def local(moment: datetime, tz: str) -> datetime:
    """Return a moment on the clock of a named time zone."""
    return moment.astimezone(ZoneInfo(tz))


def _clock(moment: time) -> float:
    return moment.hour + moment.minute / 60


def first_day_hours(leave: datetime, tz: str, prefs: Prefs) -> float:
    """Return the hours between leaving and the latest arrival.

    Someone who leaves in the evening means to drive into the night, so they
    get a few hours in any case. The page shows when that ends.
    """
    here = local(leave, tz)
    left = _clock(prefs.latest_arrival) - here.hour - here.minute / 60
    return max(left, LATE_START_HOURS)


def public_stay(stay: dict[str, Any]) -> dict[str, Any]:
    """Return a place to stay as plain data."""
    out = {key: value for key, value in stay.items() if key != "mile"}
    out["at"] = _r(stay["at"])
    return out


STOP_KEYS = (
    "id",
    "town",
    "name",
    "road",
    "state",
    "exit",
    "off",
    "dog_area",
    "lat",
    "lon",
)


def _public_stop(stop: dict[str, Any]) -> dict[str, Any]:
    out = {key: stop.get(key) for key in STOP_KEYS}
    out |= {"at": _r(stop["at"]), "leg": _r(stop["leg"]), "left": _r(stop["left"])}
    backup = stop["backup"]
    out["backup"] = (
        {
            "town": backup["town"],
            "name": backup["name"],
            "exit": backup.get("exit"),
            "at": _r(backup["at"]),
        }
        if backup
        else None
    )
    return out


def public_fuel(line: Line, vehicle: Vehicle, fuel: FuelPlan) -> dict[str, Any]:
    """Return a fuel plan as plain data."""
    gap = fuel.gap_after
    return {
        "stops": [_public_stop(stop) for stop in fuel.stops],
        "gap_after": None if gap is None else _r(gap),
        "gap_near": (
            None if gap is None else line.corridor.nearest_town(line.back(gap))["name"]
        ),
        "gaps": [
            {
                "at": _r(one),
                "from": line.corridor.nearest_town(line.back(one))["name"],
                "to": line.corridor.nearest_town(line.back(two))["name"],
                "miles": _r(two - one),
            }
            for one, two in fuel.gaps
        ],
        "tight": fuel.tight,
        "gallons": round(line.miles / vehicle.mpg),
    }


def next_start(arrive: datetime, tz: str, prefs: Prefs) -> datetime:
    """Return when the next day starts, on the clock of the town slept in.

    That is the usual hour the next morning, or later after a night so late
    that it would leave too little rest.
    """
    morning = arrive.date()
    if arrive.time() >= prefs.day_start:
        morning += timedelta(days=1)
    usual = datetime.combine(morning, prefs.day_start, ZoneInfo(tz))
    return max(
        usual, local(later(arrive, REST_HOURS), tz).replace(second=0, microsecond=0)
    )


def timeline(
    line: Line,
    nights: list[dict[str, Any]],
    leave: datetime,
    prefs: Prefs,
    start: float = 0.0,
) -> list[dict[str, Any]]:
    """Return one entry per driving day with local departure and arrival."""
    days: list[dict[str, Any]] = []
    at, moment = start, leave
    tz = line.tz(start) if start else line.start_tz
    states = line.states()
    for index in range(len(nights) + 1):
        stay = nights[index] if index < len(nights) else None
        to = stay["at"] if stay else line.miles
        to_tz = stay["tz"] if stay else line.end_tz
        miles = max(0.0, to - at)
        hours = line.hours(at, to)
        arrive = local(later(moment, hours), to_tz)
        days.append(
            {
                "index": index,
                "date": local(moment, tz).date().isoformat(),
                "from": _r(at),
                "to": _r(to),
                "miles": _r(miles),
                "hours": round(hours, 2),
                "leave": local(moment, tz).isoformat(),
                "arrive": arrive.isoformat(),
                "tz": to_tz,
                "place": stay["town"] if stay else line.end.name,
                "states": [
                    s["state"]
                    for s in states
                    if s["start"] < to - 1 and s["end"] > at + 1
                ],
                "over": miles > prefs.longest_miles + 0.5,
                "late": (
                    arrive.date() > local(moment, tz).date()
                    or arrive.time() > prefs.latest_arrival
                ),
            }
        )
        if stay:
            moment = next_start(arrive, to_tz, prefs)
            at, tz = to, to_tz
    return days


def fit(days: list[dict[str, Any]], arrive_by: date | None) -> dict[str, Any]:
    arrive = datetime.fromisoformat(days[-1]["arrive"]).date()
    late = (arrive - arrive_by).days if arrive_by else 0
    return {
        "arrive": arrive.isoformat(),
        "arrive_by": arrive_by.isoformat() if arrive_by else None,
        "days_late": late,
        "longest": max(day["miles"] for day in days),
    }


def resolve_nights(
    line: Line, stays: list[dict[str, Any]], wanted: list[str]
) -> list[dict[str, Any]]:
    """Return chosen nights by id or town, in the order of the drive."""
    found = []
    everything = {stay["id"]: stay for stay in stays}
    for key in wanted:
        stay = everything.get(key) or next(
            (s for s in stays if s["town"].casefold() == key.casefold()), None
        )
        if stay is None:
            raise PlanError("unknown_night", f"{key} is not on this route.", night=key)
        found.append(stay)
    found.sort(key=lambda stay: stay["at"])
    return found


def build_plan(
    line: Line,
    leave: datetime,
    *,
    arrive_by: date | None = None,
    prefs: Prefs | None = None,
    vehicle: Vehicle | None = None,
    nights: list[str] | None = None,
) -> dict[str, Any]:
    """Return a complete plan as plain data, ready to store and to draw."""
    prefs, vehicle = prefs or Prefs(), vehicle or Vehicle()
    if leave.tzinfo is None:
        raise PlanError("no_offset", "The leaving time needs a time zone.")
    corridor, first = line.corridor, local(leave, line.start_tz)
    stays = stays_on(line, first.month, first.day, prefs.longest_miles)
    if nights is None:
        chosen = choose_nights(line, stays, prefs, leave)
        if chosen is None:
            raise PlanError(
                "no_nights",
                "No set of nights keeps every day that short. "
                "Try a longer day or an earlier start.",
                longest=prefs.longest_miles,
            )
    else:
        chosen = resolve_nights(line, stays, nights)
    days = timeline(line, chosen, leave, prefs)
    fuel = plan_fuel(line, vehicle, nights=[stay["at"] for stay in chosen])
    outcome = fit(days, arrive_by)
    if arrive_by and nights is None:
        outcome["suggest_longest"] = _suggest_longest(
            line, stays, prefs, leave, arrive_by, outcome["days_late"]
        )
    return {
        "corridor": corridor.id,
        "corridor_name": corridor.name,
        "from": _endpoint(line.start, line.start_tz),
        "to": _endpoint(line.end, line.end_tz),
        "miles": _r(line.miles),
        "leave": local(leave, line.start_tz).isoformat(),
        "fit": outcome,
        "nights": [public_stay(stay) for stay in chosen],
        "days": days,
        "fuel": public_fuel(line, vehicle, fuel),
        "states": line.states(),
        "line": _shape(line),
        "high_points": [
            {
                "name": point["name"],
                "feet": point["feet"],
                "lat": point["lat"],
                "lon": point["lon"],
                "at": _r(point["at"]),
            }
            for point in line.on(corridor.high_points)
        ],
    }


def _endpoint(place: Endpoint, tz: str) -> dict[str, Any]:
    return {
        "name": place.name,
        "lat": place.latitude,
        "lon": place.longitude,
        "tz": tz,
    }


def _shape(line: Line) -> list[list[float]]:
    points = [(0.0, line.start.latitude, line.start.longitude)]
    points += [
        (town["at"], town["lat"], town["lon"])
        for town in line.on(line.corridor.towns)
        if 1 < town["at"] < line.miles - 1
    ]
    points.append((line.miles, line.end.latitude, line.end.longitude))
    return [[_r(at), round(lat, 4), round(lon, 4)] for at, lat, lon in points]


def _suggest_longest(
    line: Line,
    stays: list[dict[str, Any]],
    prefs: Prefs,
    leave: datetime,
    arrive_by: date,
    days_late: int,
) -> float | None:
    """Return a longest day that would arrive on the wanted date.

    Late trips get the smallest day that is quick enough. Early ones get the
    easiest pace that still arrives in time. None means nothing better exists.
    """
    if days_late == 0:
        return None
    steps = (
        range(int(prefs.longest_miles) + 50, 1001, 50)
        if days_late > 0
        else range(300, int(prefs.longest_miles), 50)
    )
    for longest in steps:
        trial = Prefs(
            float(longest),
            prefs.first,
            prefs.day_start,
            prefs.latest_arrival,
        )
        chosen = choose_nights(line, stays, trial, leave)
        if chosen is None:
            continue
        days = timeline(line, chosen, leave, trial)
        if datetime.fromisoformat(days[-1]["arrive"]).date() <= arrive_by:
            return float(longest)
    return None


# --- On the road ------------------------------------------------------------


def alternatives(
    line: Line,
    stays: list[dict[str, Any]],
    nights: list[dict[str, Any]],
    index: int,
    around: float = 150.0,
) -> list[dict[str, Any]]:
    """Return other places for one night, nearest to the planned one first."""
    before = nights[index - 1]["at"] if index else 0.0
    after = nights[index + 1]["at"] if index + 1 < len(nights) else line.miles
    here = nights[index]["at"]
    options = [
        stay
        for stay in stays
        if before + MIN_DAY_MILES < stay["at"] < after - MIN_DAY_MILES
        and abs(stay["at"] - here) <= around
        and stay["id"] != nights[index]["id"]
    ]
    if sum(stay["kind"] != "town" for stay in options) > 2:
        # Real places will do. Leave out spots on an empty road.
        options = [s for s in options if not s["id"].startswith("mile-")]
    options.sort(key=lambda stay: abs(stay["at"] - here))
    if len(options) > 8:  # One of each kind in a town says enough.
        best: dict[tuple[str, str], dict[str, Any]] = {}
        for stay in options:
            slot = (stay["town"], stay["kind"])
            if slot not in best or _worth(stay) < _worth(best[slot]):
                best[slot] = stay
        options = sorted(best.values(), key=lambda stay: abs(stay["at"] - here))
    return [
        {
            **public_stay(stay),
            "miles": _r(stay["at"] - before),
            "next_miles": _r(after - stay["at"]),
        }
        for stay in options[:8]
    ]


def reach(
    line: Line,
    stays: list[dict[str, Any]],
    prefs: Prefs,
    *,
    here: float,
    miles: float,
    leave: datetime,
) -> dict[str, Any]:
    """Return where tonight could be after so many miles from here.

    One option of each kind, the furthest in reach, preferred kind first. When
    the preferred kind stops well short of the others, the next one ahead is
    named too, so that pushing on a little stays an informed choice.
    """
    ranks = RANKS[prefs.first]
    low, high = here + min(MIN_DAY_MILES, miles / 2), here + miles + 15
    near = [stay for stay in stays if low < stay["at"] <= high]
    options: list[dict[str, Any]] = []
    for kind in ("hotel", "campground", "travel_stop", "town"):
        of_kind = [stay for stay in near if stay["kind"] == kind]
        if of_kind and (kind != "town" or not options):
            furthest_mile = of_kind[-1]["at"]
            options.append(next(s for s in of_kind if s["at"] >= furthest_mile - 0.1))
    options.sort(key=lambda stay: (ranks[stay["kind"]], -stay["at"]))
    furthest = max((stay["at"] for stay in options), default=None)

    def public(stay: dict[str, Any]) -> dict[str, Any]:
        away = stay["at"] - here
        arrive = local(later(leave, line.hours(here, stay["at"])), stay["tz"])
        return {
            **public_stay(stay),
            "miles": _r(away),
            "arrive": arrive.isoformat(),
            "miles_left": _r(line.miles - stay["at"]),
        }

    ahead = None
    if options and furthest is not None:
        best_rank = min(ranks[k] for k in KINDS)
        ahead = next(
            (
                stay
                for stay in stays
                if ranks[stay["kind"]] == best_rank
                and high < stay["at"] <= furthest + 120
            ),
            None,
        )
    return {
        "options": [public(stay) for stay in options],
        "ahead": public(ahead) if ahead else None,
        "home_stretch": line.miles - here <= miles + 15,
        "miles_to_go": _r(line.miles - here),
    }


def progress(
    line: Line,
    nights: list[dict[str, Any]],
    vehicle: Vehicle,
    prefs: Prefs,
    *,
    here: float,
    now: datetime,
    range_miles: float | None,
    planned: Iterable[dict[str, Any]] = (),
) -> dict[str, Any]:
    """Return what is ahead of the van right now."""
    ahead = [stay for stay in nights if stay["at"] > here + 1]
    tonight = ahead[0] if ahead else None
    to = tonight["at"] if tonight else line.miles
    to_tz = tonight["tz"] if tonight else line.end_tz
    fuel = plan_fuel(
        line,
        vehicle,
        start=here,
        range_miles=range_miles,
        nights=[stay["at"] for stay in ahead],
        planned=planned,
    )
    arrive = local(later(now, line.hours(here, to)), to_tz)
    today = local(now, line.tz(here))
    # A gap further on is a note on the plan. One that begins here is urgent.
    stuck = bool(fuel.gaps) and fuel.gaps[0][0] <= here + AT_STOP_MILES
    stop = fuel.stops[0] if fuel.stops and not stuck else None
    closest = None
    if stuck:
        # Even without a plan that holds, say where the next pump is.
        closest = next(
            (
                {
                    **{key: s.get(key) for key in STOP_KEYS},
                    "miles": _r(max(0.0, s["at"] - here)),
                    "in_range": range_miles is None or s["at"] - here < range_miles,
                }
                for s in line.on(line.corridor.stations)
                if s["at"] > here - AT_STOP_MILES
            ),
            None,
        )
    return {
        "at": _r(here),
        "miles_to_go": _r(line.miles - here),
        "next_fuel": _public_stop(stop) if stop else None,
        "fuel_gap_after": _r(here) if stuck else None,
        "closest_fuel": closest,
        "fuel_tight": fuel.tight,
        "stops_ahead": [] if stuck else [_public_stop(s) for s in fuel.stops],
        "tonight": public_stay(tonight) if tonight else None,
        "tonight_miles": _r(max(0.0, to - here)),
        "arrive": arrive.isoformat(),
        "arrive_late": (
            arrive.date() > today.date() or arrive.time() > prefs.latest_arrival
        ),
    }
