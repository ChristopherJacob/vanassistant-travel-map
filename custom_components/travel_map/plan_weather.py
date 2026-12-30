"""Forecasts for a planned trip.

The US National Weather Service covers the States. Open-Meteo covers Canada and
Mexico. Both are free and results may be kept. Only the coordinates of nights
and passes on the way are sent, never the van's position or the trip's ends.
"""

from __future__ import annotations

import logging
from asyncio import timeout
from datetime import datetime, timedelta
from typing import Any

from aiohttp import ClientError, ClientResponseError, ClientSession
from homeassistant.util import dt as dt_util

LOGGER = logging.getLogger(__name__)

NWS_URL = "https://api.weather.gov"
OPEN_METEO_URL = "https://api.open-meteo.com"
HEADERS = {
    "User-Agent": "travel-map-home-assistant",
    "Accept": "application/geo+json",
}
HORIZON = timedelta(days=6, hours=18)
SNOW_WORDS = ("snow", "sleet", "ice", "icy", "freezing", "blizzard", "wintry", "flurr")


def places_to_check(plan: dict[str, Any]) -> list[dict[str, Any]]:
    """Return each night's town and each high point, with when it matters."""
    out = []
    for index, stay in enumerate(plan["nights"]):
        out.append(
            {
                "key": f"night:{stay['town']}",
                "name": stay["town"],
                "kind": "night",
                "lat": stay["lat"],
                "lon": stay["lon"],
                "from": plan["days"][index]["arrive"],
                "to": plan["days"][index + 1]["leave"],
            }
        )
    for point in plan["high_points"]:
        this = next(
            (d for d in plan["days"] if d["from"] <= point["at"] <= d["to"]), None
        )
        if this is None:
            continue
        # The day's own hours, shared out over its miles.
        part = (point["at"] - this["from"]) / ((this["to"] - this["from"]) or 1)
        cross = datetime.fromisoformat(this["leave"]) + timedelta(
            hours=this["hours"] * part
        )
        out.append(
            {
                "key": f"pass:{point['name']}",
                "name": point["name"],
                "kind": "pass",
                "feet": point["feet"],
                "lat": point["lat"],
                "lon": point["lon"],
                "from": (cross - timedelta(hours=1)).isoformat(),
                "to": (cross + timedelta(hours=2)).isoformat(),
            }
        )
    return out


def summarize(place: dict[str, Any], periods: list[dict[str, Any]]) -> dict | None:
    """Return the coldest hour and any snow while the van is there."""
    start = datetime.fromisoformat(place["from"])
    end = datetime.fromisoformat(place["to"])
    hours = []
    for period in periods:
        try:
            one = datetime.fromisoformat(period["startTime"])
            two = datetime.fromisoformat(period["endTime"])
            if one < end and two > start:
                hours.append((float(period["temperature"]), period))
        except (KeyError, TypeError, ValueError):
            continue
    if not hours:
        return None
    snowy = [
        period
        for _, period in hours
        if any(
            word in str(period.get("shortForecast", "")).lower().split()
            or (len(word) > 3 and word in str(period.get("shortForecast", "")).lower())
            for word in SNOW_WORDS
        )
    ]
    low = min(hours, key=lambda hour: hour[0])
    shown = snowy[0] if snowy else low[1]
    chance = (shown.get("probabilityOfPrecipitation") or {}).get("value")
    return {
        "key": place["key"],
        "name": place["name"],
        "kind": place["kind"],
        "feet": place.get("feet"),
        "low": round(low[0]),
        "unit": str(low[1].get("temperatureUnit", "F"))[:1],
        "text": str(shown.get("shortForecast", ""))[:80],
        "snow": bool(snowy),
        "chance": chance if isinstance(chance, int | float) else None,
        "from": place["from"],
        "to": place["to"],
    }


async def _get(session: ClientSession, url: str) -> dict[str, Any]:
    async with (
        timeout(20),
        session.get(url, headers=HEADERS, allow_redirects=True) as response,
    ):
        response.raise_for_status()
        data = await response.json(content_type=None)
    if not isinstance(data, dict):
        raise TypeError("unexpected answer")
    return data


WMO_WORDS = {
    0: "Clear",
    1: "Mostly clear",
    2: "Partly cloudy",
    3: "Cloudy",
    45: "Fog",
    48: "Freezing fog",
    51: "Drizzle",
    53: "Drizzle",
    55: "Drizzle",
    56: "Freezing drizzle",
    57: "Freezing drizzle",
    61: "Light rain",
    63: "Rain",
    65: "Heavy rain",
    66: "Freezing rain",
    67: "Freezing rain",
    71: "Light snow",
    73: "Snow",
    75: "Heavy snow",
    77: "Snow",
    80: "Rain showers",
    81: "Rain showers",
    82: "Heavy showers",
    85: "Snow showers",
    86: "Heavy snow showers",
    95: "Thunderstorms",
    96: "Thunderstorms",
    99: "Thunderstorms",
}


async def _elsewhere(
    session: ClientSession, place: dict[str, Any]
) -> list[dict[str, Any]]:
    """Return the hours of a place outside the States, in the same form."""
    answer = await _get(
        session,
        f"{OPEN_METEO_URL}/v1/forecast?latitude={place['lat']:.3f}"
        f"&longitude={place['lon']:.3f}"
        "&hourly=temperature_2m,weather_code,precipitation_probability"
        "&temperature_unit=fahrenheit&timeformat=unixtime&timezone=UTC&forecast_days=7",
    )
    hours = answer["hourly"]
    out = []
    for when, degrees, code, chance in zip(
        hours["time"],
        hours["temperature_2m"],
        hours["weather_code"],
        hours["precipitation_probability"],
        strict=True,
    ):
        if degrees is None or code is None:
            continue
        start = dt_util.utc_from_timestamp(when)
        out.append(
            {
                "startTime": start.isoformat(),
                "endTime": (start + timedelta(hours=1)).isoformat(),
                "temperature": degrees,
                "temperatureUnit": "F",
                "shortForecast": WMO_WORDS.get(int(code), ""),
                "probabilityOfPrecipitation": {"value": chance},
            }
        )
    return out


async def _periods(
    session: ClientSession, place: dict[str, Any], base: str
) -> list[dict[str, Any]]:
    try:
        point = await _get(
            session, f"{base}/points/{place['lat']:.4f},{place['lon']:.4f}"
        )
    except ClientResponseError as error:
        if error.status != 404:
            raise
        return await _elsewhere(session, place)  # Not in the States.
    url = str(point["properties"]["forecastHourly"])
    if not url.startswith(f"{base}/"):
        raise ValueError("unexpected forecast address")
    hourly = await _get(session, url)
    periods = hourly["properties"]["periods"]
    if not isinstance(periods, list):
        raise TypeError("unexpected answer")
    return periods


async def async_forecast(
    session: ClientSession, plan: dict[str, Any], base: str = NWS_URL
) -> dict[str, dict[str, Any]]:
    """Return a summary for every place that a forecast already covers.

    A place that fails is left out, so its last known forecast stays in use.
    """
    now = dt_util.utcnow()
    found: dict[str, dict[str, Any]] = {}
    for place in places_to_check(plan):
        if (
            datetime.fromisoformat(place["to"]) < now
            or datetime.fromisoformat(place["from"]) > now + HORIZON
        ):
            continue
        try:
            summary = summarize(place, await _periods(session, place, base))
        except (ClientError, TimeoutError, KeyError, TypeError, ValueError) as error:
            LOGGER.debug("No forecast for %s: %s", place["name"], error)
            continue
        if summary:
            found[place["key"]] = {**summary, "fetched": now.isoformat()}
    return found
