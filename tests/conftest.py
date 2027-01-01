"""Shared test configuration."""

from pathlib import Path

import pytest

pytest_plugins = "pytest_homeassistant_custom_component"

SAMPLE_ROADS = Path(__file__).with_name("sample_roads.json")


@pytest.fixture(autouse=True)
def sample_roads(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give the planner made-up places along I-90 as a person's usual roads."""
    monkeypatch.setattr(
        "custom_components.travel_map.plan_manager.ROADS_FILE", str(SAMPLE_ROADS)
    )
