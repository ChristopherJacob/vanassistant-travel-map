"""The two things Travel Map asks the internet for when it plans a trip.

openrouteservice (HeiGIT, Heidelberg) finds places and roads, with a free key
that belongs to the person. The search text and the ends of a trip go there,
never where the van is, unless a trip starts from it.
All The Places offers lists of truck stops and hotels as open data. Fetching
those says nothing about a trip.

The key is sent in one header and never written to the log or to a page.
"""

from __future__ import annotations

import json
import logging
import re
from asyncio import timeout
from collections.abc import AsyncIterator, Iterator
from datetime import timedelta
from typing import Any

from aiohttp import ClientError, ClientResponse, ClientSession, ClientTimeout

from .atlas import COUNTRIES
from .planner import Endpoint, PlanError

LOGGER = logging.getLogger(__name__)

ORS_URL = "https://api.heigit.org"
LISTS_URL = "https://data.alltheplaces.xyz/runs/history.json"
LISTS_FILE_URL = "https://alltheplaces-data.openaddresses.io/runs/{run}/output/{name}"
AGENT = {"User-Agent": "travel-map-home-assistant"}
MAX_ROUTE_BYTES = 40_000_000
MAX_LIST_BYTES = 150_000_000
SEARCH_LIMIT = 10
# A long list over a phone can take a while. Only silence ends it early.
LIST_TIMEOUT = ClientTimeout(total=1800, sock_connect=30, sock_read=60)
RUN_ID = re.compile(r"\d{4}(-\d{2}){5}")

# Which list says what. The small chains fill the gaps between truck stops.
TRUCK_STOPS = {
    "loves_us": "Love's",
    "pilot_flying_j": "Pilot",
    "travelcenters_of_america_us": "TA",
}
STATIONS = {"maverik": "Maverik", "chevron_us": "Chevron", "shell": "Shell"}
HOTELS = {"marriott_hotels": "Marriott"}
LISTS = {**TRUCK_STOPS, **STATIONS, **HOTELS}
# Brands that take dogs in most of their hotels, so they are named first.
DOG_BRANDS = ("residence inn", "towneplace", "element", "aloft")


class OnlineError(PlanError):
    """Something the road service could not do, in words for the page."""


# --- openrouteservice -------------------------------------------------------


class RoadService:
    """Ask openrouteservice for places and roads."""

    def __init__(self, session: ClientSession, key: str, url: str = ORS_URL) -> None:
        self._session, self._url = session, url
        self._headers = {**AGENT, "Authorization": key}

    async def async_search(
        self, text: str, near: tuple[float, float] | None = None
    ) -> list[dict[str, Any]]:
        """Return towns, addresses, parks and businesses by name."""
        ask = {
            "text": text,
            "boundary.country": ",".join(COUNTRIES),
            "size": str(SEARCH_LIMIT),
        }
        if near:
            # A tenth of a degree is plenty to put nearby results first.
            ask["focus.point.lat"] = f"{near[0]:.1f}"
            ask["focus.point.lon"] = f"{near[1]:.1f}"
        try:
            async with (
                timeout(10),
                self._session.get(
                    f"{self._url}/pelias/v1/autocomplete",
                    params=ask,
                    headers=self._headers,
                ) as response,
            ):
                await _check(response)
                answer = await response.json(content_type=None)
        except OnlineError:
            raise
        except (ClientError, OSError, ValueError) as error:
            raise offline() from error
        return list(read_places(answer))

    async def async_route(self, start: Endpoint, end: Endpoint) -> dict[str, Any]:
        """Return the points, miles and steps of the fastest road."""
        ask = {
            "coordinates": [
                [round(place.longitude, 6), round(place.latitude, 6)]
                for place in (start, end)
            ],
            "elevation": True,
            "instructions": True,
        }
        try:
            async with (
                timeout(90),
                self._session.post(
                    f"{self._url}/openrouteservice/v2/directions/driving-car/geojson",
                    json=ask,
                    headers=self._headers,
                ) as response,
            ):
                await _check(response, start, end)
                body = bytearray()
                async for part in response.content.iter_chunked(65536):
                    body += part
                    if len(body) > MAX_ROUTE_BYTES:
                        raise OnlineError("too_far", "That route is too long.")
        except (ClientError, OSError) as error:
            raise offline() from error
        return {"body": bytes(body)}


def offline() -> OnlineError:
    """Return the words for no internet."""
    return OnlineError(
        "offline",
        "The road service can't be reached. Check the internet and try again.",
    )


async def _check(
    response: ClientResponse,
    start: Endpoint | None = None,
    end: Endpoint | None = None,
) -> None:
    """Turn an error answer into words. Never repeats what was sent."""
    if response.status == 200:
        return
    try:
        answer = json.loads((await response.content.read(20_000)) or b"{}")
        problem = answer.get("error")
        code = problem.get("code") if isinstance(problem, dict) else None
        words = problem.get("message", "") if isinstance(problem, dict) else problem
    except (ValueError, AttributeError):
        code, words = None, ""
    LOGGER.debug("The road service answered %s, code %s", response.status, code)
    if response.status in (401, 403):
        said = str(words).lower()
        if "quota" in said and "unauthori" not in said:
            raise OnlineError(
                "used_up", "Today's free lookups are used up. Try again tomorrow."
            )
        raise OnlineError(
            "bad_key",
            "The road service didn't accept the key, or today's free lookups are "
            "used up. Check the key in Travel Map's settings, or try tomorrow.",
        )
    if response.status == 429:
        raise OnlineError(
            "busy", "That was a lot of lookups at once. Try again in a minute."
        )
    if code == 2010 and start and end:
        # "Could not find routable point within a radius of ... coordinate 1"
        place = end if re.search(r"coordinate 1\b", str(words)) else start
        raise OnlineError(
            "no_road",
            f"There's no road right at {place.name}. Pick a town or address near it.",
        )
    if code == 2004:
        raise OnlineError(
            "too_far",
            "That's farther than the road service plans in one go. Plan it in two "
            "trips.",
        )
    if code in (2009, 2099) or response.status == 404:
        raise OnlineError("no_road", "The road service found no road for that trip.")
    raise OnlineError(
        "service_error", "The road service has a problem. Try again in a few minutes."
    )


def read_places(answer: Any) -> Iterator[dict[str, Any]]:
    """Return the usable places of a search answer."""
    features = answer.get("features") if isinstance(answer, dict) else None
    for feature in features if isinstance(features, list) else ():
        try:
            facts = feature["properties"]
            lon, lat = feature["geometry"]["coordinates"][:2]
            lat, lon = float(lat), float(lon)
            name = str(facts["name"]).strip()
        except (KeyError, TypeError, ValueError):
            continue
        if not name or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            continue
        layer = str(facts.get("layer") or "")
        state = facts.get("region_a") or facts.get("region") or ""
        land = {"USA": "", "US": ""}.get(
            str(facts.get("country_a") or ""), str(facts.get("country") or "")
        )
        town = facts.get("locality") or facts.get("localadmin") or facts.get("county")
        is_town = layer in ("locality", "localadmin", "borough", "neighbourhood")
        where = ", ".join(
            str(part)
            for part in (None if is_town or town == name else town, state, land)
            if part
        )
        yield {
            "name": f"{name}, {state}" if is_town and state else name,
            "short": name,
            "detail": where,
            "kind": "town" if is_town else layer or "place",
            "lat": round(lat, 5),
            "lon": round(lon, 5),
        }


def parse_route(
    body: bytes,
) -> tuple[list[list[float]], float, list[tuple[int, int, float, float, str]]]:
    """Return points, miles and steps from a directions answer. Blocking."""
    try:
        route = json.loads(body)["features"][0]
        points = route["geometry"]["coordinates"]
        facts = route["properties"]
        miles = float(facts["summary"]["distance"]) / 1609.344
        steps = []
        for segment in facts.get("segments", ()):
            for step in segment.get("steps", ()):
                first, last = step["way_points"]
                if 0 <= first < last < len(points):
                    steps.append(
                        (
                            int(first),
                            int(last),
                            float(step["distance"]) / 1609.344,
                            float(step["duration"]) / 3600,
                            str(step.get("name") or ""),
                        )
                    )
        if not steps:
            hours = float(facts["summary"].get("duration", 0)) / 3600
            steps = [(0, len(points) - 1, miles, hours, "")]
        if not all(len(point) >= 2 for point in points) or len(points) < 2:
            raise ValueError("points")
    except (KeyError, IndexError, TypeError, ValueError) as error:
        raise OnlineError(
            "no_road", "The road service gave no usable road for that trip."
        ) from error
    return points, miles, steps


# --- The lists --------------------------------------------------------------


async def async_recent_runs(session: ClientSession, count: int = 6) -> list[str]:
    """Return the newest finished collections, newest first."""
    async with timeout(60), session.get(LISTS_URL, headers=AGENT) as response:
        response.raise_for_status()
        runs = json.loads(await response.read())
    done = [
        str(run["run_id"])
        for run in runs
        if isinstance(run, dict)
        and run.get("output_url")
        and RUN_ID.fullmatch(str(run.get("run_id")))
    ]
    return sorted(done, reverse=True)[:count]


async def async_list(
    session: ClientSession, name: str, runs: list[str]
) -> list[list[Any]]:
    """Return one list from the newest collection that has it."""
    for run in runs:
        found = []
        async with (
            session.get(
                LISTS_FILE_URL.format(run=run, name=f"{name}.geojson"),
                headers=AGENT,
                timeout=LIST_TIMEOUT,
            ) as response,
        ):
            if response.status == 404:
                continue
            response.raise_for_status()
            async for feature in _features(response):
                item = read_item(name, feature)
                if item is not None:
                    found.append(item)
        if found:
            return found
    return []


async def _features(response: ClientResponse) -> AsyncIterator[dict[str, Any]]:
    """Read a long file piece by piece, so it never sits in memory whole."""
    decoder, start = json.JSONDecoder(), re.compile(r'\{\s*"type"\s*:\s*"Feature"')
    text, size, rest = "", 0, b""
    async for part in response.content.iter_chunked(131_072):
        size += len(part)
        if size > MAX_LIST_BYTES:
            raise ClientError("list too long")
        data = rest + part
        # A letter can be cut in two at the end of a piece.
        cut = len(data)
        while cut > max(0, len(data) - 4):
            try:
                text += data[:cut].decode()
                break
            except UnicodeDecodeError:
                cut -= 1
        rest = data[cut:]
        while found := start.search(text):
            try:
                feature, end = decoder.raw_decode(text, found.start())
            except ValueError:
                text = text[found.start() :]
                break
            text = text[end:]
            yield feature
        else:
            text = text[-64:]


def read_item(source: str, feature: dict[str, Any]) -> list[Any] | None:
    """Return the few facts a trip needs from one entry, or None to skip it.

    That is id, name, latitude, longitude, town, web address and, for a hotel,
    whether its brand usually takes dogs.
    """
    try:
        facts = feature["properties"]
        lon, lat = (float(v) for v in feature["geometry"]["coordinates"][:2])
    except (KeyError, TypeError, ValueError):
        return None
    if not (14 < lat < 72 and -170 < lon < -50):
        return None
    country = facts.get("addr:country")
    if country and country not in COUNTRIES:
        return None
    ref = re.sub(
        r"[^\w .-]",
        "",
        str(facts.get("ref") or feature.get("id") or ""),
        flags=re.ASCII,
    ).strip()
    brand, name = LISTS[source], str(facts.get("name") or "").strip()
    if not ref:
        return None
    if source in HOTELS:
        name = re.sub(r"\s+by Marriott\b", "", name)
        words = f"{name} {facts.get('brand') or ''}".lower()
        likely = any(word in words for word in DOG_BRANDS)
        if not name:
            return None
    else:
        if facts.get("shop") and facts.get("amenity") != "fuel" and not _diesel(facts):
            return None  # A repair shop or the store beside the pumps.
        if source in STATIONS and not _diesel(facts):
            return None
        likely = False
        if source == "loves_us":
            name = f"Love's {ref}" if ref.isdigit() else "Love's"
        elif source == "travelcenters_of_america_us":
            name = "Petro" if "petro" in name.lower() else "TA"
        elif source == "pilot_flying_j":
            name = re.sub(r"\s+Travel Cent(er|re)$", "", name) or brand
        else:
            name = brand
    city = str(facts.get("addr:city") or "").strip().title()
    web = str(facts.get("website") or "")
    if not web.startswith("https://") or len(web) > 200:
        web = ""
    return [ref[:60], name[:80], round(lat, 5), round(lon, 5), city[:60], web, likely]


def _diesel(facts: dict[str, Any]) -> bool:
    return any(
        value == "yes" and "diesel" in key.lower() and "bio" not in key.lower()
        for key, value in facts.items()
        if key.startswith("fuel:")
    )


REFRESH_EVERY = timedelta(days=90)
RETRY_AFTER = timedelta(hours=6)
LOOK_AGAIN_AFTER = timedelta(days=7)
