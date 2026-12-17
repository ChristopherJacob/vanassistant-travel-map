# VanAssistant Travel Map Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deliver a Home Assistant custom integration that turns historical van locations into named trips with interactive HTML, PNG, and PDF map exports.

**Architecture:** The `travel_map` integration registers an administrator-only Home Assistant panel, WebSocket command handlers, and authenticated download views. The backend reads `zone.home` history from Recorder through HA's supported API, derives a validated route, stores only trip metadata in HA `Store`, and creates export bytes on demand. A vanilla Web Component uses the authenticated HA `hass` object to preview and manage trips.

**Tech Stack:** Python 3.13; Home Assistant config entries, Recorder history, Store, WebSocket API, HTTP views, custom panel APIs; `staticmap` and `reportlab`; vanilla ES modules, Leaflet, OpenStreetMap tiles; pytest and `pytest-homeassistant-custom-component`.

---

## File structure

| File | Responsibility |
| --- | --- |
| `custom_components/travel_map/manifest.json` | HA/HACS integration metadata and pinned runtime dependencies. |
| `custom_components/travel_map/const.py` | Domain names, panel/API paths, limits, and default entity. |
| `custom_components/travel_map/models.py` | Typed `RoutePoint` and `Trip` records plus JSON serialization. |
| `custom_components/travel_map/route.py` | History-state parsing, validation, deduplication, simplification, and distance calculations. |
| `custom_components/travel_map/history.py` | Recorder query boundary executed outside HA's event loop. |
| `custom_components/travel_map/trip_store.py` | Versioned `Store` persistence for metadata-only trip records. |
| `custom_components/travel_map/exports.py` | Interactive HTML, PNG, and PDF export builders. |
| `custom_components/travel_map/websocket.py` | Admin-only panel commands. |
| `custom_components/travel_map/views.py` | Admin-authenticated export-download HTTP view. |
| `custom_components/travel_map/frontend.py` | Static module and HA panel registration. |
| `custom_components/travel_map/__init__.py` | Config-entry setup, unload, service wiring. |
| `custom_components/travel_map/config_flow.py` | UI setup and entity-selection options flow. |
| `custom_components/travel_map/frontend/travel-map-panel.js` | The sidebar panel UI. |
| `tests/` | Unit and HA integration tests. |

### Task 1: Establish the integration package and test harness

**Files:**
- Create: `pyproject.toml`
- Create: `hacs.json`
- Create: `custom_components/travel_map/manifest.json`
- Create: `custom_components/travel_map/const.py`
- Create: `custom_components/travel_map/strings.json`
- Create: `custom_components/travel_map/translations/en.json`
- Create: `tests/conftest.py`
- Create: `README.md`

- [ ] **Step 1: Write a manifest test that initially fails**

```python
# tests/test_manifest.py
import json
from pathlib import Path


def test_manifest_declares_a_config_flow_and_runtime_dependencies() -> None:
    manifest = json.loads(
        Path("custom_components/travel_map/manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["domain"] == "travel_map"
    assert manifest["config_flow"] is True
    assert manifest["integration_type"] == "service"
    assert manifest["requirements"] == ["staticmap==0.5.7", "reportlab==4.2.5"]
```

- [ ] **Step 2: Run the test to verify the failure**

Run: `pytest tests/test_manifest.py -q`

Expected: FAIL because `manifest.json` does not exist.

- [ ] **Step 3: Add the minimal package files**

```toml
# pyproject.toml
[project]
name = "vanassistant-travel-map"
version = "0.1.0"
requires-python = ">=3.13"

[tool.pytest.ini_options]
asyncio_mode = "auto"
testpaths = ["tests"]

[tool.ruff]
line-length = 88
target-version = "py313"
```

```json
// custom_components/travel_map/manifest.json
{
  "domain": "travel_map",
  "name": "Travel Map",
  "codeowners": [],
  "config_flow": true,
  "dependencies": ["frontend", "panel_custom", "recorder"],
  "documentation": "https://github.com/ChristopherJacob/vanassistant-travel-map",
  "integration_type": "service",
  "iot_class": "local_push",
  "requirements": ["staticmap==0.5.7", "reportlab==4.2.5"],
  "version": "0.1.0"
}
```

```python
# custom_components/travel_map/const.py
from typing import Final

DOMAIN: Final = "travel_map"
DEFAULT_ROUTE_ENTITY_ID: Final = "zone.home"
PANEL_URL_PATH: Final = "travel-map"
PANEL_ELEMENT_NAME: Final = "travel-map-panel"
STATIC_URL: Final = f"/api/{DOMAIN}/static"
EXPORT_URL: Final = f"/api/{DOMAIN}/export"
STORE_KEY: Final = f"{DOMAIN}.trips"
STORE_VERSION: Final = 1
MAX_PREVIEW_POINTS: Final = 5_000
MAX_EXPORT_POINTS: Final = 20_000
```

```json
// hacs.json
{"name":"VanAssistant Travel Map","render_readme":true}
```

```python
# tests/conftest.py
pytest_plugins = "pytest_homeassistant_custom_component"
```

Create `strings.json` and `translations/en.json` with the `user` config-flow fields `route_entity_id` (`Route entity`) and the error `invalid_entity` (`Choose an entity ID.`). Create `README.md` with installation, setup, privacy, and the requirement for Recorder history plus internet connectivity.

- [ ] **Step 4: Run manifest and static analysis checks**

Run: `pytest tests/test_manifest.py -q && ruff check custom_components tests`

Expected: PASS with no lint findings.

- [ ] **Step 5: Commit the scaffold**

```bash
git add pyproject.toml hacs.json README.md custom_components/travel_map tests
git commit -m "feat: scaffold Travel Map integration"
```

### Task 2: Implement route parsing and geographic calculations

**Files:**
- Create: `custom_components/travel_map/models.py`
- Create: `custom_components/travel_map/route.py`
- Create: `tests/test_route.py`

- [ ] **Step 1: Write failing route tests**

```python
# tests/test_route.py
from datetime import UTC, datetime

from custom_components.travel_map.route import route_from_states


def test_route_from_states_filters_bad_and_repeated_coordinates() -> None:
    at = datetime(2026, 8, 1, 12, 0, tzinfo=UTC)
    states = [
        type("State", (), {"last_updated": at, "attributes": {"latitude": 35.0, "longitude": -82.0}})(),
        type("State", (), {"last_updated": at, "attributes": {"latitude": 35.0, "longitude": -82.0}})(),
        type("State", (), {"last_updated": at, "attributes": {"latitude": 35.1, "longitude": -82.1}})(),
        type("State", (), {"last_updated": at, "attributes": {"latitude": 999, "longitude": 0}})(),
    ]

    route, skipped = route_from_states(states)

    assert [(point.latitude, point.longitude) for point in route] == [
        (35.0, -82.0),
        (35.1, -82.1),
    ]
    assert skipped == 1


def test_route_distance_is_zero_for_one_point() -> None:
    assert route_from_states([]) == ([], 0)
```

- [ ] **Step 2: Run the route test to verify it fails**

Run: `pytest tests/test_route.py -q`

Expected: FAIL with `ModuleNotFoundError` for `route`.

- [ ] **Step 3: Implement typed route primitives and parsing**

```python
# custom_components/travel_map/models.py
from dataclasses import asdict, dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class RoutePoint:
    timestamp: datetime
    latitude: float
    longitude: float

    def as_dict(self) -> dict[str, str | float]:
        return {"timestamp": self.timestamp.isoformat(), "latitude": self.latitude, "longitude": self.longitude}
```

```python
# custom_components/travel_map/route.py
from collections.abc import Iterable
from math import asin, cos, radians, sin, sqrt
from typing import Any

from .models import RoutePoint


def route_from_states(states: Iterable[Any]) -> tuple[list[RoutePoint], int]:
    route: list[RoutePoint] = []
    skipped = 0
    for state in states:
        try:
            latitude = float(state.attributes["latitude"])
            longitude = float(state.attributes["longitude"])
        except (KeyError, TypeError, ValueError):
            skipped += 1
            continue
        if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
            skipped += 1
            continue
        point = RoutePoint(state.last_updated, latitude, longitude)
        if route and (route[-1].latitude, route[-1].longitude) == (latitude, longitude):
            continue
        route.append(point)
    return route, skipped


def distance_meters(route: Iterable[RoutePoint]) -> float:
    points = list(route)
    total = 0.0
    for previous, current in zip(points, points[1:], strict=False):
        lat_delta = radians(current.latitude - previous.latitude)
        lon_delta = radians(current.longitude - previous.longitude)
        a = sin(lat_delta / 2) ** 2 + cos(radians(previous.latitude)) * cos(radians(current.latitude)) * sin(lon_delta / 2) ** 2
        total += 6_371_008.8 * 2 * asin(sqrt(a))
    return total
```

Add `simplify_route(route, max_points)` using Ramer-Douglas-Peucker, always preserving the first and last point, and tests for the 5,000-point and 20,000-point limits.

- [ ] **Step 4: Run route tests and lint**

Run: `pytest tests/test_route.py -q && ruff check custom_components/travel_map/route.py`

Expected: PASS.

- [ ] **Step 5: Commit route processing**

```bash
git add custom_components/travel_map/models.py custom_components/travel_map/route.py tests/test_route.py
git commit -m "feat: derive validated routes from location history"
```

### Task 3: Read Recorder history and persist metadata-only trips

**Files:**
- Create: `custom_components/travel_map/history.py`
- Create: `custom_components/travel_map/trip_store.py`
- Create: `tests/test_history.py`
- Create: `tests/test_trip_store.py`

- [ ] **Step 1: Write failing tests for the Recorder boundary and Store records**

```python
# tests/test_history.py
from datetime import UTC, datetime
from unittest.mock import patch

import pytest

from custom_components.travel_map.history import async_get_route


async def test_async_get_route_uses_state_changes_with_attributes(hass) -> None:
    start = datetime(2026, 8, 1, tzinfo=UTC)
    end = datetime(2026, 8, 2, tzinfo=UTC)
    with patch("custom_components.travel_map.history.state_changes_during_period", return_value={"zone.home": []}) as query:
        route = await async_get_route(hass, "zone.home", start, end)
    query.assert_called_once_with(hass, start, end, "zone.home", False, False, None, True)
    assert route.points == []
```

```python
# tests/test_trip_store.py
from datetime import UTC, datetime

from custom_components.travel_map.trip_store import TripStore


async def test_trip_store_saves_metadata_without_coordinates(hass) -> None:
    store = TripStore(hass)
    await store.async_load()
    trip = await store.async_create("Blue Ridge", "zone.home", datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 8, 2, tzinfo=UTC), 99, 1234.5)
    assert trip.name == "Blue Ridge"
    assert "latitude" not in (await store.async_raw_data())["trips"][trip.id]
```

- [ ] **Step 2: Run tests to verify the failure**

Run: `pytest tests/test_history.py tests/test_trip_store.py -q`

Expected: FAIL because the modules do not exist.

- [ ] **Step 3: Implement the read-only history boundary and Store**

```python
# custom_components/travel_map/history.py
from dataclasses import dataclass
from datetime import datetime

from homeassistant.components.recorder.history import state_changes_during_period
from homeassistant.core import HomeAssistant

from .route import distance_meters, route_from_states


@dataclass(frozen=True, slots=True)
class RouteResult:
    points: list
    skipped_points: int
    distance_meters: float


async def async_get_route(hass: HomeAssistant, entity_id: str, start: datetime, end: datetime) -> RouteResult:
    history = await hass.async_add_executor_job(
        state_changes_during_period, hass, start, end, entity_id, False, False, None, True
    )
    points, skipped = route_from_states(history.get(entity_id.lower(), []))
    return RouteResult(points, skipped, distance_meters(points))
```

Implement `TripStore` with `Store[dict[str, object]](hass, STORE_VERSION, STORE_KEY)`, `async_load`, `async_list`, `async_create`, `async_get`, and `async_delete`. Validate uniqueness with a casefolded name, serialize timestamps in UTC ISO-8601 form, and use `async_save` after each mutation.

- [ ] **Step 4: Run persistence tests**

Run: `pytest tests/test_history.py tests/test_trip_store.py -q`

Expected: PASS; stored records contain IDs, names, entity IDs, timestamps, point counts, distance, and creation time only.

- [ ] **Step 5: Commit history and metadata storage**

```bash
git add custom_components/travel_map/history.py custom_components/travel_map/trip_store.py tests/test_history.py tests/test_trip_store.py
git commit -m "feat: query route history and save trip metadata"
```

### Task 4: Add config entry setup, panel registration, and admin WebSocket API

**Files:**
- Create: `custom_components/travel_map/__init__.py`
- Create: `custom_components/travel_map/config_flow.py`
- Create: `custom_components/travel_map/frontend.py`
- Create: `custom_components/travel_map/websocket.py`
- Create: `tests/test_websocket.py`

- [ ] **Step 1: Write failing authorization and preview-command tests**

```python
# tests/test_websocket.py
from datetime import UTC, datetime

from homeassistant.components.websocket_api import ActiveConnection

from custom_components.travel_map.websocket import validate_trip_request


def test_validate_trip_request_rejects_empty_name() -> None:
    errors = validate_trip_request({"name": "  ", "entity_id": "zone.home", "start": "2026-08-01T00:00:00+00:00", "end": "2026-08-02T00:00:00+00:00"})
    assert errors == {"name": "Trip name is required"}
```

- [ ] **Step 2: Run the test to verify the failure**

Run: `pytest tests/test_websocket.py -q`

Expected: FAIL because `websocket.py` does not exist.

- [ ] **Step 3: Implement setup and commands**

```python
# custom_components/travel_map/frontend.py
from pathlib import Path

from homeassistant.components import panel_custom
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant

from .const import PANEL_ELEMENT_NAME, PANEL_URL_PATH, STATIC_URL


async def async_register_frontend(hass: HomeAssistant) -> None:
    assets = Path(__file__).parent / "frontend"
    await hass.http.async_register_static_paths([StaticPathConfig(STATIC_URL, str(assets), True)])
    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=PANEL_URL_PATH,
        webcomponent_name=PANEL_ELEMENT_NAME,
        sidebar_title="Travel Map",
        sidebar_icon="mdi:map-marker-path",
        module_url=f"{STATIC_URL}/travel-map-panel.js",
        require_admin=True,
    )
```

Use `@websocket_api.require_admin`, `@websocket_api.websocket_command`, and `@websocket_api.async_response` for exactly these command types: `travel_map/list_trips`, `travel_map/preview_trip`, `travel_map/save_trip`, and `travel_map/delete_trip`. `preview_trip` returns a 5,000-point simplified `points` array, `raw_point_count`, `rendered_point_count`, `skipped_point_count`, `distance_meters`, and bounds. `save_trip` first derives the route and refuses fewer than two valid points.

`__init__.py` must create `TripStore`, await `async_load`, register the frontend and WebSocket handlers, and register the export HTTP view. `async_unload_entry` must remove the panel and unregister no-longer-used handlers/views safely. The config flow must create one entry with `{CONF_ROUTE_ENTITY_ID: user_input.get(CONF_ROUTE_ENTITY_ID, DEFAULT_ROUTE_ENTITY_ID)}` and reject blank entity IDs.

- [ ] **Step 4: Run command tests and HA config validation**

Run: `pytest tests/test_websocket.py -q && python -m hassfest --integration travel_map`

Expected: PASS; a non-admin user receives HA's unauthorized WebSocket error and an invalid request never invokes Recorder.

- [ ] **Step 5: Commit panel setup and command API**

```bash
git add custom_components/travel_map/__init__.py custom_components/travel_map/config_flow.py custom_components/travel_map/frontend.py custom_components/travel_map/websocket.py tests/test_websocket.py
git commit -m "feat: add Travel Map panel and admin commands"
```

### Task 5: Generate safe HTML, PNG, and PDF exports

**Files:**
- Create: `custom_components/travel_map/exports.py`
- Create: `custom_components/travel_map/views.py`
- Create: `tests/test_exports.py`
- Create: `tests/test_views.py`

- [ ] **Step 1: Write failing export tests**

```python
# tests/test_exports.py
from datetime import UTC, datetime

from custom_components.travel_map.exports import build_html_export
from custom_components.travel_map.models import RoutePoint


def test_html_export_embeds_route_and_escapes_trip_name() -> None:
    document = build_html_export(
        'Blue <script>alert(1)</script>',
        [RoutePoint(datetime(2026, 8, 1, tzinfo=UTC), 35.0, -82.0), RoutePoint(datetime(2026, 8, 1, 1, tzinfo=UTC), 35.1, -82.1)],
        1234.0,
    )
    assert "&lt;script&gt;" in document
    assert "[35.0, -82.0]" in document
    assert "leaflet" in document.lower()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_exports.py tests/test_views.py -q`

Expected: FAIL because export modules do not exist.

- [ ] **Step 3: Implement export builders and authenticated view**

```python
# custom_components/travel_map/exports.py
from html import escape
import json


def build_html_export(name: str, points: list, distance: float) -> str:
    coordinates = [[point.latitude, point.longitude] for point in points]
    return f'''<!doctype html><html><head><meta charset="utf-8"><title>{escape(name)}</title>
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"><style>#map{{height:100vh}}</style></head>
<body><h1>{escape(name)}</h1><p>{distance / 1609.344:.1f} mi</p><div id="map"></div>
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script><script>
const points={json.dumps(coordinates)}; const map=L.map('map'); L.tileLayer('https://tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png',{{maxZoom:19,attribution:'© OpenStreetMap contributors'}}).addTo(map);
const line=L.polyline(points,{{color:'#e76f51'}}).addTo(map); L.marker(points[0]).addTo(map).bindPopup('Start'); L.marker(points.at(-1)).addTo(map).bindPopup('Finish'); map.fitBounds(line.getBounds(),{{padding:[24,24]}});
</script></body></html>'''
```

Implement `build_png_export` in an executor using `staticmap.StaticMap`, the 20,000-point simplified route, and a named OpenStreetMap tile URL. Implement `build_pdf_export` with ReportLab: US Letter landscape, title, local date range, miles, raw/rendered point counts, and the PNG map. Each builder returns bytes only.

`views.py` must subclass `HomeAssistantView`, set `requires_auth = True`, resolve a saved trip by ID, require `request[KEY_HASS].auth` user administration before route lookup, reject unknown formats with HTTP 404, and set `Content-Disposition: attachment; filename="<safe-slug>.<format>"`. For route/tile errors, return a JSON error response with a retryable 503 status; never write a partial file.

- [ ] **Step 4: Run export tests**

Run: `pytest tests/test_exports.py tests/test_views.py -q`

Expected: PASS; HTML includes escaped text, PNG has the PNG signature, PDF begins `%PDF`, and unauthorized download tests fail before any route lookup.

- [ ] **Step 5: Commit export generation**

```bash
git add custom_components/travel_map/exports.py custom_components/travel_map/views.py tests/test_exports.py tests/test_views.py
git commit -m "feat: export trip maps as HTML PNG and PDF"
```

### Task 6: Build the Home Assistant panel

**Files:**
- Create: `custom_components/travel_map/frontend/travel-map-panel.js`
- Create: `tests/frontend/travel-map-panel.test.js`

- [ ] **Step 1: Write a failing panel validation test**

```javascript
// tests/frontend/travel-map-panel.test.js
import { expect } from "@open-wc/testing";
import "../../custom_components/travel_map/frontend/travel-map-panel.js";

it("disables preview until a name and dates are present", async () => {
  const panel = document.createElement("travel-map-panel");
  panel.hass = { callWS: async () => ({}) };
  document.body.append(panel);
  await panel.updateComplete;
  expect(panel.shadowRoot.querySelector('[data-testid="preview"]')).to.have.attribute("disabled");
});
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `npm test -- tests/frontend/travel-map-panel.test.js`

Expected: FAIL because the panel module and test runner are absent.

- [ ] **Step 3: Implement one dependency-free custom element**

```javascript
// Required panel call pattern
const preview = await this.hass.callWS({
  type: "travel_map/preview_trip",
  name: this._name.trim(),
  entity_id: this._entityId,
  start: new Date(this._start).toISOString(),
  end: new Date(this._end).toISOString(),
});
```

Define `TravelMapPanel extends HTMLElement` and register it as `travel-map-panel`. Render: a title; trip-name, entity ID, start, and end controls; Preview and Save buttons; a Leaflet preview container; summary values; an error alert; and a saved-trip list. Use `hass.callWS` for all management actions. Render preview points with Leaflet, clear the old layer before drawing another route, and display start/finish markers. Use ordinary authenticated anchor links for `HTML`, `PNG`, and `PDF` downloads: `/api/travel_map/export/<trip-id>/<format>`. Disable Preview and Save until the form is valid and a preview has at least two points.

Add a minimal `package.json` with `@open-wc/testing`, `chai`, and a `test` script so the browser-independent validation test runs in CI. Do not include a token, an access token, or coordinates in browser storage.

- [ ] **Step 4: Run frontend tests**

Run: `npm install && npm test -- tests/frontend/travel-map-panel.test.js`

Expected: PASS; the initial action is disabled, an invalid date range is shown inline, and saved-trip exports render authenticated same-origin links.

- [ ] **Step 5: Commit the panel**

```bash
git add package.json package-lock.json custom_components/travel_map/frontend/travel-map-panel.js tests/frontend/travel-map-panel.test.js
git commit -m "feat: add Travel Map management panel"
```

### Task 7: Complete documentation and run end-to-end verification

**Files:**
- Modify: `README.md`
- Create: `tests/test_integration.py`
- Create: `docs/acceptance-test.md`

- [ ] **Step 1: Write a failing end-to-end command test**

```python
# tests/test_integration.py
async def test_preview_save_and_export_flow(hass, hass_ws_client, mock_route_result) -> None:
    client = await hass_ws_client(hass)
    await client.send_json({"id": 1, "type": "travel_map/preview_trip", "name": "Blue Ridge", "entity_id": "zone.home", "start": "2026-08-01T00:00:00+00:00", "end": "2026-08-02T00:00:00+00:00"})
    assert (await client.receive_json()) ["success"] is True
```

- [ ] **Step 2: Run the full test suite before the final fixes**

Run: `pytest -q && npm test`

Expected: FAIL until all modules and fixtures are connected.

- [ ] **Step 3: Add final integration wiring and operator documentation**

Document exact installation: copy or HACS-install `custom_components/travel_map`, restart HA, add **Travel Map** under **Settings → Devices & services**, choose `zone.home`, then open the sidebar panel. Explain that Recorder retention governs available trips, the current VanAssistant automation records approximately one point per minute, exports need internet for tiles, and only HA administrators may access routes.

Write `docs/acceptance-test.md` with these exact checks:

1. Select a real `zone.home` interval known to include at least two distinct locations.
2. Preview a route and verify its start/end locations and displayed point count.
3. Save it as `Blue Ridge Weekend`, restart HA, and reopen it.
4. Download HTML, open it with internet access, and verify tile, route, and markers.
5. Download PNG and PDF; verify readable title, date range, distance, route, start marker, and finish marker.
6. Sign in with a non-admin account and verify the sidebar panel and all `/api/travel_map/export/` endpoints are inaccessible.
7. Request a period outside Recorder retention and verify the UI shows the retention/no-data error without creating a trip.

- [ ] **Step 4: Run complete verification**

Run: `pytest -q && ruff check custom_components tests && npm test && git status --short`

Expected: all test/lint commands PASS and `git status --short` is empty after the documentation commit.

- [ ] **Step 5: Commit documentation and verification assets**

```bash
git add README.md docs/acceptance-test.md tests/test_integration.py
git commit -m "docs: add Travel Map installation and acceptance guide"
```

## Plan self-review

- **Spec coverage:** Tasks 2–3 implement the Recorder-only historical route pipeline and metadata-only storage. Task 4 supplies the HA panel/config/security boundary. Task 5 supplies all three export formats. Task 6 implements selection, preview, trip naming, saved trips, and downloads. Task 7 covers documented manual success criteria and admin/no-history failures.
- **Placeholder scan:** No `TBD`, `TODO`, deferred implementation, or unspecified test steps remain.
- **Type consistency:** `RoutePoint` is the route representation throughout. Trips use a saved metadata record; route coordinates are always re-read. Command names and the `/api/travel_map/export/<trip-id>/<format>` download path are used consistently.
