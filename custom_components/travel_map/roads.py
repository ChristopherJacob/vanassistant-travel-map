"""A trip over any road: a fetched route read like the usual interstates.

A road service answers with a line, the time each stretch takes and the height
of the road. This module keeps the few kilobytes of that a trip needs, and
gives the planner the same view of it as of the interstates in the corridor
file: towns, clocks, stations and places to stay, each with its mile. Nothing
here touches Home Assistant or the network.
"""

from __future__ import annotations

import bisect
import itertools
import math
import re
from collections import defaultdict
from collections.abc import Iterable, Iterator
from typing import Any

from .atlas import Atlas, cell
from .planner import (
    STOP_FACTOR,
    Endpoint,
    Line,
    PlanError,
    distance_miles,
)

METERS = 1609.344
FEET = 3.28084
KEEP_EVERY_MILES = 0.1
LINE_TOLERANCE_MILES = 0.06
BLIP_MILES = 3.0
TOWN_OFF_MILES = 8.0
SLEEP_OFF_MILES = 4.0
SLEEP_PEOPLE = 3_000
EMPTY_MILES = 40.0
WILD_MILES = 120.0
HOTEL_OFF_MILES = 5.0
CAMP_OFF_MILES = 12.0
TRUCK_STOP_OFF_MILES = 3.0
STATION_OFF_MILES = 1.5
TRUCK_STOP_EVERY = 5.0
STATION_ALONE_MILES = 12.0
PEAK_FEET = 2_500
PEAK_RISE_FEET = 1_200
PEAK_APART_MILES = 40.0
MAX_PEAKS = 8


# --- Reading an answer ------------------------------------------------------


def read_route(
    points: list[list[float]],
    miles: float,
    steps: list[tuple[int, int, float, float, str]],
    atlas: Atlas,
) -> dict[str, Any]:
    """Return what a plan keeps of a fetched route.

    `points` are longitude, latitude and height in metres. Each step is its
    first and last point, its miles, its hours and the name of the road.
    """
    if len(points) < 2 or miles <= 0:
        raise PlanError("no_road", "The road service found no road for that trip.")
    marks = _marks(points, miles, steps)
    line = _simplify(_spread(points, marks))
    clock = [(0.0, 0.0)]
    roads: list[list[Any]] = []
    for first, last, _, hours, name in steps:
        if marks[last] <= clock[-1][0]:
            continue
        clock.append((marks[last], clock[-1][1] + max(0.0, hours)))
        label = _road(name)
        if not label:
            continue
        if roads and roads[-1][0] == label:
            roads[-1][2] = marks[last]
        else:
            roads.append([label, marks[first], marks[last]])
    if clock[-1][1] <= 0:
        clock = [(0.0, 0.0), (marks[-1], miles / 60)]
    return {
        "line": encode(line),
        "miles": round(marks[-1], 2),
        "clock": [[round(mile, 2), round(hours, 4)] for mile, hours in clock],
        "roads": [
            [name, round(a, 1), round(b, 1)] for name, a, b in _main_roads(roads)
        ],
        "states": _states(line, atlas),
        "peaks": _peaks(points, marks),
    }


def _marks(
    points: list[list[float]],
    miles: float,
    steps: list[tuple[int, int, float, float, str]],
) -> list[float]:
    """Return the mile of every point, true to the service's own distances."""
    marks = [0.0]
    for (lon1, lat1, *_), (lon2, lat2, *_) in itertools.pairwise(points):
        marks.append(marks[-1] + distance_miles(lat1, lon1, lat2, lon2))
    spans = [(a, b, long) for a, b, long, _, _ in steps if b > a] or [
        (0, len(points) - 1, miles)
    ]
    out, at = [0.0] * len(marks), 0.0
    for first, last, long in spans:
        drawn = marks[last] - marks[first]
        for i in range(first, last + 1):
            part = (marks[i] - marks[first]) / drawn if drawn else 0.0
            out[i] = at + part * long
        at += long
    # Anything after the last step, or a gap between two, must not run back.
    for i in range(1, len(out)):
        out[i] = max(out[i], out[i - 1])
    return out


def _spread(
    points: list[list[float]], marks: list[float]
) -> list[tuple[float, float, float]]:
    out = [(marks[0], points[0][1], points[0][0])]
    for (lon, lat, *_), mark in zip(points[1:-1], marks[1:-1], strict=True):
        if mark - out[-1][0] >= KEEP_EVERY_MILES:
            out.append((mark, lat, lon))
    out.append((marks[-1], points[-1][1], points[-1][0]))
    return out


def _simplify(
    line: list[tuple[float, float, float]],
) -> list[tuple[float, float, float]]:
    """Drop points the line would pass within a few hundred feet of anyway."""
    keep = {0, len(line) - 1}
    # Cut into pieces first, so that no single pass looks at the whole line.
    cuts = list(range(0, len(line) - 1, 200)) + [len(line) - 1]
    keep.update(cuts)
    todo = list(itertools.pairwise(cuts))
    while todo:
        first, last = todo.pop()
        if last - first < 2:
            continue
        _, lat1, lon1 = line[first]
        _, lat2, lon2 = line[last]
        scale = math.cos(math.radians(lat1))
        dx, dy = (lon2 - lon1) * scale, lat2 - lat1
        size = dx * dx + dy * dy
        far, at = 0.0, first
        for i in range(first + 1, last):
            x, y = (line[i][2] - lon1) * scale, line[i][1] - lat1
            part = min(1.0, max(0.0, (x * dx + y * dy) / size)) if size else 0.0
            away = math.hypot(x - part * dx, y - part * dy)
            if away > far:
                far, at = away, i
        if far * 69 > LINE_TOLERANCE_MILES:
            keep.add(at)
            todo += [(first, at), (at, last)]
    return [line[i] for i in sorted(keep)]


def _road(name: str) -> str:
    """Return a road number such as I-90 or US-93, or nothing for a street."""
    for part in name.replace(";", ",").split(","):
        # Map data is written by anyone, so only a plain number gets through.
        found = re.fullmatch(
            r"([A-Z]{1,6})[ -](\d{1,4}[A-Z]{0,2})( [A-Z]{1,9})?", part.strip()
        )
        if found:
            return f"{found[1]}-{found[2]}"
    return ""


def _main_roads(roads: list[list[Any]]) -> list[list[Any]]:
    """Return the roads worth naming, in order: those a driver stays on."""
    total = sum(b - a for _, a, b in roads)
    long = [road for road in roads if road[2] - road[1] >= max(5.0, total / 60)]
    out: list[list[Any]] = []
    for name, a, b in long:
        if out and out[-1][0] == name:
            out[-1][2] = b
        else:
            out.append([name, a, b])
    return out


def _states(
    line: list[tuple[float, float, float]], atlas: Atlas
) -> list[dict[str, Any]]:
    """Return the states crossed, with the mile of each border."""
    found: list[list[Any]] = []
    state: tuple[str, str] | None = None
    for mile, lat, lon in _every(line, 1.0):
        state = atlas.state_at(lat, lon, state) or state
        if state is None:
            continue
        if found and found[-1][0] == state:
            found[-1][2] = mile
        else:
            found.append([state, mile, mile])
    end = line[-1][0]
    kept: list[list[Any]] = []
    for item in found:
        # A road along a border river seems to cross it again and again.
        if item[2] - item[1] < BLIP_MILES and 0 < item[1] and item[2] < end:
            continue
        if kept and kept[-1][0] == item[0]:
            kept[-1][2] = item[2]
        else:
            kept.append(item)
    if not kept:
        town = atlas.nearest_town(line[0][1], line[0][2])
        kept = [[(town["state"], town["country"]), 0.0, end]]
    kept[0][1], kept[-1][2] = 0.0, end
    for one, two in itertools.pairwise(kept):
        one[2] = two[1]
    return [
        {"state": s, "country": land, "start": round(a, 1), "end": round(b, 1)}
        for (s, land), a, b in kept
    ]


def _every(
    line: list[tuple[float, float, float]], step: float
) -> Iterator[tuple[float, float, float]]:
    for (m1, lat1, lon1), (m2, lat2, lon2) in itertools.pairwise(line):
        parts = max(1, math.ceil((m2 - m1) / step))
        for i in range(parts):
            part = i / parts
            yield (
                m1 + (m2 - m1) * part,
                lat1 + (lat2 - lat1) * part,
                lon1 + (lon2 - lon1) * part,
            )
    yield line[-1]


def _peaks(points: list[list[float]], marks: list[float]) -> list[list[float]]:
    """Return the high points a winter drive should know about.

    One counts when the road climbs well over a thousand feet to it, and drops
    as much again or ends, so a high plain is one place and not twenty.
    """
    if len(points[0]) < 3:
        return []
    tops: list[tuple[float, int]] = []
    low = high = points[0][2] * FEET
    top, climbing = 0, True
    for i, point in enumerate(points):
        feet = point[2] * FEET
        if not climbing:
            low = min(low, feet)
            if feet - low > PEAK_RISE_FEET:
                climbing, high, top = True, feet, i
        elif feet > high:
            high, top = feet, i
        elif high - feet > PEAK_RISE_FEET:
            if high - low > PEAK_RISE_FEET:
                tops.append((high, top))
            climbing, low = False, feet
        elif feet < low:
            low, high, top = feet, feet, i
    if climbing and high - low > PEAK_RISE_FEET:
        tops.append((high, top))
    chosen: list[tuple[float, int]] = []
    for feet, i in sorted(tops, reverse=True):
        if feet >= PEAK_FEET and all(
            abs(marks[i] - marks[j]) >= PEAK_APART_MILES for _, j in chosen
        ):
            chosen.append((feet, i))
    return sorted(
        [
            round(marks[i], 1),
            round(feet, -2),
            round(points[i][1], 4),
            round(points[i][0], 4),
        ]
        for feet, i in chosen[:MAX_PEAKS]
    )


# --- A small way to keep a line ---------------------------------------------


def encode(line: Iterable[tuple[float, float, float]]) -> str:
    """Return miles and points as text, in the usual polyline alphabet."""
    out: list[str] = []
    before = (0, 0, 0)
    for mile, lat, lon in line:
        now = (round(mile * 100), round(lat * 1e5), round(lon * 1e5))
        for new, old in zip(now, before, strict=True):
            value = (new - old) << 1
            value = ~value if value < 0 else value
            while value >= 32:
                out.append(chr((32 | (value & 31)) + 63))
                value >>= 5
            out.append(chr(value + 63))
        before = now
    return "".join(out)


def decode(text: str) -> list[tuple[float, float, float]]:
    """Return the miles and points of an encoded line."""
    values, value, shift = [], 0, 0
    for char in text:
        part = ord(char) - 63
        value |= (part & 31) << shift
        shift += 5
        if part < 32:
            values.append(~(value >> 1) if value & 1 else value >> 1)
            value = shift = 0
    out, mile, lat, lon = [], 0, 0, 0
    for i in range(0, len(values) - 2, 3):
        mile, lat, lon = mile + values[i], lat + values[i + 1], lon + values[i + 2]
        out.append((mile / 100, lat / 1e5, lon / 1e5))
    if len(out) < 2:
        raise PlanError("broken", "The saved route can't be read.")
    return out


# --- The route as the planner sees it ---------------------------------------


class Route:
    """A fetched route with everything known along it.

    It has the parts of a corridor the planner reads. Its miles are trip miles.
    """

    id = "route"

    def __init__(
        self,
        data: dict[str, Any],
        atlas: Atlas,
        stations: Iterable[dict[str, Any]] = (),
        hotels: Iterable[dict[str, Any]] = (),
        known: Iterable[dict[str, Any]] = (),
    ) -> None:
        self.data = data
        self.shape = decode(data["line"])
        self._marks = [point[0] for point in self.shape]
        self.total = float(data["miles"])
        self.name = " and ".join(road[0] for road in data["roads"][:3])
        self._clock = data["clock"]
        self._ticks = [mile for mile, _ in self._clock]
        self._cells: dict[tuple[int, int], list[int]] = defaultdict(list)
        for i, (one, two) in enumerate(itertools.pairwise(self.shape)):
            span = max(abs(two[1] - one[1]), abs(two[2] - one[2]))
            parts = math.ceil(span / 0.1) or 1
            for n in range(parts + 1):
                key = cell(
                    one[1] + (two[1] - one[1]) * n / parts,
                    one[2] + (two[2] - one[2]) * n / parts,
                )
                if not self._cells[key] or self._cells[key][-1] != i:
                    self._cells[key].append(i)
        self._near = {
            (y + dy, x + dx)
            for y, x in self._cells
            for dy in (-1, 0, 1)
            for dx in (-1, 0, 1)
        }
        self.towns = self._towns(atlas)
        self._town_marks = [town["mile"] for town in self.towns]
        self.stations = self._stations(stations)
        self.stays = self._stays(atlas, stations, hotels, list(known))
        self.high_points = [
            {
                "name": self.nearest_town(mile)["name"],
                "feet": feet,
                "lat": lat,
                "lon": lon,
                "mile": mile,
            }
            for mile, feet, lat, lon in data["peaks"]
        ]

    # What a corridor offers

    def nearest_town(self, mile: float) -> dict[str, Any]:
        """Return the town on the route closest to a mile."""
        i = bisect.bisect_left(self._town_marks, mile)
        near = self.towns[max(0, i - 1) : i + 1]
        return min(near, key=lambda town: abs(town["mile"] - mile))

    def position(self, mile: float) -> tuple[float, float]:
        """Return the latitude and longitude of a mile."""
        i = min(max(bisect.bisect_left(self._marks, mile), 1), len(self.shape) - 1)
        (m1, lat1, lon1), (m2, lat2, lon2) = self.shape[i - 1 : i + 1]
        part = min(1.0, max(0.0, (mile - m1) / ((m2 - m1) or 1)))
        return lat1 + (lat2 - lat1) * part, lon1 + (lon2 - lon1) * part

    def project(self, latitude: float, longitude: float) -> tuple[float, float]:
        """Return the nearest mile of the route and the straight miles to it."""
        near = self._look(latitude, longitude)
        if near is not None and near[1] < 10:
            return near
        return self._best(latitude, longitude, range(len(self.shape) - 1))

    def clock(self, mile: float) -> float:
        """Return the hours of driving to a mile, without stops."""
        i = min(max(bisect.bisect_left(self._ticks, mile), 1), len(self._ticks) - 1)
        (m1, h1), (m2, h2) = self._clock[i - 1 : i + 1]
        part = min(1.0, max(0.0, (mile - m1) / ((m2 - m1) or 1)))
        return float(h1 + (h2 - h1) * part)

    # Finding things beside the road

    def _look(self, latitude: float, longitude: float) -> tuple[float, float] | None:
        y, x = cell(latitude, longitude)
        if (y, x) not in self._near:
            return None
        pieces = {
            i
            for dy in (-1, 0, 1)
            for dx in (-1, 0, 1)
            for i in self._cells.get((y + dy, x + dx), ())
        }
        return self._best(latitude, longitude, pieces)

    def _best(
        self, latitude: float, longitude: float, pieces: Iterable[int]
    ) -> tuple[float, float]:
        scale = math.cos(math.radians(latitude))
        best = (math.inf, 0.0, 0.0, 0.0)
        for i in pieces:
            m1, lat1, lon1 = self.shape[i]
            m2, lat2, lon2 = self.shape[i + 1]
            dx, dy = (lon2 - lon1) * scale, lat2 - lat1
            x, y = (longitude - lon1) * scale, latitude - lat1
            size = dx * dx + dy * dy
            part = min(1.0, max(0.0, (x * dx + y * dy) / size)) if size else 0.0
            away = (x - part * dx) ** 2 + (y - part * dy) ** 2
            if away < best[0]:
                best = (away, m1 + (m2 - m1) * part, lat1 + dy * part, 0.0)
                best = (*best[:3], lon1 + (lon2 - lon1) * part)
        return best[1], distance_miles(latitude, longitude, best[2], best[3])

    def _beside(
        self, items: Iterable[dict[str, Any]], off: float
    ) -> list[dict[str, Any]]:
        out = []
        for item in items:
            found = self._look(item["lat"], item["lon"])
            if found is not None and found[1] <= off:
                out.append({**item, "mile": found[0], "off": round(found[1], 1)})
        out.sort(key=lambda item: item["mile"])
        return out

    def _towns(self, atlas: Atlas) -> list[dict[str, Any]]:
        found = self._beside(atlas.towns_in(self._near), TOWN_OFF_MILES)
        for mile in (0.0, self.total):
            town = atlas.nearest_town(*self.position(mile))
            found.append({**town, "mile": mile, "off": 0.0})
        # Suburbs crowd a map and say little. Keep the biggest name every mile.
        slots: dict[int, dict[str, Any]] = {}
        for town in found:
            slot = int(town["mile"] // 2)
            # A big city eight miles away matters less than the town here.
            weight = town["people"] / (1 + town["off"]) ** 2
            if slot not in slots or weight > slots[slot]["weight"]:
                slots[slot] = {**town, "weight": weight}
        towns = sorted(slots.values(), key=lambda town: town["mile"])
        for town in towns:
            town["sleep"] = (
                town["people"] >= SLEEP_PEOPLE and town["off"] <= SLEEP_OFF_MILES
            )
        # Where the country is empty, a small town will have to do.
        marks = [town["mile"] for town in towns if town["sleep"]]
        for town in sorted(towns, key=lambda town: -town["people"]):
            if all(abs(town["mile"] - mark) > EMPTY_MILES for mark in marks):
                town["sleep"] = True
                marks.append(town["mile"])
        return [
            {
                **{k: town[k] for k in ("name", "lat", "lon", "tz", "state", "sleep")},
                "road": "",
                "exit": None,
                "mile": town["mile"],
            }
            for town in towns
        ]

    def _wilds(self, marks: list[float]) -> list[dict[str, Any]]:
        """Return spots to stop where nothing is known for a long way.

        Without these a road through the far north could not be split into
        days at all. They have no place to stay, and the page says so.
        """
        out = []
        for one, two in itertools.pairwise([0.0, *sorted(marks), self.total]):
            if two - one <= WILD_MILES:
                continue
            parts = math.ceil((two - one) / (WILD_MILES / 2))
            for i in range(1, parts):
                mile = one + (two - one) * i / parts
                lat, lon = self.position(mile)
                town = self.nearest_town(mile)
                out.append(
                    {
                        "id": f"mile-{mile:.0f}",
                        "kind": "town",
                        "name": "",
                        "town": f"Near {town['name']}",
                        "state": town["state"],
                        "tz": town["tz"],
                        "road": "",
                        "exit": None,
                        "lat": round(lat, 4),
                        "lon": round(lon, 4),
                        "mile": mile,
                    }
                )
        return out

    def _place(self, item: dict[str, Any]) -> dict[str, Any]:
        town = self.nearest_town(item["mile"])
        city, name = item.get("city"), item.get("town")
        kept = {k: v for k, v in item.items() if k not in ("city", "code", "store")}
        return {
            **kept,
            "town": name or (f"{city}, {town['state']}" if city else town["name"]),
            "state": town["state"],
            "tz": town["tz"],
            "road": "",
            "exit": None,
        }

    def _stations(self, items: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
        """Return truck stops, and other diesel where there is no truck stop."""
        near = self._beside(
            (item for item in items if item["diesel"]), TRUCK_STOP_OFF_MILES
        )
        best: dict[int, dict[str, Any]] = {}
        for item in near:
            slot = int(item["mile"] // TRUCK_STOP_EVERY)
            if item["truck_stop"] and (
                slot not in best or item["off"] < best[slot]["off"]
            ):
                best[slot] = item
        big = sorted(item["mile"] for item in best.values())
        other: dict[int, dict[str, Any]] = {}
        for item in near:
            if item["truck_stop"] or item["off"] > STATION_OFF_MILES:
                continue
            i = bisect.bisect_left(big, item["mile"] - STATION_ALONE_MILES)
            if i < len(big) and big[i] <= item["mile"] + STATION_ALONE_MILES:
                continue
            slot = int(item["mile"] // STATION_ALONE_MILES)
            if slot not in other or item["off"] < other[slot]["off"]:
                other[slot] = item
        return [
            self._place({**item, "dog_area": item["brand"] == "Love's"})
            for item in sorted(
                [*best.values(), *other.values()], key=lambda item: item["mile"]
            )
        ]

    def _stays(
        self,
        atlas: Atlas,
        stations: Iterable[dict[str, Any]],
        hotels: Iterable[dict[str, Any]],
        known: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Return hotels, campgrounds and hookups beside the route.

        A hotel from the checked list brings its own rule for dogs. For any
        other, the page says to call and ask.
        """
        rules = {hotel_code(item): item for item in known if item["kind"] == "hotel"}
        hookups = {
            item["id"].partition("-")[2].split("-")[0]: item
            for item in known
            if item["kind"] == "travel_stop"
        }
        found = []
        for item in self._beside(hotels, HOTEL_OFF_MILES):
            rule = rules.pop(item["code"], None)
            extra = (
                {k: rule[k] for k in ("pet_limit_lb", "pet_fee", "note") if k in rule}
                if rule
                else {"dogs": "ask"}
            )
            found.append({**item, "kind": "hotel", "brand": "Marriott", **extra})
        # Checked hotels the big list doesn't have. Their spot is their exit.
        for item in self._beside(rules.values(), 2.0):
            found.append({**item, "id": f"marriott:{hotel_code(item)}"})
        found += self._beside(atlas.campgrounds, CAMP_OFF_MILES)
        for item in self._beside(
            (s for s in stations if s["store"] in atlas.loves_hookups),
            TRUCK_STOP_OFF_MILES,
        ):
            rule = hookups.get(item["store"], {})
            sites = rule.get("sites") or atlas.loves_hookups[item["store"]]
            found.append(
                {
                    "id": item["id"],
                    "kind": "travel_stop",
                    "brand": "Love's",
                    "name": f"{item['name']}, RV hookups",
                    "city": item["city"],
                    "lat": item["lat"],
                    "lon": item["lon"],
                    "mile": item["mile"],
                    "off": item["off"],
                    "url": item["url"],
                    **({"sites": sites} if sites else {}),
                    **{k: rule[k] for k in ("price", "sewer") if k in rule},
                }
            )
        stays = [self._place(item) for item in found]
        marks = [stay["mile"] for stay in stays]
        marks += [town["mile"] for town in self.towns if town["sleep"]]
        return sorted([*stays, *self._wilds(marks)], key=lambda stay: stay["mile"])


def hotel_code(item: dict[str, Any]) -> str:
    """Return the five letters Marriott knows a hotel by."""
    return str(item.get("url", "")).rstrip("/").rsplit("/", 1)[-1].upper()


class RouteLine(Line):
    """A fetched route as one trip. Mile 0 is the start."""

    def __init__(self, route: Route, start: Endpoint, end: Endpoint) -> None:
        # The parent works its miles out from a corridor. Here they are given.
        self.corridor = route  # type: ignore[assignment]
        self.route = route
        self.start, self.end = start, end
        self._a, self._b = 0.0, route.total
        self.approach = self.leave = 0.0
        self.forward = True
        self.miles = route.total
        if self.miles < 1:
            raise PlanError("same_place", "Pick two different places.")
        self.start_tz = route.nearest_town(0.0)["tz"]
        self.end_tz = route.nearest_town(self.miles)["tz"]

    def clock(self, trip_mile: float) -> float:
        """Return the hours on the road to a trip mile, ordinary stops included."""
        return self.route.clock(trip_mile) * STOP_FACTOR

    def states(self) -> list[dict[str, Any]]:
        """Return the states crossed, with the trip miles of each border."""
        return [dict(state) for state in self.route.data["states"]]
