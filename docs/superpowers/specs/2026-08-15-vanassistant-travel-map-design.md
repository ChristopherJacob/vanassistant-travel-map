# VanAssistant Travel Map Design

## Goal

Provide Home Assistant RV users a private, in-product way to name a travel period, render the recorded route, save the trip, and export both an interactive HTML map and printable PNG/PDF map.

## Current Installation Findings

The configured `Update Location` automation uses `device_tracker.chris_iphone` to call `homeassistant.set_location`, updating `zone.home` while a VanAssistant Wi-Fi SSID is active. The automation currently runs once per minute (not five minutes). Home Assistant Recorder persists the historical state changes—including `latitude` and `longitude` attributes—in the Recorder history database.

The component must not query `home-assistant_v2.db` directly. It will use Home Assistant's supported Recorder/history APIs so its data access is insulated from database-engine and schema changes.

## Scope

### Included

- A HACS-installable custom integration named `travel_map`.
- A config-flow setup with source entity selection, defaulting to `zone.home`.
- A Home Assistant sidebar panel to create, preview, save, open, and delete named trips.
- Start/end date and time selection in the Home Assistant timezone.
- Route extraction from historical entity attributes, coordinate validation, chronological deduplication, distance calculation, and render-oriented simplification.
- On-demand downloads for interactive HTML, high-resolution PNG, and printable PDF exports.
- Administrator-only access to trip routes and downloads.
- Automated unit tests and panel-level tests for normal and error conditions.

### Excluded from the first release

- Offline map tiles or offline exports.
- Live trip recording, automatic trip boundary detection, navigation, campground information, or route planning.
- Editing the existing VanAssistant location automation.
- Cloud upload, sharing links, or long-term storage of generated export files.
- Supporting more than one route entity per saved trip.

## Architecture

`custom_components/travel_map` owns the backend and static frontend bundle. A config entry provides the default route entity. Setup registers authenticated, administrator-only WebSocket commands for the panel and authenticated HTTP download views for generated artifacts. It also registers the static frontend module and a sidebar panel using Home Assistant's supported frontend and static-path APIs.

The frontend is a Home Assistant custom panel. It calls the integration's WebSocket commands using the authenticated `hass` instance; it does not require a long-lived access token. A separate API token is therefore not required in normal operation.

Trip metadata is stored through Home Assistant's `Store` helper, never by manually reading or writing `.storage`. Coordinates stay in Recorder and are queried only for preview and export. Generated files are streamed/downloaded on demand and discarded after the response.

## Data Flow

1. The user opens **Travel Map** from the HA sidebar.
2. The panel proposes the configured source entity (`zone.home`) and accepts a name and start/end timestamps.
3. `travel_map` requests the entity history through Recorder's supported API for that exact period.
4. The backend extracts only historical states that contain numeric `latitude` and `longitude` values within valid geographic ranges, ordered by timestamp.
5. It drops immediately repeated coordinates, calculates geodesic distance with Haversine, and returns a preview-sized simplified path plus accurate metadata.
6. The user saves the named trip. The store record contains the ID, display name, source entity ID, UTC start/end times, point count, distance, and creation timestamp. It contains no coordinates.
7. On export, the backend re-reads the route from Recorder, validates it again, and generates the requested artifact.
8. The browser downloads the artifact through an authenticated HA endpoint.

## UI

The panel has two states:

- **New trip**: name, source entity, local date/time range, validation feedback, preview map, start/finish markers, and summary values. The save and export controls remain disabled until a route has at least two valid coordinate points.
- **Saved trips**: a chronological list showing name, date range, distance, and point count. Opening a trip reloads the preview. Deletion and all export actions require administrator access.

Interactive HTML exports use Leaflet and online map tiles. Each embeds the trip name, route geometry, start/finish markers, timestamps, and statistics. PNG and PDF exports use a server-rendered static map so their image output does not depend on browser canvas or cross-origin tile behavior.

## Validation and Error Handling

- Reject blank or duplicate trip names and an end time that is not later than the start time.
- Reject a source entity without usable historical latitude/longitude data in the selected period.
- Return an explicit history-retention message when Recorder has purged the requested period.
- Skip malformed, missing, unavailable, unknown, out-of-range, and consecutively duplicate coordinates; report the skipped count in diagnostics.
- Require two valid coordinates after cleanup.
- Limit the panel preview to 5,000 rendered points. Limit each export renderer to 20,000 rendered points, retaining the first and final locations and simplifying with a documented Ramer-Douglas-Peucker tolerance when needed. Raw-point count and rendered-point count are retained in export diagnostics.
- Return a retryable error when online map tiles cannot be obtained for a PNG/PDF export; no partial or incorrect artifact is offered.
- Require an authenticated administrator for every command and download; do not expose coordinates through anonymous static files or URLs.

## Testing

Unit tests cover timestamp parsing, coordinate extraction, invalid-state filtering, repeated-point removal, distance calculation, simplification boundaries, name/date validation, and serialization of trip metadata. Backend command tests use a mocked Recorder response to verify authorization, returned metadata, and retention/no-data errors. Export tests verify expected HTML, PNG, and PDF response content and filenames using deterministic fixture routes. Frontend tests verify initial validation, preview summary rendering, saved-trip loading, disabled actions, and the displayed errors.

Manual acceptance testing uses an actual historical `zone.home` interval on VanAssistant: create and save a trip, reopen it after a Home Assistant restart, download all three export formats, open the HTML map with internet connectivity, and print/open the PDF. The implementation is accepted only when each artifact accurately displays the selected journey, title, and start/finish markers.

## Assumptions

- Internet is available when users view interactive maps or generate static exports.
- `zone.home` remains the default travel-route source; the initial configuration permits selecting a different compatible entity.
- Home Assistant history retention is long enough for the trips users choose to export.
- The user has administrator access to VanAssistant.

## Non-Goals and Future Work

Offline tile packages, GPX/KML exports, trip photos/stops, scheduled automatic trip creation, multi-vehicle support, and sharing/publishing maps are deliberately deferred. The saved metadata model and export service boundaries keep these additions possible without altering existing trip records.
