# Saved Trip Archive Design

Supersedes the "coordinates stay in Recorder" decision in the 2026-08-15 design.

## Problem

Saved trips held only metadata, so a trip could no longer be opened or exported once Recorder purged its period.

## Behavior

- Saving a trip copies its full cleaned route into permanent storage. Recorder is only read; its retention is unchanged.
- Opening and exporting a saved trip uses the archived copy. Previews of new trips still read Recorder and store nothing.
- A trip cannot be saved until its end time has passed, because the copy would be incomplete.
- Deleting a trip deletes its archived route.

## Storage

Each route is one Home Assistant `Store` file, `travel_map.route.<trip id>`, written atomically with owner-only permissions. Points are `[epoch seconds, latitude, longitude]` arrays. The existing `travel_map.trips` file stays metadata-only and gains `route_status`:

| Status | Meaning |
|---|---|
| `pending` | Not archived yet (trips from earlier versions) |
| `complete` | Full route archived |
| `partial` | Archived after Recorder had purged some of the trip |
| `unavailable` | Recorder no longer had the route |

`Store.async_save` logs write failures instead of raising them, so every route is read back and compared before its metadata is committed.

## Trips from earlier versions

Trips without an archive are copied after Home Assistant starts, then retried daily and whenever opened or exported. Having fewer points than were recorded at save time marks the copy `partial`. Trips that have not ended are served from Recorder and not archived yet. Recorder errors leave the status unchanged for a later retry.
