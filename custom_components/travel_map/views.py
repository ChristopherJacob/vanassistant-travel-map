"""Authenticated export download endpoint."""

import re

from aiohttp import web
from homeassistant.components.http import KEY_HASS, require_admin
from homeassistant.core import HomeAssistant
from homeassistant.helpers.http import HomeAssistantView

from .const import DATA_STORE, DOMAIN, EXPORT_URL, MAX_EXPORT_POINTS
from .exports import build_html_export, build_pdf_export, build_png_export
from .history import async_get_route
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
        store: TripStore = hass.data[DOMAIN][DATA_STORE]
        trip = await store.async_get(trip_id)
        if trip is None:
            raise web.HTTPNotFound(text="Trip not found")
        if export_format not in {"html", "png", "pdf"}:
            raise web.HTTPNotFound(text="Unknown export format")

        route = await async_get_route(
            hass, trip.entity_id, trip.start, trip.end
        )
        if len(route.points) < 2:
            raise web.HTTPGone(
                text="The selected route is no longer available in Recorder history."
            )
        rendered = simplify_route(route.points, MAX_EXPORT_POINTS)
        stem = safe_filename(trip.name)
        headers = {
            "Content-Disposition": f'attachment; filename="{stem}.{export_format}"'
        }

        if export_format == "html":
            return web.Response(
                text=build_html_export(
                    trip.name, rendered, route.distance_meters
                ),
                content_type="text/html",
                headers=headers,
            )

        try:
            png = await hass.async_add_executor_job(build_png_export, rendered)
            if export_format == "png":
                return web.Response(
                    body=png, content_type="image/png", headers=headers
                )
            pdf = await hass.async_add_executor_job(
                build_pdf_export,
                trip.name,
                trip.start,
                trip.end,
                route.distance_meters,
                len(route.points),
                len(rendered),
                png,
            )
        except Exception as error:
            raise web.HTTPServiceUnavailable(
                text="Map tiles could not be retrieved; try the export again."
            ) from error
        return web.Response(
            body=pdf, content_type="application/pdf", headers=headers
        )


def async_register_view(hass: HomeAssistant) -> None:
    """Register the authenticated export endpoint."""
    hass.http.register_view(TravelMapExportView)
