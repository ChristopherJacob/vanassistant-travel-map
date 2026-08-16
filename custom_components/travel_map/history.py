"""Read historical locations through Home Assistant Recorder."""

from dataclasses import dataclass
from datetime import UTC, datetime

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.history import state_changes_during_period
from homeassistant.core import HomeAssistant

from .const import MAX_RAW_ROUTE_POINTS
from .models import RoutePoint
from .route import distance_meters, route_from_states


class HistoryPurgedError(ValueError):
    """The complete requested interval predates retained Recorder states."""


class TooManyRoutePointsError(ValueError):
    """The selected interval exceeds the bounded raw-state limit."""


@dataclass(frozen=True, slots=True)
class RouteResult:
    """A validated route and diagnostics derived from Recorder."""

    points: list[RoutePoint]
    skipped_points: int
    distance_meters: float


async def async_get_route(
    hass: HomeAssistant,
    entity_id: str,
    start: datetime,
    end: datetime,
) -> RouteResult:
    """Read and derive one route entirely on Recorder's executor."""
    return await get_instance(hass).async_add_executor_job(
        _get_route,
        hass,
        entity_id,
        start,
        end,
    )


def _get_route(
    hass: HomeAssistant,
    entity_id: str,
    start: datetime,
    end: datetime,
) -> RouteResult:
    """Synchronously query and derive a route on Recorder's executor."""
    oldest_timestamp = get_instance(hass).states_manager.oldest_ts
    if oldest_timestamp is not None and end.timestamp() < oldest_timestamp:
        retention_start = datetime.fromtimestamp(oldest_timestamp, tz=UTC)
        raise HistoryPurgedError(
            f"Recorder history begins at {retention_start.isoformat()}"
        )
    history = state_changes_during_period(
        hass,
        start,
        end,
        entity_id,
        False,
        False,
        MAX_RAW_ROUTE_POINTS + 1,
        True,
    )
    states = history.get(entity_id.lower(), [])
    if len(states) > MAX_RAW_ROUTE_POINTS:
        raise TooManyRoutePointsError
    points, skipped = route_from_states(states)
    return RouteResult(points, skipped, distance_meters(points))
