# Travel Map acceptance test

Run these checks on a non-production trip interval first. They verify the user-visible success criterion: a recorded journey can be selected, named, and exported from Home Assistant.

## Preconditions

- Travel Map is installed, configured, and visible in the administrator sidebar.
- Recorder contains at least two distinct locations for the configured entity.
- The browser and Home Assistant host have internet access to OpenStreetMap tiles.
- A separate non-administrator account is available for the authorization check.

## Procedure

1. Open **Travel Map** as an administrator. Select a real `zone.home` interval known to include at least two distinct locations.
2. Name it `Blue Ridge Weekend`, select **Preview**, and verify the start and finish locations, route shape, displayed distance, and point count.
3. Select **Save trip**, restart Home Assistant, reopen **Travel Map**, and confirm `Blue Ridge Weekend` still appears. On a test system, purge Recorder past the trip dates, then verify **Open** and all three exports still work.
4. Download **HTML**, open it with internet access, and verify the map background lines up with the route and shows no blocked-tile message, then check the route, start marker, finish marker, title, and distance.
5. Download **PNG** and **PDF**. Verify both are readable and contain the title, Home Assistant-local date range, distance, point counts, route, and labeled start/finish marker legend.
6. Sign in with the non-administrator account. Verify **Travel Map** is absent from the sidebar. Attempt a previously copied `/api/travel_map/export/<trip-id>/html` URL and verify access is denied.
7. Return as an administrator and request a period outside Recorder retention. Verify the UI reports that no journey with at least two distinct locations was recorded and does not create a saved trip.
8. Delete `Blue Ridge Weekend`. Verify it disappears along with its `.storage/travel_map.route.*` file, then confirm the source entity's Recorder history is unchanged.

## Pass criteria

The test passes when all three formats are exported successfully, saved trips survive a restart and a Recorder purge, route history remains untouched, missing history produces a clear error, and non-administrators cannot view or export routes.
