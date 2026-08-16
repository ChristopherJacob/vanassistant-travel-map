"""Tests for Travel Map command validation."""

from types import SimpleNamespace

from custom_components.travel_map.websocket import (
    configured_entity_id,
    validate_trip_request,
)


def test_validate_trip_request_rejects_empty_name() -> None:
    """A trip cannot be previewed or saved without a display name."""
    errors = validate_trip_request(
        {
            "name": "  ",
            "entity_id": "zone.home",
            "start": "2026-08-01T00:00:00+00:00",
            "end": "2026-08-02T00:00:00+00:00",
        }
    )

    assert errors == {"name": "Trip name is required"}


def test_validate_trip_request_rejects_reversed_dates() -> None:
    """End time must be after start time."""
    errors = validate_trip_request(
        {
            "name": "Blue Ridge",
            "entity_id": "zone.home",
            "start": "2026-08-02T00:00:00+00:00",
            "end": "2026-08-01T00:00:00+00:00",
        }
    )

    assert errors == {"end": "End time must be after start time"}


def test_validate_trip_request_rejects_an_overlong_name() -> None:
    """Trip names remain usable in lists and printable exports."""
    errors = validate_trip_request(
        {
            "name": "x" * 81,
            "entity_id": "zone.home",
            "start": "2026-08-01T00:00:00+00:00",
            "end": "2026-08-02T00:00:00+00:00",
        }
    )

    assert errors == {"name": "Trip name must be 80 characters or fewer"}


def test_validate_trip_request_caps_recorder_query_duration() -> None:
    """An accidental multi-year selection cannot exhaust Recorder memory."""
    errors = validate_trip_request(
        {
            "name": "Too Long",
            "entity_id": "zone.home",
            "start": "2025-01-01T00:00:00+00:00",
            "end": "2026-01-01T00:00:00+00:00",
        }
    )

    assert errors == {"end": "Trips may span at most 180 days"}


def test_configured_entity_id_uses_the_config_entry() -> None:
    """The panel starts with the entity selected during integration setup."""
    hass = SimpleNamespace(
        config_entries=SimpleNamespace(
            async_entries=lambda domain: [
                SimpleNamespace(data={"route_entity_id": "device_tracker.van"})
            ]
        )
    )

    assert configured_entity_id(hass) == "device_tracker.van"
