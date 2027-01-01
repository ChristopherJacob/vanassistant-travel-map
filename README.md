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

## Planning a trip

The integration can also plan a long drive before you leave and follow it on the way.

- **Any road:** with a free openrouteservice key it finds towns, addresses, parks and campgrounds in the US, Canada and Mexico, and plans a trip between any two of them. That needs the internet while you search and plan. A saved trip works without it.
- **Without a key or internet:** 28,500 towns are found from a file in the integration. A new trip needs the key, unless both ends are on roads you keep in your own file (see below).
- **What it plans:** nights, fuel stops, arrival times and the states and provinces on the way. Drive times are estimates.
- **Places to stay:** every Marriott hotel, marked "Call about dogs" unless your own file has its dog rule. KOA campgrounds and Love's RV hookups. Check them before you book. Nothing here books for you.
- **Fuel:** stops keep the tank above a quarter, with a second station in reach where there is one. A stretch with no listed diesel is named. Not every station is listed.
- **In Home Assistant:** a calendar (`calendar.van_trips`), a prep list (`todo.trip_prep`), reminders on a phone you pick, and the event `travel_map_reminder` for your own automations.
- **On the road:** it follows the position and fuel level, answers "where to tonight?", and moves the dates when you leave early or late. After a restart it carries on from the last position.

Set it up in **Settings > Devices & services > Travel Map > Configure**. Pick the position and fuel sensors, the tank size and the phone. Leave a field empty if the vehicle has no such sensor. For trips on any road, open a free account at [openrouteservice](https://account.heigit.org) and paste its key there. The key is tried once and never shown again. Only administrators can change a trip unless you allow others there. The prep list is an ordinary to-do list, so anyone who can use Home Assistant can tick it.

### Roads you drive often (optional)

If you drive the same interstates again and again, you can keep your own list of the towns, diesel stations and places to stay along them, with what you know about each. Trips between two places on those roads then plan without a key or the internet, and a hotel's dog rule from the list shows on other routes too.

Put the list in `travel_map_roads.json` in your Home Assistant configuration folder, next to `configuration.yaml`, and restart. [tests/sample_roads.json](tests/sample_roads.json) shows the format. Its towns are real and everything else in it is made up. Towns, stations and places to stay are found by their exit number, which on most interstates is the mile marker. An update of the integration leaves the file alone. A file that can't be read is skipped with a warning in the log.

The planner has no page of its own in this integration. Cards use the `travel_map/plan/…` WebSocket commands in `plan_api.py`.

What leaves your Home Assistant:

- **openrouteservice** gets what you type in the search, the two ends of a trip, and the other end's rough area while you search, to put near places first. The vehicle's position goes there only when a trip starts or ends where it is.
- **All The Places** serves the lists of truck stops and hotels, roughly 70 MB to download at first and again every three months. Asking for them says nothing about a trip.
- **Weather**, if you turn it on: the National Weather Service in the States and Open-Meteo elsewhere get the towns and passes on the plan, never the vehicle's position.

Routes and search by openrouteservice, © HeiGIT, map data © OpenStreetMap contributors. Truck stops and hotels from All The Places (CC0). Towns from GeoNames (CC BY 4.0). Borders from Natural Earth.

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
