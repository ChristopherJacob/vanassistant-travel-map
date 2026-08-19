"""Contract tests for the Travel Map integration brand assets."""

from pathlib import Path

import pytest
from PIL import Image

BRAND_DIR = Path("custom_components/travel_map/brand")
APPROVED_COLORS = {
    (231, 111, 81, 255),  # route coral: #E76F51
    (42, 157, 143, 255),  # destination teal: #2A9D8F
    (255, 248, 232, 255),  # van cream: #FFF8E8
    (23, 52, 58, 255),  # outline charcoal: #17343A
    (108, 198, 209, 255),  # window blue: #6CC6D1
}


@pytest.mark.parametrize(
    ("filename", "expected_size"),
    (("icon.png", (256, 256)), ("icon@2x.png", (512, 512))),
)
def test_brand_icon_contract(filename: str, expected_size: tuple[int, int]) -> None:
    """Each local brand icon is an RGBA PNG at Home Assistant's expected size."""
    with Image.open(BRAND_DIR / filename) as image:
        assert image.format == "PNG"
        assert image.mode == "RGBA"
        assert image.size == expected_size
        assert image.getchannel("A").getextrema() == (0, 255)


@pytest.mark.parametrize("filename", ("icon.png", "icon@2x.png"))
def test_brand_icon_contains_approved_palette(filename: str) -> None:
    """Every approved visual element survives rasterization at both sizes."""
    with Image.open(BRAND_DIR / filename) as image:
        assert APPROVED_COLORS <= set(image.getdata())


@pytest.mark.parametrize("filename", ("icon.png", "icon@2x.png"))
def test_brand_icon_has_transparent_corners(filename: str) -> None:
    """The four image corners remain transparent."""
    with Image.open(BRAND_DIR / filename) as image:
        width, height = image.size
        assert image.getpixel((0, 0))[3] == 0
        assert image.getpixel((width - 1, 0))[3] == 0
        assert image.getpixel((0, height - 1))[3] == 0
        assert image.getpixel((width - 1, height - 1))[3] == 0
