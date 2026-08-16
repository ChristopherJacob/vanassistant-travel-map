"""Tests for route normalization and geographic calculations."""

from datetime import UTC, datetime, timedelta

from custom_components.travel_map.route import (
    distance_meters,
    route_from_states,
    simplify_route,
)


class State:
    """Small state double with Home Assistant's relevant attributes."""

    def __init__(self, timestamp: datetime, attributes: dict[str, object]) -> None:
        self.last_updated = timestamp
        self.attributes = attributes


def test_route_from_states_filters_bad_and_repeated_coordinates() -> None:
    """Only valid, chronologically distinct coordinate updates form a route."""
    at = datetime(2026, 8, 1, 12, 0, tzinfo=UTC)
    states = [
        State(at, {"latitude": 35.0, "longitude": -82.0}),
        State(at + timedelta(minutes=1), {"latitude": 35.0, "longitude": -82.0}),
        State(at + timedelta(minutes=2), {"latitude": 35.1, "longitude": -82.1}),
        State(at + timedelta(minutes=3), {"latitude": 999, "longitude": 0}),
    ]

    route, skipped = route_from_states(states)

    assert [(point.latitude, point.longitude) for point in route] == [
        (35.0, -82.0),
        (35.1, -82.1),
    ]
    assert skipped == 1


def test_distance_meters_returns_expected_distance_for_one_degree_latitude() -> None:
    """Haversine distance remains accurate enough for trip summaries."""
    at = datetime(2026, 8, 1, tzinfo=UTC)
    route, _ = route_from_states(
        [State(at, {"latitude": 0, "longitude": 0}), State(at, {"latitude": 1, "longitude": 0})]
    )

    assert 111_000 < distance_meters(route) < 112_000


def test_simplify_route_preserves_route_endpoints() -> None:
    """Display simplification never moves the start or finish."""
    at = datetime(2026, 8, 1, tzinfo=UTC)
    route, _ = route_from_states(
        [State(at + timedelta(minutes=index), {"latitude": 35 + index / 1000, "longitude": -82}) for index in range(20)]
    )

    simplified = simplify_route(route, max_points=3)

    assert len(simplified) <= 3
    assert simplified[0] == route[0]
    assert simplified[-1] == route[-1]
