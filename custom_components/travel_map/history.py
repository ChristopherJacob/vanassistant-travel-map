"""Read historical locations through Home Assistant Recorder."""

from dataclasses import dataclass
from datetime import UTC, datetime

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.db_schema import States
from homeassistant.components.recorder.history import get_significant_states
from homeassistant.components.recorder.util import session_scope
from homeassistant.core import HomeAssistant
from sqlalchemy import func, select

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


def _count_states_during_period(
    hass: HomeAssistant,
    entity_id: str,
    start: datetime,
    end: datetime,
) -> int:
    """Count an entity's Recorder rows before loading their attributes."""
    with session_scope(hass=hass, read_only=True) as session:
        metadata_id = get_instance(hass).states_meta_manager.get(
            entity_id.lower(), session, False
        )
        if metadata_id is None:
            return 0
        statement = (
            select(func.count())
            .select_from(States)
            .where(
                States.metadata_id == metadata_id,
                States.last_updated_ts > start.timestamp(),
                States.last_updated_ts < end.timestamp(),
            )
        )
        return session.scalar(statement) or 0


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
    if (
        _count_states_during_period(hass, entity_id, start, end)
        > MAX_RAW_ROUTE_POINTS
    ):
        raise TooManyRoutePointsError
    history = get_significant_states(
        hass,
        start,
        end,
        entity_ids=[entity_id.lower()],
        include_start_time_state=True,
        significant_changes_only=False,
        minimal_response=False,
        no_attributes=False,
        compressed_state_format=False,
    )
    states = history.get(entity_id.lower(), [])
    if len(states) > MAX_RAW_ROUTE_POINTS:
        raise TooManyRoutePointsError
    points, skipped = route_from_states(states)
    return RouteResult(points, skipped, distance_meters(points))
