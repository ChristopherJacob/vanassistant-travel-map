"""Generate downloadable trip maps."""

import json
from datetime import datetime
from html import escape
from io import BytesIO

from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import landscape, letter
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase.pdfmetrics import stringWidth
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
    start: datetime | None = None,
    end: datetime | None = None,
    raw_point_count: int | None = None,
    rendered_point_count: int | None = None,
) -> str:
    """Return an interactive standalone HTML map."""
    safe_name = escape(name)
    coordinates = [[point.latitude, point.longitude] for point in points]
    start = start or points[0].timestamp
    end = end or points[-1].timestamp
    raw_point_count = raw_point_count or len(points)
    rendered_point_count = rendered_point_count or len(points)
    details = (
        f"{start:%Y-%m-%d %H:%M %Z} - {end:%Y-%m-%d %H:%M %Z} · "
        f"{route_distance_meters / 1609.344:.1f} miles · "
        f"{raw_point_count:,} recorded / {rendered_point_count:,} rendered points"
    )
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{safe_name}</title>
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css" integrity="sha256-p4NxAoJBhIIN+hmNHrzRCf9tD/miZyoHS5obTRR9BMY=" crossorigin="anonymous">
<style>html,body,#map{{height:100%;margin:0}}.summary{{position:absolute;z-index:1000;top:12px;left:50px;right:12px;max-width:760px;background:white;padding:10px 14px;border-radius:8px;box-shadow:0 2px 10px #0004;font:14px system-ui}}h1{{font-size:17px;margin:0 0 4px}}.legend{{margin-top:5px}}.start{{color:#2a9d8f}}.finish{{color:#d62828}}</style></head>
<body><div class="summary"><h1>{safe_name}</h1>{escape(details)}<div class="legend"><span class="start">● Start</span> &nbsp; <span class="finish">● Finish</span></div></div><div id="map"></div>
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js" integrity="sha256-20nQCchB9co0qIjJZRGuk2/Z9VM+kNiyxNV1lvTlZBo=" crossorigin="anonymous"></script>
<script>const points={json.dumps(coordinates)};const map=L.map('map');L.tileLayer('https://tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png',{{maxZoom:19,attribution:'&copy; OpenStreetMap contributors'}}).addTo(map);const route=L.polyline(points,{{color:'#e76f51',weight:5}}).addTo(map);L.marker(points[0]).addTo(map).bindPopup('Start');L.marker(points.at(-1)).addTo(map).bindPopup('Finish');map.fitBounds(route.getBounds(),{{padding:[32,32]}});</script></body></html>"""


def build_png_export(
    points: list[RoutePoint],
    name: str = "Trip",
    start: datetime | None = None,
    end: datetime | None = None,
    route_distance_meters: float = 0,
    raw_point_count: int | None = None,
    rendered_point_count: int | None = None,
) -> bytes:
    """Render a high-resolution route map as PNG bytes."""
    static_map = StaticMap(
        1600,
        900,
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
    map_image = static_map.render().convert("RGB")
    image = Image.new("RGB", (1600, 1000), "white")
    image.paste(map_image, (0, 100))
    draw = ImageDraw.Draw(image)
    try:
        title_font = ImageFont.truetype("DejaVuSans.ttf", 26)
        detail_font = ImageFont.truetype("DejaVuSans.ttf", 16)
    except OSError:
        title_font = detail_font = ImageFont.load_default()
    start = start or points[0].timestamp
    end = end or points[-1].timestamp
    raw_point_count = raw_point_count or len(points)
    rendered_point_count = rendered_point_count or len(points)
    draw.text((18, 10), name, fill="black", font=title_font)
    details = (
        f"{start:%Y-%m-%d %H:%M %Z} - {end:%Y-%m-%d %H:%M %Z}  |  "
        f"{route_distance_meters / 1609.344:.1f} miles  |  "
        f"{raw_point_count:,} recorded / {rendered_point_count:,} rendered points"
    )
    draw.text((18, 48), details, fill="#333333", font=detail_font)
    draw.ellipse((18, 76, 34, 92), fill="#2a9d8f")
    draw.text((42, 74), "Start", fill="#333333", font=detail_font)
    draw.ellipse((108, 76, 124, 92), fill="#d62828")
    draw.text((132, 74), "Finish", fill="#333333", font=detail_font)
    attribution = "© OpenStreetMap contributors"
    draw.rectangle((0, image.height - 24, 250, image.height), fill="white")
    draw.text((6, image.height - 21), attribution, fill="black")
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
    title_size = 20
    while (
        title_size > 8
        and stringWidth(name, "Helvetica-Bold", title_size) > page_width - 72
    ):
        title_size -= 1
    document.setFont("Helvetica-Bold", title_size)
    document.drawString(36, page_height - 38, name)
    document.setFont("Helvetica", 10)
    summary = (
        f"{start:%Y-%m-%d %H:%M %Z} - {end:%Y-%m-%d %H:%M %Z}  |  "
        f"{route_distance_meters / 1609.344:.1f} miles  |  "
        f"{raw_point_count:,} recorded / {rendered_point_count:,} rendered points"
    )
    document.drawString(36, page_height - 56, summary)
    document.setFillColor(HexColor("#2a9d8f"))
    document.circle(40, page_height - 72, 4, fill=1, stroke=0)
    document.setFillColor(HexColor("#333333"))
    document.drawString(49, page_height - 76, "Start")
    document.setFillColor(HexColor("#d62828"))
    document.circle(93, page_height - 72, 4, fill=1, stroke=0)
    document.setFillColor(HexColor("#333333"))
    document.drawString(102, page_height - 76, "Finish")
    source_image = Image.open(BytesIO(png))
    map_image = BytesIO()
    source_image.crop((0, 100, source_image.width, source_image.height)).save(
        map_image, format="PNG"
    )
    map_image.seek(0)
    document.drawImage(
        ImageReader(map_image),
        36,
        35,
        width=page_width - 72,
        height=page_height - 125,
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
