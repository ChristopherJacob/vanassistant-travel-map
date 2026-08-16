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
