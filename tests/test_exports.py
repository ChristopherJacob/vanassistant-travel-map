"""Tests for downloadable trip artifacts."""

from datetime import UTC, datetime
from unittest.mock import patch

from PIL import Image

from custom_components.travel_map.exports import (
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
    document = build_html_export(
        'Blue <script>alert("x")</script>', fixture_route(), 1234.0
    )

    assert "&lt;script&gt;" in document
    assert '<script>alert("x")</script>' not in document
    assert "[35.0, -82.0]" in document
    assert "OpenStreetMap contributors" in document


def test_png_export_returns_a_real_png() -> None:
    """Static renderer output is serialized as PNG bytes."""
    image = Image.new("RGB", (1200, 800), "white")
    with patch("staticmap.StaticMap.render", return_value=image):
        payload = build_png_export(fixture_route())

    assert payload.startswith(b"\x89PNG\r\n\x1a\n")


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
