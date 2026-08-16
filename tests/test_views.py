"""Tests for export download helpers."""

from custom_components.travel_map.views import safe_filename


def test_safe_filename_removes_path_and_markup_characters() -> None:
    """Trip names cannot control download paths or response headers."""
    assert safe_filename("../Blue <Ridge> 2026!") == "blue-ridge-2026"
