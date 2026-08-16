"""Normalize and summarize recorded location history."""

from collections.abc import Iterable, Sequence
from itertools import pairwise
from math import asin, cos, hypot, radians, sin, sqrt
from typing import Any

from .models import RoutePoint

EARTH_RADIUS_METERS = 6_371_008.8


def route_from_states(states: Iterable[Any]) -> tuple[list[RoutePoint], int]:
    """Convert HA states to ordered valid points and count malformed states."""
    route: list[RoutePoint] = []
    skipped = 0
    for state in states:
        try:
            latitude = float(state.attributes["latitude"])
            longitude = float(state.attributes["longitude"])
        except (AttributeError, KeyError, TypeError, ValueError):
            skipped += 1
            continue

        if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
            skipped += 1
            continue

        point = RoutePoint(state.last_updated, latitude, longitude)
        if route and _same_position(route[-1], point):
            continue
        route.append(point)

    route.sort(key=lambda point: point.timestamp)
    return route, skipped


def distance_meters(route: Iterable[RoutePoint]) -> float:
    """Calculate route length using the Haversine formula."""
    points = list(route)
    total = 0.0
    for previous, current in pairwise(points):
        latitude_delta = radians(current.latitude - previous.latitude)
        longitude_delta = radians(current.longitude - previous.longitude)
        value = (
            sin(latitude_delta / 2) ** 2
            + cos(radians(previous.latitude))
            * cos(radians(current.latitude))
            * sin(longitude_delta / 2) ** 2
        )
        total += EARTH_RADIUS_METERS * 2 * asin(sqrt(value))
    return total


def simplify_route(
    route: Sequence[RoutePoint], max_points: int
) -> list[RoutePoint]:
    """Reduce a route to a bounded number of points while keeping its shape."""
    if max_points < 2:
        raise ValueError("max_points must be at least two")
    if len(route) <= max_points:
        return list(route)

    low = 0.0
    high = max(
        max(point.latitude for point in route)
        - min(point.latitude for point in route),
        max(point.longitude for point in route)
        - min(point.longitude for point in route),
    )
    best = [route[0], route[-1]]
    for _ in range(40):
        tolerance = (low + high) / 2
        candidate = _ramer_douglas_peucker(route, tolerance)
        if len(candidate) > max_points:
            low = tolerance
        else:
            best = candidate
            high = tolerance
    return best


def _ramer_douglas_peucker(
    points: Sequence[RoutePoint], tolerance: float
) -> list[RoutePoint]:
    """Return a Ramer-Douglas-Peucker simplification in coordinate space."""
    if len(points) <= 2:
        return list(points)

    start = points[0]
    end = points[-1]
    index = 0
    maximum_distance = 0.0
    for candidate_index, point in enumerate(points[1:-1], start=1):
        distance = _perpendicular_distance(point, start, end)
        if distance > maximum_distance:
            index = candidate_index
            maximum_distance = distance

    if maximum_distance <= tolerance:
        return [start, end]

    left = _ramer_douglas_peucker(points[: index + 1], tolerance)
    right = _ramer_douglas_peucker(points[index:], tolerance)
    return [*left[:-1], *right]


def _perpendicular_distance(
    point: RoutePoint, start: RoutePoint, end: RoutePoint
) -> float:
    """Return point-to-segment distance in latitude/longitude coordinate space."""
    delta_x = end.longitude - start.longitude
    delta_y = end.latitude - start.latitude
    if delta_x == 0 and delta_y == 0:
        return hypot(point.longitude - start.longitude, point.latitude - start.latitude)

    scale = (
        (point.longitude - start.longitude) * delta_x
        + (point.latitude - start.latitude) * delta_y
    ) / (delta_x * delta_x + delta_y * delta_y)
    scale = min(1.0, max(0.0, scale))
    projected_x = start.longitude + scale * delta_x
    projected_y = start.latitude + scale * delta_y
    return hypot(point.longitude - projected_x, point.latitude - projected_y)


def _same_position(left: RoutePoint, right: RoutePoint) -> bool:
    return (left.latitude, left.longitude) == (right.latitude, right.longitude)
