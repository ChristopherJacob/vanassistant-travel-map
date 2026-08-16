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
    assert simplify_route(route, max_points=2) == [route[0], route[-1]]


def test_simplify_ten_thousand_point_zigzag_is_bounded() -> None:
    """Pathological Recorder data is reduced with bounded linear work."""
    at = datetime(2026, 8, 1, tzinfo=UTC)
    route, _ = route_from_states(
        [
            State(
                at + timedelta(minutes=index),
                {
                    "latitude": 35 + (0.01 if index % 2 else 0),
                    "longitude": -82 + index / 100_000,
                },
            )
            for index in range(10_000)
        ]
    )

    simplified = simplify_route(route, max_points=5_000)

    assert len(simplified) == 5_000
    assert simplified[0] == route[0]
    assert simplified[-1] == route[-1]


def test_simplify_route_retains_a_large_detour() -> None:
    """Bounded sampling does not erase a geographically important turn."""
    at = datetime(2026, 8, 1, tzinfo=UTC)
    route = [
        State(
            at + timedelta(seconds=index),
            {
                "latitude": 40.0 if index == 1 else 35.0,
                "longitude": -82 + index / 10_000,
            },
        )
        for index in range(10_001)
    ]
    points, _ = route_from_states(route)

    simplified = simplify_route(points, max_points=5_000)

    assert max(point.latitude for point in simplified) == 40.0
