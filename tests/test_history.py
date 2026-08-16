"""Tests for the Home Assistant Recorder boundary."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest

from custom_components.travel_map.const import MAX_RAW_ROUTE_POINTS
from custom_components.travel_map.history import (
    HistoryPurgedError,
    TooManyRoutePointsError,
    _get_route,
    async_get_route,
)


async def test_async_get_route_queries_state_changes_with_attributes(hass) -> None:
    """Recorder is queried read-only for one entity and an exact UTC range."""
    start = datetime(2026, 8, 1, tzinfo=UTC)
    end = datetime(2026, 8, 2, tzinfo=UTC)
    recorder = AsyncMock()
    recorder.states_manager.oldest_ts = None
    recorder.async_add_executor_job.side_effect = (
        lambda target, *args: target(*args)
    )
    with (
        patch(
            "custom_components.travel_map.history.get_instance",
            return_value=recorder,
        ),
        patch(
            "custom_components.travel_map.history.state_changes_during_period",
            return_value={"zone.home": []},
        ) as query,
    ):
        result = await async_get_route(hass, "zone.home", start, end)

    recorder.async_add_executor_job.assert_awaited_once_with(
        _get_route,
        hass,
        "zone.home",
        start,
        end,
    )
    query.assert_called_once_with(
        hass,
        start,
        end,
        "zone.home",
        False,
        False,
        MAX_RAW_ROUTE_POINTS + 1,
        True,
    )
    assert result.points == []
    assert result.distance_meters == 0


async def test_async_get_route_rejects_an_interval_before_retention(hass) -> None:
    """The UI can distinguish purged history from a stationary interval."""
    start = datetime(2026, 1, 1, tzinfo=UTC)
    end = datetime(2026, 1, 2, tzinfo=UTC)
    recorder = AsyncMock()
    recorder.states_manager.oldest_ts = datetime(
        2026, 2, 1, tzinfo=UTC
    ).timestamp()
    recorder.async_add_executor_job.side_effect = (
        lambda target, *args: target(*args)
    )
    with patch(
        "custom_components.travel_map.history.get_instance",
        return_value=recorder,
    ), pytest.raises(HistoryPurgedError):
        await async_get_route(hass, "zone.home", start, end)


async def test_async_get_route_rejects_more_than_raw_point_limit(hass) -> None:
    """A high-frequency entity cannot exhaust memory beyond the SQL limit."""

    class OversizedStates:
        def __len__(self) -> int:
            return MAX_RAW_ROUTE_POINTS + 1

    start = datetime(2026, 8, 1, tzinfo=UTC)
    end = datetime(2026, 8, 2, tzinfo=UTC)
    recorder = AsyncMock()
    recorder.states_manager.oldest_ts = None
    recorder.async_add_executor_job.side_effect = (
        lambda target, *args: target(*args)
    )
    with (
        patch(
            "custom_components.travel_map.history.get_instance",
            return_value=recorder,
        ),
        patch(
            "custom_components.travel_map.history.state_changes_during_period",
            return_value={"zone.home": OversizedStates()},
        ),pytest.raises(TooManyRoutePointsError)
    ):
        await async_get_route(hass, "zone.home", start, end)
