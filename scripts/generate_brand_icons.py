"""Generate Home Assistant brand icons for VanAssistant Travel Map."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
BRAND_DIR = ROOT / "custom_components" / "travel_map" / "brand"
SOURCE_SIZE = 256
MASTER_SIZE = 2048
SCALE = MASTER_SIZE / SOURCE_SIZE

CORAL = "#E76F51"
TEAL = "#2A9D8F"
CREAM = "#FFF8E8"
CHARCOAL = "#17343A"
WINDOW_BLUE = "#6CC6D1"


def scaled(value: float) -> int:
    """Scale a design-space value to the oversampled master canvas."""
    return round(value * SCALE)


def points(values: Iterable[tuple[float, float]]) -> list[tuple[int, int]]:
    """Scale design-space points to master-canvas coordinates."""
    return [(scaled(x), scaled(y)) for x, y in values]


def cubic_bezier(
    start: tuple[float, float],
    control_1: tuple[float, float],
    control_2: tuple[float, float],
    end: tuple[float, float],
    steps: int = 72,
) -> list[tuple[float, float]]:
    """Sample a cubic Bezier curve for Pillow's rounded route stroke."""
    sampled: list[tuple[float, float]] = []
    for index in range(steps + 1):
        t = index / steps
        inverse = 1 - t
        x = (
            inverse**3 * start[0]
            + 3 * inverse**2 * t * control_1[0]
            + 3 * inverse * t**2 * control_2[0]
            + t**3 * end[0]
        )
        y = (
            inverse**3 * start[1]
            + 3 * inverse**2 * t * control_1[1]
            + 3 * inverse * t**2 * control_2[1]
            + t**3 * end[1]
        )
        sampled.append((x, y))
    return sampled


def paste_masked_shape(
    image: Image.Image,
    mask: Image.Image,
    fill: str,
    outline: str,
    outline_width: float,
) -> None:
    """Paste a compound filled shape with an even rounded outer outline."""
    filter_size = scaled(outline_width) * 2 + 1
    outline_mask = mask.filter(ImageFilter.MaxFilter(filter_size))
    image.paste(outline, (0, 0, MASTER_SIZE, MASTER_SIZE), outline_mask)
    image.paste(fill, (0, 0, MASTER_SIZE, MASTER_SIZE), mask)


def draw_icon() -> Image.Image:
    """Draw the approved Open Road icon on a transparent master canvas."""
    image = Image.new("RGBA", (MASTER_SIZE, MASTER_SIZE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)

    first_curve = cubic_bezier((28, 183), (54, 132), (86, 207), (116, 166))
    second_curve = cubic_bezier((116, 166), (141, 130), (130, 83), (198, 56))
    route = points(first_curve + second_curve[1:])
    draw.line(route, fill=CHARCOAL, width=scaled(34), joint="curve")
    draw.line(route, fill=CORAL, width=scaled(22), joint="curve")

    pin_mask = Image.new("L", (MASTER_SIZE, MASTER_SIZE), 0)
    pin = ImageDraw.Draw(pin_mask)
    pin.polygon(points(((177, 62), (219, 62), (198, 96))), fill=255)
    pin.ellipse((scaled(171), scaled(25), scaled(225), scaled(79)), fill=255)
    paste_masked_shape(image, pin_mask, TEAL, CHARCOAL, 4)
    draw = ImageDraw.Draw(image)
    draw.ellipse((scaled(189), scaled(43), scaled(207), scaled(61)), fill=CREAM)

    van_mask = Image.new("L", (MASTER_SIZE, MASTER_SIZE), 0)
    van = ImageDraw.Draw(van_mask)
    van.rounded_rectangle(
        (scaled(35), scaled(163), scaled(193), scaled(209)),
        radius=scaled(12),
        fill=255,
    )
    van.rounded_rectangle(
        (scaled(54), scaled(123), scaled(166), scaled(180)),
        radius=scaled(11),
        fill=255,
    )
    paste_masked_shape(image, van_mask, CREAM, CHARCOAL, 4)

    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle(
        (scaled(69), scaled(136), scaled(108), scaled(164)),
        radius=scaled(3),
        fill=WINDOW_BLUE,
    )
    draw.rounded_rectangle(
        (scaled(118), scaled(136), scaled(153), scaled(164)),
        radius=scaled(5),
        fill=WINDOW_BLUE,
    )
    draw.rounded_rectangle(
        (scaled(65), scaled(176), scaled(136), scaled(187)),
        radius=scaled(5),
        fill=CORAL,
    )

    for center_x in (70, 164):
        draw.ellipse(
            (scaled(center_x - 20), scaled(188), scaled(center_x + 20), scaled(228)),
            fill=CHARCOAL,
        )
        draw.ellipse(
            (scaled(center_x - 8), scaled(200), scaled(center_x + 8), scaled(216)),
            fill=CREAM,
        )

    return image


def main() -> None:
    """Write the standard- and high-density Home Assistant brand icons."""
    BRAND_DIR.mkdir(parents=True, exist_ok=True)
    master = draw_icon()
    for filename, size in (("icon.png", 256), ("icon@2x.png", 512)):
        output = master.resize((size, size), Image.Resampling.LANCZOS)
        output.save(BRAND_DIR / filename, format="PNG", optimize=True)


if __name__ == "__main__":
    main()
