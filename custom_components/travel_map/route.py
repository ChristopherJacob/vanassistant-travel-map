"""Normalize and summarize recorded location history."""

from collections.abc import Iterable, Sequence
from itertools import pairwise
from math import asin, cos, radians, sin, sqrt
from typing import Any

from .models import RoutePoint

EARTH_RADIUS_METERS = 6_371_008.8


def route_from_states(states: Iterable[Any]) -> tuple[list[RoutePoint], int]:
    """Convert HA states to ordered valid points and count malformed states."""
    valid_points: list[RoutePoint] = []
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

        valid_points.append(RoutePoint(state.last_updated, latitude, longitude))

    valid_points.sort(key=lambda point: point.timestamp)
    route: list[RoutePoint] = []
    for point in valid_points:
        if not route or not _same_position(route[-1], point):
            route.append(point)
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
    """Reduce a route with linear-time largest-triangle-three-buckets."""
    if max_points < 2:
        raise ValueError("max_points must be at least two")
    if len(route) <= max_points:
        return list(route)
    if max_points == 2:
        return [route[0], route[-1]]

    bucket_width = (len(route) - 2) / (max_points - 2)
    sampled = [route[0]]
    selected_index = 0

    for bucket in range(max_points - 2):
        average_start = int((bucket + 1) * bucket_width) + 1
        average_end = min(int((bucket + 2) * bucket_width) + 1, len(route))
        average_points = route[average_start:average_end] or route[-1:]
        average_latitude = sum(
            point.latitude for point in average_points
        ) / len(average_points)
        average_longitude = sum(
            point.longitude for point in average_points
        ) / len(average_points)

        range_start = int(bucket * bucket_width) + 1
        range_end = min(int((bucket + 1) * bucket_width) + 1, len(route) - 1)
        selected = route[selected_index]
        maximum_area = -1.0
        next_index = range_start
        for candidate_index in range(range_start, range_end):
            candidate = route[candidate_index]
            area = abs(
                (selected.longitude - average_longitude)
                * (candidate.latitude - selected.latitude)
                - (selected.longitude - candidate.longitude)
                * (average_latitude - selected.latitude)
            )
            if area > maximum_area:
                maximum_area = area
                next_index = candidate_index
        selected_index = next_index
        sampled.append(route[selected_index])

    sampled.append(route[-1])
    return sampled


def _same_position(left: RoutePoint, right: RoutePoint) -> bool:
    return (left.latitude, left.longitude) == (right.latitude, right.longitude)
