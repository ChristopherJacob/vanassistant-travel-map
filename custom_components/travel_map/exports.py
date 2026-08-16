"""Generate downloadable trip maps."""

import json
from datetime import datetime
from html import escape
from io import BytesIO

from PIL import ImageDraw
from reportlab.lib.pagesizes import landscape, letter
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas
from staticmap import CircleMarker, Line, StaticMap

from .models import RoutePoint

TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
USER_AGENT = (
    "VanAssistantTravelMap/0.1 "
    "(+https://github.com/cjacob/vanassistant-travel-map)"
)


def build_html_export(
    name: str,
    points: list[RoutePoint],
    route_distance_meters: float,
) -> str:
    """Return an interactive standalone HTML map."""
    safe_name = escape(name)
    coordinates = [[point.latitude, point.longitude] for point in points]
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{safe_name}</title>
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
<style>html,body,#map{{height:100%;margin:0}}.summary{{position:absolute;z-index:1000;top:12px;left:50px;background:white;padding:10px 14px;border-radius:8px;box-shadow:0 2px 10px #0004;font:14px system-ui}}h1{{font-size:17px;margin:0 0 4px}}</style></head>
<body><div class="summary"><h1>{safe_name}</h1>{route_distance_meters / 1609.344:.1f} miles</div><div id="map"></div>
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<script>const points={json.dumps(coordinates)};const map=L.map('map');L.tileLayer('https://tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png',{{maxZoom:19,attribution:'&copy; OpenStreetMap contributors'}}).addTo(map);const route=L.polyline(points,{{color:'#e76f51',weight:5}}).addTo(map);L.marker(points[0]).addTo(map).bindPopup('Start');L.marker(points.at(-1)).addTo(map).bindPopup('Finish');map.fitBounds(route.getBounds(),{{padding:[32,32]}});</script></body></html>"""


def build_png_export(points: list[RoutePoint]) -> bytes:
    """Render a high-resolution route map as PNG bytes."""
    static_map = StaticMap(
        1600,
        1000,
        padding_x=80,
        padding_y=80,
        url_template=TILE_URL,
        tile_request_timeout=20,
        headers={"User-Agent": USER_AGENT},
    )
    coordinates = [(point.longitude, point.latitude) for point in points]
    static_map.add_line(Line(coordinates, "#e76f51", 6))
    static_map.add_marker(CircleMarker(coordinates[0], "#2a9d8f", 14))
    static_map.add_marker(CircleMarker(coordinates[-1], "#d62828", 14))
    image = static_map.render()
    draw = ImageDraw.Draw(image)
    attribution = "© OpenStreetMap contributors"
    draw.rectangle((0, image.height - 24, 230, image.height), fill="white")
    draw.text((6, image.height - 19), attribution, fill="black")
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def build_pdf_export(
    name: str,
    start: datetime,
    end: datetime,
    route_distance_meters: float,
    raw_point_count: int,
    rendered_point_count: int,
    png: bytes,
) -> bytes:
    """Compose a printable landscape PDF around a rendered map."""
    output = BytesIO()
    page_width, page_height = landscape(letter)
    document = canvas.Canvas(output, pagesize=(page_width, page_height))
    document.setTitle(name)
    document.setFont("Helvetica-Bold", 20)
    document.drawString(36, page_height - 38, name)
    document.setFont("Helvetica", 10)
    summary = (
        f"{start:%Y-%m-%d %H:%M} — {end:%Y-%m-%d %H:%M}  •  "
        f"{route_distance_meters / 1609.344:.1f} miles  •  "
        f"{raw_point_count:,} recorded / {rendered_point_count:,} rendered points"
    )
    document.drawString(36, page_height - 56, summary)
    document.drawImage(
        ImageReader(BytesIO(png)),
        36,
        35,
        width=page_width - 72,
        height=page_height - 110,
        preserveAspectRatio=True,
        anchor="c",
    )
    document.setFont("Helvetica", 8)
    document.drawRightString(
        page_width - 36, 18, "Map data © OpenStreetMap contributors"
    )
    document.showPage()
    document.save()
    return output.getvalue()
