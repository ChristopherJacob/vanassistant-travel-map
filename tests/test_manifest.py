"""Tests for the Travel Map integration manifest."""

import json
from pathlib import Path


def test_manifest_declares_a_config_flow_and_runtime_dependencies() -> None:
    """The custom integration is discoverable and self-contained."""
    manifest = json.loads(
        Path("custom_components/travel_map/manifest.json").read_text(encoding="utf-8")
    )

    assert manifest["domain"] == "travel_map"
    assert manifest["config_flow"] is True
    assert manifest["integration_type"] == "service"
    assert manifest["requirements"] == ["staticmap==0.5.7", "reportlab==4.2.5"]
