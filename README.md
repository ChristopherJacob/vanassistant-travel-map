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
- Keep a permanent copy of each saved trip's route, even after Recorder purges its history.
- Export a standalone interactive HTML map, PNG image, or printable PDF.
- Leave Recorder's history and retention settings untouched.

The panel and export endpoints are restricted to Home Assistant administrators.

## Requirements

- A Recorder-enabled entity whose historical states contain `latitude` and `longitude` attributes. VanAssistant currently uses `zone.home` because its location automation calls `homeassistant.set_location`.
- At least two distinct recorded positions in the selected interval.
- A trip interval of 180 days or less; longer journeys can be saved as multiple legs. This bounds Recorder query memory on long-running RV installations.
- Internet access while previewing or exporting so OpenStreetMap tiles can load. The Home Assistant panel serves its pinned Leaflet code locally.
- The trip must be saved while Recorder still holds its history. After that, Recorder can purge it normally.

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
4. Select **Save trip** once the trip has ended. This stores its route permanently.
5. Use **Open** to view it again at any time, or **HTML**, **PNG**, or **PDF** beside the saved trip.

Map imagery is embedded in every format at export time. The HTML file can be panned and zoomed, but its background is a single image that blurs up close, and it needs internet access when opened to load the Leaflet map library. All map formats include OpenStreetMap attribution.

## Data and privacy

Travel Map stores each saved trip's details and its full timestamped route in Home Assistant's `.storage` area, which is included in Home Assistant backups. Previewed but unsaved routes are not stored, and exports are generated only when requested. No API token or route is written to browser storage. Preview tiles and export tiles are requested from OpenStreetMap, which exposes tile coordinates and the requesting IP address to that service.

Deleting a saved trip permanently deletes its stored route, which may be the only copy. It does not delete Recorder history; Recorder's normal purge policy controls that. Removing the integration leaves saved trips in `.storage`, so delete the trips first if you want their location data gone.

## Troubleshooting

- **No route found:** Confirm the entity has at least two distinct latitude/longitude states in **History** for that period, and that Recorder has not purged them.
- **Panel map is blank but route metrics appear:** Verify Home Assistant can reach `tile.openstreetmap.org`; versions without Home Assistant's built-in map tile proxy need the browser to reach it instead. A downloaded HTML map needs `unpkg.com` instead; the remote Leaflet files are pinned with integrity hashes.
- **A downloaded HTML map says access is blocked:** It was exported before version 0.2.1. Export it again.
- **An export fails:** Verify Home Assistant itself can reach `tile.openstreetmap.org`, then retry.
- **Travel Map is missing from the sidebar:** The panel is intentionally visible only to administrators. Confirm the integration loaded without errors after restart.
- **A trip says "Route unavailable" or "Partial route":** It was saved by a version before 0.2.0, and Recorder purged all or some of its history before the upgrade. Trips still in Recorder are stored automatically after upgrading.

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

## License

[MIT](LICENSE). The bundled Leaflet library has its own [BSD 2-Clause license](custom_components/travel_map/frontend/LEAFLET-LICENSE).
