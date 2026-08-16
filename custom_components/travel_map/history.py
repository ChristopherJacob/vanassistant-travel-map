"""Read historical locations through Home Assistant Recorder."""

from dataclasses import dataclass
from datetime import datetime

from homeassistant.components.recorder.history import state_changes_during_period
from homeassistant.core import HomeAssistant

from .models import RoutePoint
from .route import distance_meters, route_from_states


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
    """Read one entity's location history without blocking the event loop."""
    history = await hass.async_add_executor_job(
        state_changes_during_period,
        hass,
        start,
        end,
        entity_id,
        False,
        False,
        None,
        True,
    )
    points, skipped = route_from_states(history.get(entity_id.lower(), []))
    return RouteResult(points, skipped, distance_meters(points))
