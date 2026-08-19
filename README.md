<p align="center">
  <img src="custom_components/travel_map/brand/icon.png" width="128" height="128" alt="VanAssistant Travel Map icon">
</p>

# VanAssistant Travel Map

Create named trips from Home Assistant location history and export them as interactive HTML, PNG, and PDF maps.

Travel Map is a Home Assistant custom integration for RVs, vans, boats, and other mobile installations. It reads the latitude and longitude already retained by Recorder; it never opens or modifies Home Assistant's database directly.

## What it does

- Select a trip start and end date/time from Home Assistant.
- Preview the recorded route with start and finish markers.
- Show route distance, recorded point count, and invalid-point diagnostics.
- Save a trip name and date range across Home Assistant restarts.
- Export a standalone interactive HTML map, PNG image, or printable PDF.
- Keep route coordinates in Recorder rather than copying them into another database.

The panel and export endpoints are restricted to Home Assistant administrators.

## Requirements

- A Recorder-enabled entity whose historical states contain `latitude` and `longitude` attributes. VanAssistant currently uses `zone.home` because its location automation calls `homeassistant.set_location`.
- At least two distinct recorded positions in the selected interval.
- A trip interval of 180 days or less; longer journeys can be saved as multiple legs. This bounds Recorder query memory on long-running RV installations.
- Internet access while previewing or exporting so OpenStreetMap tiles can load. The Home Assistant panel serves its pinned Leaflet code locally.
- Recorder retention long enough to cover the trip. A saved trip is metadata only, so its map is no longer available after the underlying history is purged.

## Installation

### Manual installation

1. Copy `custom_components/travel_map` into `/config/custom_components/travel_map` on the Home Assistant system.
2. Restart Home Assistant.
3. Open **Settings → Devices & services → Add integration**.
4. Search for **Travel Map**.
5. Enter the entity that holds the recorded van position, normally `zone.home` for VanAssistant.
6. Open **Travel Map** in the Home Assistant sidebar.

For a HACS custom-repository installation, add this repository as an **Integration**, install it, restart Home Assistant, and continue at step 3.

## Creating and exporting a trip

1. Enter a unique trip name.
2. Choose local start and end times within Recorder retention.
3. Select **Preview** and verify the route, start, finish, distance, and point count.
4. Select **Save trip**.
5. Use **HTML**, **PNG**, or **PDF** beside the saved trip.

The HTML file remains interactive but needs internet access when opened. PNG and PDF tile imagery is embedded at export time. All map formats include OpenStreetMap attribution.

## Data and privacy

Travel Map stores only the trip ID, name, entity ID, time range, distance, and point count in Home Assistant's `.storage` area. Coordinates remain in Recorder and exports are generated only when requested. No API token or route is written to browser storage. Preview tiles and export tiles are requested from OpenStreetMap, which exposes tile coordinates and the requesting IP address to that service.

Deleting a saved trip removes only its metadata; it does not delete Recorder history. Recorder's normal purge policy controls historical location removal.

## Troubleshooting

- **No route found:** Confirm the entity has at least two distinct latitude/longitude states in **History** for that period, and that Recorder has not purged them.
- **Panel map is blank but route metrics appear:** Verify the browser can reach `tile.openstreetmap.org`. For a downloaded HTML map, also verify it can reach `unpkg.com`; the remote Leaflet files are pinned with integrity hashes.
- **PNG/PDF export fails:** Verify Home Assistant itself can reach `tile.openstreetmap.org`, then retry.
- **Travel Map is missing from the sidebar:** The panel is intentionally visible only to administrators. Confirm the integration loaded without errors after restart.
- **A saved trip no longer exports:** Its Recorder history has probably expired. Recreate the trip only if the source history is still available.

## Development

The backend was verified against Home Assistant 2026.8.2.

```bash
python3 -m venv .venv
.venv/bin/pip install '.[dev]'
.venv/bin/pytest -q
.venv/bin/ruff check custom_components tests
npm install
npm test
```

### Brand assets

The Home Assistant integration icons are generated from the approved palette and geometry:

```bash
.venv/bin/python scripts/generate_brand_icons.py
.venv/bin/pytest tests/test_brand.py -q
```

See [docs/acceptance-test.md](docs/acceptance-test.md) for the manual Home Assistant acceptance procedure.
