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


def test_privileged_panel_uses_vendored_leaflet_assets() -> None:
    """The HA admin origin never executes remote CDN JavaScript."""
    frontend = Path(
        "custom_components/travel_map/frontend/travel-map-panel.js"
    ).read_text(encoding="utf-8")

    assert "unpkg.com" not in frontend
    assert Path(
        "custom_components/travel_map/frontend/leaflet-1.9.4.js"
    ).is_file()
    assert Path(
        "custom_components/travel_map/frontend/leaflet-1.9.4.css"
    ).is_file()
