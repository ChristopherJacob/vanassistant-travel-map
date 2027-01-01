"""Towns, borders and campgrounds of the US, Canada and Mexico, on disk.

One small file (GeoNames towns, Natural Earth borders, KOA's own list) names
places, tells the clock and the state, and finds a town without the internet.
Nothing here touches Home Assistant or the network.
"""

from __future__ import annotations

import gzip
import json
import math
import re
import unicodedata
from collections import defaultdict
from pathlib import Path
from typing import Any

from .planner import distance_miles

ATLAS_FILE = Path(__file__).with_name("north_america.json.gz")
COUNTRIES = {"US": "", "CA": "Canada", "MX": "Mexico"}
COUNTRY_WORDS = {
    "usa": "US",
    "us": "US",
    "united states": "US",
    "canada": "CA",
    "mexico": "MX",
}
STATE_WORDS = {
    "alabama": "AL",
    "alaska": "AK",
    "arizona": "AZ",
    "arkansas": "AR",
    "california": "CA",
    "colorado": "CO",
    "connecticut": "CT",
    "delaware": "DE",
    "florida": "FL",
    "georgia": "GA",
    "hawaii": "HI",
    "idaho": "ID",
    "illinois": "IL",
    "indiana": "IN",
    "iowa": "IA",
    "kansas": "KS",
    "kentucky": "KY",
    "louisiana": "LA",
    "maine": "ME",
    "maryland": "MD",
    "massachusetts": "MA",
    "michigan": "MI",
    "minnesota": "MN",
    "mississippi": "MS",
    "missouri": "MO",
    "montana": "MT",
    "nebraska": "NE",
    "nevada": "NV",
    "ohio": "OH",
    "oklahoma": "OK",
    "oregon": "OR",
    "pennsylvania": "PA",
    "tennessee": "TN",
    "texas": "TX",
    "utah": "UT",
    "vermont": "VT",
    "virginia": "VA",
    "washington": "WA",
    "wisconsin": "WI",
    "wyoming": "WY",
    "alberta": "AB",
    "manitoba": "MB",
    "newfoundland": "NL",
    "nunavut": "NU",
    "ontario": "ON",
    "quebec": "QC",
    "saskatchewan": "SK",
    "yukon": "YT",
    "chiapas": "CHIS",
    "chihuahua": "CHIH",
    "coahuila": "COAH",
    "durango": "DGO",
    "guanajuato": "GTO",
    "guerrero": "GRO",
    "jalisco": "JAL",
    "michoacan": "MICH",
    "nayarit": "NAY",
    "oaxaca": "OAX",
    "queretaro": "QRO",
    "sinaloa": "SIN",
    "sonora": "SON",
    "tamaulipas": "TAMPS",
    "veracruz": "VER",
    "yucatan": "YUC",
    "zacatecas": "ZAC",
    "new hampshire": "NH",
    "new jersey": "NJ",
    "new mexico": "NM",
    "new york": "NY",
    "north carolina": "NC",
    "north dakota": "ND",
    "rhode island": "RI",
    "south carolina": "SC",
    "south dakota": "SD",
    "west virginia": "WV",
    "british columbia": "BC",
    "new brunswick": "NB",
    "nova scotia": "NS",
    "prince edward island": "PE",
    "northwest territories": "NT",
    "baja california": "BC",
    "baja california sur": "BCS",
    "nuevo leon": "NL",
    "quintana roo": "QROO",
    "san luis potosi": "SLP",
}


def plain(text: str) -> str:
    """Return a name without accents, punctuation or long forms, for matching."""
    text = unicodedata.normalize("NFD", text)
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    text = re.sub(r"[^\w]+", " ", text).strip()
    return re.sub(r"\bfort\b", "ft", re.sub(r"\bsaint\b", "st", text))


def cell(latitude: float, longitude: float) -> tuple[int, int]:
    """Return the quarter-degree square a point is in."""
    return math.floor(latitude * 4), math.floor(longitude * 4)


class Atlas:
    """Everything in the bundled file, ready to look up."""

    def __init__(self, data: dict[str, Any]) -> None:
        zones = data["zones"]
        self.updated: str = data["updated"]
        self.towns: list[dict[str, Any]] = []
        self._words: list[tuple[str, str, str]] = []
        self._cells: dict[tuple[int, int], list[dict[str, Any]]] = defaultdict(list)
        for name, state, country, lat, lon, people, zone in data["towns"]:
            town = {
                "name": f"{name}, {state}",
                "state": state,
                "country": country,
                "lat": lat,
                "lon": lon,
                "people": people,
                "tz": zones[zone],
            }
            self.towns.append(town)
            self._words.append((plain(name), state, country))
            self._cells[cell(lat, lon)].append(town)
        self._borders = []
        for state, country, rings in data["borders"]:
            for ring in rings:
                lats, lons = ring[0::2], ring[1::2]
                box = (min(lats), max(lats), min(lons), max(lons))
                self._borders.append((state, country, box, lats, lons))
        self.campgrounds = [
            {
                "id": f"koa:{slug}",
                "kind": "campground",
                "brand": "KOA",
                "name": name,
                "town": f"{city}, {state}" if city else "",
                "lat": lat,
                "lon": lon,
                "url": f"https://koa.com/campgrounds/{slug}/",
                "season": season,
                "about": bool(near),
            }
            for slug, name, city, state, lat, lon, season, near in data["koas"]
        ]
        self.loves_hookups = {
            str(store): sites for store, sites in data["loves_hookups"]
        }

    @classmethod
    def load(cls, path: Path = ATLAS_FILE) -> Atlas:
        """Read the file. Blocking: call it in an executor."""
        return cls(json.loads(gzip.decompress(path.read_bytes())))

    def nearest_town(self, latitude: float, longitude: float) -> dict[str, Any]:
        """Return the closest town, however far away it is."""
        y, x = cell(latitude, longitude)

        def away(town: dict[str, Any]) -> float:
            return distance_miles(latitude, longitude, town["lat"], town["lon"])

        for reach in (1, 3, 8):
            near = [
                town
                for dy in range(-reach, reach + 1)
                for dx in range(-reach, reach + 1)
                for town in self._cells.get((y + dy, x + dx), ())
            ]
            if near:
                return min(near, key=away)
        return min(self.towns, key=away)

    def towns_in(self, cells: set[tuple[int, int]]) -> list[dict[str, Any]]:
        """Return the towns in a set of quarter-degree squares."""
        return [town for key in cells for town in self._cells.get(key, ())]

    def state_at(
        self,
        latitude: float,
        longitude: float,
        guess: tuple[str, str] | None = None,
    ) -> tuple[str, str] | None:
        """Return the state, province or Mexican state a point is in, and its country.

        `guess` is tried first, because the next point of a road is nearly
        always in the state of the last one. None means open water.
        """
        for wanted in (True, False) if guess else (False,):
            for state, country, box, lats, lons in self._borders:
                if (
                    (guess is not None and (state or guess[0], country) == guess)
                    is wanted
                    and box[0] <= latitude <= box[1]
                    and box[2] <= longitude <= box[3]
                    and _inside(latitude, longitude, lats, lons)
                ):
                    if country == "MX":
                        town = self.nearest_town(latitude, longitude)
                        return (
                            (town["state"], "MX") if town["country"] == "MX" else guess
                        )
                    return state, country
        return None

    def search(self, text: str, limit: int = 8) -> list[dict[str, Any]]:
        """Return towns by name, biggest and best match first.

        "Portland", "Portland ME" and "Portland, Maine" all work.
        """
        wanted = plain(text)
        if len(wanted) < 2:
            return []
        ways: list[tuple[str, str | None, str | None, float]] = [
            (wanted, None, None, 0.0)
        ]
        words = wanted.split()
        for count in range(1, min(3, len(words) - 1) + 1):
            tail, head = " ".join(words[-count:]), " ".join(words[:-count])
            if tail in COUNTRY_WORDS:
                ways.append((head, None, COUNTRY_WORDS[tail], 1.5))
            if tail in STATE_WORDS:
                ways.append((head, STATE_WORDS[tail], None, 1.5))
            elif count == 1:
                if len(tail) <= 5:
                    ways.append((head, tail.upper(), None, 1.5))
                if len(tail) > 1:
                    ways += [
                        (head, state, None, 0.0)
                        for word, state in STATE_WORDS.items()
                        if word.startswith(tail)
                    ]
        hits = []
        for index, (name, state, country) in enumerate(self._words):
            best = 9.0
            for want, only, land, sure in ways:
                if (only and state != only) or (land and country != land):
                    continue
                if name == want:
                    rank = 0.0
                elif name.startswith(want):
                    rank = 1.0
                elif f" {want}" in name:
                    rank = 2.0
                else:
                    continue
                best = min(best, rank - sure)
            if best < 9:
                hits.append((best * 4 + math.log2(index + 2), index))
        return [self.towns[index] for _, index in sorted(hits)[:limit]]


def _inside(
    latitude: float, longitude: float, lats: list[float], lons: list[float]
) -> bool:
    found = False
    last = len(lats) - 1
    for i, lat in enumerate(lats):
        if (lat > latitude) != (lats[last] > latitude) and longitude < (
            lons[last] - lons[i]
        ) * (latitude - lat) / (lats[last] - lat) + lons[i]:
            found = not found
        last = i
    return found
