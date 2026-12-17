"""Authenticated export download endpoint."""

import re
from datetime import UTC

from aiohttp import web
from homeassistant.components.http import KEY_HASS, require_admin
from homeassistant.core import HomeAssistant
from homeassistant.helpers.http import HomeAssistantView
from homeassistant.util import dt as dt_util

from .archive import async_get_trip_route
from .const import DATA_STORE, DOMAIN, EXPORT_URL, MAX_EXPORT_POINTS
from .exports import (
    build_basemap,
    build_html_export,
    build_pdf_export,
    build_png_export,
)
from .history import (
    HistoryPurgedError,
    TooManyRoutePointsError,
)
from .route import simplify_route
from .trip_store import TripStore


def safe_filename(name: str) -> str:
    """Convert a user trip name into a safe download stem."""
    value = re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-")
    return value or "trip"


class TravelMapExportView(HomeAssistantView):
    """Generate one saved trip artifact on demand."""

    url = f"{EXPORT_URL}/{{trip_id}}/{{export_format}}"
    name = "api:travel_map:export"
    requires_auth = True

    @require_admin
    async def get(
        self,
        request: web.Request,
        trip_id: str,
        export_format: str,
    ) -> web.Response:
        """Stream an HTML, PNG, or PDF download."""
        hass: HomeAssistant = request.app[KEY_HASS]
        store: TripStore | None = hass.data.get(DOMAIN, {}).get(DATA_STORE)
        if store is None:
            raise web.HTTPServiceUnavailable(text="Travel Map is not loaded")
        trip = await store.async_get(trip_id)
        if trip is None:
            raise web.HTTPNotFound(text="Trip not found")
        if export_format not in {"html", "png", "pdf"}:
            raise web.HTTPNotFound(text="Unknown export format")

        try:
            route = await async_get_trip_route(hass, store, trip)
        except HistoryPurgedError as error:
            raise web.HTTPGone(
                text="This trip's route was purged from Recorder before it was saved."
            ) from error
        except TooManyRoutePointsError as error:
            raise web.HTTPUnprocessableEntity(
                text="This trip contains more than 300,000 states."
            ) from error
        except Exception as error:
            raise web.HTTPServiceUnavailable(
                text="The trip's route could not be read; check the Home Assistant logs."
            ) from error
        rendered = await hass.async_add_executor_job(
            simplify_route, route.points, MAX_EXPORT_POINTS
        )
        stem = safe_filename(trip.name)
        timezone = dt_util.get_time_zone(hass.config.time_zone) or UTC
        local_start = trip.start.astimezone(timezone)
        local_end = trip.end.astimezone(timezone)
        headers = {
            "Content-Disposition": f'attachment; filename="{stem}.{export_format}"'
        }

        if export_format == "html":
            try:
                basemap = await hass.async_add_executor_job(build_basemap, rendered)
            except Exception as error:
                raise web.HTTPServiceUnavailable(
                    text="Map tiles could not be retrieved; try the export again."
                ) from error
            return web.Response(
                text=build_html_export(
                    trip.name,
                    rendered,
                    basemap,
                    route.distance_meters,
                    local_start,
                    local_end,
                    len(route.points),
                    len(rendered),
                ),
                content_type="text/html",
                headers=headers,
            )

        try:
            png = await hass.async_add_executor_job(
                build_png_export,
                rendered,
                trip.name,
                local_start,
                local_end,
                route.distance_meters,
                len(route.points),
                len(rendered),
            )
        except Exception as error:
            raise web.HTTPServiceUnavailable(
                text="Map tiles could not be retrieved; try the export again."
            ) from error
        if export_format == "png":
            return web.Response(
                body=png, content_type="image/png", headers=headers
            )
        try:
            pdf = await hass.async_add_executor_job(
                build_pdf_export,
                trip.name,
                local_start,
                local_end,
                route.distance_meters,
                len(route.points),
                len(rendered),
                png,
            )
        except Exception as error:
            raise web.HTTPServiceUnavailable(
                text="The PDF could not be rendered; try the export again."
            ) from error
        return web.Response(
            body=pdf, content_type="application/pdf", headers=headers
        )


def async_register_view(hass: HomeAssistant) -> None:
    """Register the authenticated export endpoint."""
    hass.http.register_view(TravelMapExportView)
