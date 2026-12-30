"""Truck stops and hotels of North America, kept on disk and renewed quarterly.

The lists are open data (All The Places, CC0), read from the chains' own store
finders. A trip needs them without the internet, so they are fetched once and
stay until newer ones arrive. A list that comes back empty or broken never
replaces a good one.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from aiohttp import ClientError
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from . import online
from .const import DOMAIN

LOGGER = logging.getLogger(__name__)

STORE_KEY = f"{DOMAIN}.places"
STORE_VERSION = 1


class PlaceLists:
    """The stored lists, as the route builder wants them."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._store = Store[dict[str, Any]](
            hass, STORE_VERSION, STORE_KEY, atomic_writes=True
        )
        self._data: dict[str, Any] = {"ages": {}, "lists": {}}
        self._next: datetime | None = None
        self.busy = False
        self.stations: list[dict[str, Any]] = []
        self.hotels: list[dict[str, Any]] = []

    async def async_load(self) -> None:
        """Read the lists from disk."""
        saved = await self._store.async_load()
        if isinstance(saved, dict) and isinstance(saved.get("lists"), dict):
            self._data = {"ages": saved.get("ages") or {}, "lists": saved["lists"]}
        await self.hass.async_add_executor_job(self._unpack)

    @property
    def ready(self) -> bool:
        """Return whether there are truck stops to plan with."""
        return bool(self.stations)

    @property
    def fetched(self) -> str | None:
        """Return when the oldest list was renewed."""
        return min(self._data["ages"].values(), default=None)

    def _unpack(self) -> None:
        stations, hotels = [], []
        for source, items in self._data["lists"].items():
            if source not in online.LISTS:
                continue
            brand = online.LISTS[source]
            try:
                for ref, name, lat, lon, city, web, likely in items:
                    item = {
                        "id": f"{source.split('_')[0]}:{ref}",
                        "name": name,
                        "brand": brand,
                        "lat": lat,
                        "lon": lon,
                        "url": web,
                        "city": city,
                    }
                    if source in online.HOTELS:
                        hotels.append(
                            {**item, "code": ref.upper(), "dogs_likely": likely}
                        )
                    else:
                        stations.append(
                            {
                                **item,
                                "store": ref if source == "loves_us" else "",
                                "diesel": True,
                                "truck_stop": source in online.TRUCK_STOPS,
                            }
                        )
            except (TypeError, ValueError):
                LOGGER.warning("The stored %s list can't be read", source)
        self.stations, self.hotels = stations, hotels

    def _stale(self, now: datetime) -> list[str]:
        """Return the lists that are missing or a few months old."""
        ages = self._data["ages"]
        return [
            name
            for name in online.LISTS
            if name not in ages
            or abs(now - datetime.fromisoformat(ages[name])) > online.REFRESH_EVERY
        ]

    def due(self, now: datetime) -> bool:
        """Return whether it's time to fetch something."""
        if self.busy or (self._next and now < self._next):
            return False
        return bool(self._stale(now))

    async def async_refresh(self) -> bool:
        """Fetch what is missing or old and keep what came. Report any change."""
        if self.busy:
            return False
        self.busy = True
        changed = False
        wait = online.RETRY_AFTER
        try:
            session = async_get_clientsession(self.hass)
            runs = await online.async_recent_runs(session)
            for name in self._stale(dt_util.utcnow()):
                try:
                    items = await online.async_list(session, name, runs)
                except (ClientError, OSError, ValueError) as error:
                    LOGGER.debug("The %s list didn't come: %s", name, error)
                    continue
                if items and len(items) > len(self._data["lists"].get(name, ())) / 2:
                    # Kept at once, so a restart doesn't begin all over.
                    self._data = {
                        "lists": {**self._data["lists"], name: items},
                        "ages": {
                            **self._data["ages"],
                            name: dt_util.utcnow().isoformat(),
                        },
                    }
                    await self._store.async_save(self._data)
                    changed = True
                else:
                    wait = online.LOOK_AGAIN_AFTER  # It was there, but no good.
        except (ClientError, OSError, ValueError, TypeError) as error:
            LOGGER.debug("No lists this time: %s", error)
        finally:
            self.busy = False
            self._next = dt_util.utcnow() + wait
        if changed:
            await self.hass.async_add_executor_job(self._unpack)
        return changed
