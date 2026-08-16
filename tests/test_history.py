"""Tests for the Home Assistant Recorder boundary."""

from datetime import UTC, datetime
from unittest.mock import patch

from custom_components.travel_map.history import async_get_route


async def test_async_get_route_queries_state_changes_with_attributes(hass) -> None:
    """Recorder is queried read-only for one entity and an exact UTC range."""
    start = datetime(2026, 8, 1, tzinfo=UTC)
    end = datetime(2026, 8, 2, tzinfo=UTC)
    with patch(
        "custom_components.travel_map.history.state_changes_during_period",
        return_value={"zone.home": []},
    ) as query:
        result = await async_get_route(hass, "zone.home", start, end)

    query.assert_called_once_with(
        hass,
        start,
        end,
        "zone.home",
        False,
        False,
        None,
        True,
    )
    assert result.points == []
    assert result.distance_meters == 0

