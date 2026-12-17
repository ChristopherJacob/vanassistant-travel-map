"""Tests for downloadable trip artifacts."""

from datetime import UTC, datetime
from io import BytesIO
from unittest.mock import patch

from PIL import Image

from custom_components.travel_map.exports import (
    Basemap,
    build_basemap,
    build_html_export,
    build_pdf_export,
    build_png_export,
)
from custom_components.travel_map.models import RoutePoint


def fixture_route() -> list[RoutePoint]:
    """Return a deterministic two-point route."""
    return [
        RoutePoint(datetime(2026, 8, 1, tzinfo=UTC), 35.0, -82.0),
        RoutePoint(datetime(2026, 8, 2, tzinfo=UTC), 35.1, -82.1),
    ]


def test_html_export_embeds_route_and_escapes_trip_name() -> None:
    """User text cannot break out of the generated document."""
    route = fixture_route()
    document = build_html_export(
        'Blue <script>alert("x")</script>',
        route,
        Basemap(b"map", (34.0, -83.0), (36.0, -81.0)),
        1234.0,
        route[0].timestamp,
        route[-1].timestamp,
        12,
        2,
    )

    assert "&lt;script&gt;" in document
    assert '<script>alert("x")</script>' not in document
    assert "[35.0, -82.0]" in document
    assert "OpenStreetMap</a> contributors" in document
    assert "12 recorded / 2 rendered points" in document
    assert "Start" in document and "Finish" in document
    assert "integrity=\"sha256-20nQC" in document


def test_html_export_needs_no_map_server() -> None:
    """A page on disk cannot send the Referer that OpenStreetMap requires."""
    document = build_html_export(
        "Trip",
        fixture_route(),
        Basemap(b"map", (34.0, -83.0), (36.0, -81.0)),
        1234.0,
    )

    assert "tile.openstreetmap.org" not in document
    assert "'data:image/png;base64,bWFw',[[34.0, -83.0], [36.0, -81.0]]" in document


def test_basemap_covers_the_route_without_drawing_it() -> None:
    """The HTML page draws its own route over a clean background."""
    tile = BytesIO()
    Image.new("RGB", (256, 256), "white").save(tile, format="PNG")
    with patch("staticmap.StaticMap.get", return_value=(200, tile.getvalue())):
        basemap = build_basemap(fixture_route())

    image = Image.open(BytesIO(basemap.png))
    assert image.size == (1600, 900)
    assert image.convert("RGB").getextrema() == ((255, 255),) * 3
    assert basemap.south_west[0] < 35.0 and basemap.north_east[0] > 35.1
    assert basemap.south_west[1] < -82.1 and basemap.north_east[1] > -82.0


def test_png_export_returns_a_real_png() -> None:
    """Static renderer output is serialized as PNG bytes."""
    image = Image.new("RGB", (1200, 800), "white")
    with patch("staticmap.StaticMap.render", return_value=image):
        route = fixture_route()
        payload = build_png_export(
            route,
            "Blue Ridge",
            route[0].timestamp,
            route[-1].timestamp,
            1234.0,
            12,
            2,
        )

    assert payload.startswith(b"\x89PNG\r\n\x1a\n")
    assert Image.open(BytesIO(payload)).size == (1600, 1000)


def test_pdf_export_returns_a_real_pdf() -> None:
    """Printable exports include a valid PDF document."""
    image = Image.new("RGB", (1200, 800), "white")
    with patch("staticmap.StaticMap.render", return_value=image):
        png = build_png_export(fixture_route())
    payload = build_pdf_export(
        "Blue Ridge",
        fixture_route()[0].timestamp,
        fixture_route()[-1].timestamp,
        1234.0,
        2,
        2,
        png,
    )

    assert payload.startswith(b"%PDF")
