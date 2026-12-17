# VanAssistant Integration Icon Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add the approved Open Road van-and-route icon as reproducible, validated Home Assistant integration brand assets and publish them to the repository and live VanAssistant installation.

**Architecture:** A small Pillow generator will draw the approved flat artwork on an oversampled transparent canvas, then downsample it into Home Assistant's required 256- and 512-pixel PNG files. Asset-contract tests will verify dimensions, format, transparency, palette, and transparent margins; the README and integration version will identify the new branded release.

**Tech Stack:** Python 3.13, Pillow (already installed through `staticmap`), pytest, Home Assistant local integration branding, Git, SSH/SCP

---

## File Structure

- Create `scripts/generate_brand_icons.py`: reproducible source of truth for the Open Road artwork and both PNG sizes.
- Create `custom_components/travel_map/brand/icon.png`: 256 × 256 Home Assistant integration icon.
- Create `custom_components/travel_map/brand/icon@2x.png`: 512 × 512 high-density integration icon.
- Create `tests/test_brand.py`: automated brand asset contract and palette checks.
- Modify `README.md`: show the new icon and document the regeneration command.
- Modify `custom_components/travel_map/manifest.json`: bump the integration to version 0.1.2.
- Modify `pyproject.toml`: keep project version aligned at 0.1.2.

### Task 1: Define the Brand Asset Contract

**Files:**
- Create: `tests/test_brand.py`

- [ ] **Step 1: Write tests for the required Home Assistant brand files**

Create `tests/test_brand.py` with:

```python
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
def test_brand_icon_has_transparent_safe_area(filename: str) -> None:
    """Transparent corners keep the artwork clear of Home Assistant cropping."""
    with Image.open(BRAND_DIR / filename) as image:
        width, height = image.size
        assert image.getpixel((0, 0))[3] == 0
        assert image.getpixel((width - 1, 0))[3] == 0
        assert image.getpixel((0, height - 1))[3] == 0
        assert image.getpixel((width - 1, height - 1))[3] == 0
```

- [ ] **Step 2: Run the focused test and verify it fails because the assets do not exist**

Run:

```bash
.venv/bin/pytest tests/test_brand.py -q
```

Expected: 6 failures containing `FileNotFoundError` for `custom_components/travel_map/brand/icon.png` and `icon@2x.png`.

- [ ] **Step 3: Commit the failing asset contract**

```bash
git add tests/test_brand.py
git commit -m "test: define integration brand asset contract"
```

### Task 2: Generate the Approved Open Road Artwork

**Files:**
- Create: `scripts/generate_brand_icons.py`
- Create: `custom_components/travel_map/brand/icon.png`
- Create: `custom_components/travel_map/brand/icon@2x.png`

- [ ] **Step 1: Add the deterministic oversampled artwork generator**

Create `scripts/generate_brand_icons.py` with:

```python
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
    pin.ellipse(
        (scaled(171), scaled(25), scaled(225), scaled(79)),
        fill=255,
    )
    paste_masked_shape(image, pin_mask, TEAL, CHARCOAL, 4)
    draw = ImageDraw.Draw(image)
    draw.ellipse(
        (scaled(189), scaled(43), scaled(207), scaled(61)),
        fill=CREAM,
    )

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
            (
                scaled(center_x - 20),
                scaled(188),
                scaled(center_x + 20),
                scaled(228),
            ),
            fill=CHARCOAL,
        )
        draw.ellipse(
            (
                scaled(center_x - 8),
                scaled(200),
                scaled(center_x + 8),
                scaled(216),
            ),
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
```

- [ ] **Step 2: Generate both PNG assets**

Run:

```bash
.venv/bin/python scripts/generate_brand_icons.py
```

Expected: `custom_components/travel_map/brand/icon.png` and `icon@2x.png` are created without console errors.

- [ ] **Step 3: Run the focused contract tests**

Run:

```bash
.venv/bin/pytest tests/test_brand.py -q
```

Expected: `6 passed`.

- [ ] **Step 4: Inspect both files and the small-size rendering**

Open `custom_components/travel_map/brand/icon@2x.png` and `icon.png` with the workspace image viewer. Confirm the coral winding route, cream side-profile van, and teal destination pin are recognizable, the background is transparent, no protected manufacturer marks appear, and the 256-pixel asset remains clear when displayed at 48 pixels.

- [ ] **Step 5: Run the generator again and verify deterministic output**

Run:

```bash
shasum -a 256 custom_components/travel_map/brand/icon.png custom_components/travel_map/brand/icon@2x.png
.venv/bin/python scripts/generate_brand_icons.py
shasum -a 256 custom_components/travel_map/brand/icon.png custom_components/travel_map/brand/icon@2x.png
```

Expected: the before and after hashes match for each file.

- [ ] **Step 6: Commit the generator and generated assets**

```bash
git add scripts/generate_brand_icons.py custom_components/travel_map/brand/icon.png custom_components/travel_map/brand/icon@2x.png
git commit -m "feat: add Travel Map integration icon"
```

### Task 3: Present and Version the Brand

**Files:**
- Modify: `README.md:1`
- Modify: `README.md` development section
- Modify: `custom_components/travel_map/manifest.json`
- Modify: `pyproject.toml`

- [ ] **Step 1: Add the icon preview above the README title**

Insert this block before `# VanAssistant Travel Map`:

```html
<p align="center">
  <img src="custom_components/travel_map/brand/icon.png" width="128" height="128" alt="VanAssistant Travel Map icon">
</p>
```

- [ ] **Step 2: Document deterministic asset regeneration**

Add the following after the Development command block and before the acceptance-test sentence:

````markdown
### Brand assets

The Home Assistant integration icons are generated from the approved palette and geometry:

```bash
.venv/bin/python scripts/generate_brand_icons.py
.venv/bin/pytest tests/test_brand.py -q
```
````

- [ ] **Step 3: Bump the integration and project version to 0.1.2**

Change `custom_components/travel_map/manifest.json` from:

```json
"version": "0.1.1"
```

to:

```json
"version": "0.1.2"
```

Change `pyproject.toml` from:

```toml
version = "0.1.1"
```

to:

```toml
version = "0.1.2"
```

- [ ] **Step 4: Run documentation and metadata checks**

Run:

```bash
.venv/bin/pytest tests/test_manifest.py tests/test_brand.py -q
.venv/bin/ruff check scripts/generate_brand_icons.py tests/test_brand.py
git diff --check
```

Expected: all tests pass, Ruff reports `All checks passed!`, and `git diff --check` prints no output.

- [ ] **Step 5: Commit the README and version bump**

```bash
git add README.md custom_components/travel_map/manifest.json pyproject.toml
git commit -m "docs: publish branded integration release"
```

### Task 4: Verify the Complete Repository

**Files:**
- Verify only; no planned file changes

- [ ] **Step 1: Run the complete Python test suite**

Run:

```bash
.venv/bin/pytest -q
```

Expected: every backend and asset test passes.

- [ ] **Step 2: Run Python linting**

Run:

```bash
.venv/bin/ruff check custom_components tests scripts
```

Expected: `All checks passed!`.

- [ ] **Step 3: Run the frontend test suite**

Run:

```bash
npm test
```

Expected: all Web Test Runner tests pass with zero failures.

- [ ] **Step 4: Verify the final repository state**

Run:

```bash
git status --short
git log -4 --oneline
```

Expected: the working tree is clean and the brand test, icon, and release commits appear at the top of the log.

### Task 5: Publish and Validate the Icon

**Files:**
- Deploy: `custom_components/travel_map/brand/icon.png`
- Deploy: `custom_components/travel_map/brand/icon@2x.png`
- Deploy: `custom_components/travel_map/manifest.json`

- [ ] **Step 1: Push the completed commits to GitHub**

Run:

```bash
git push origin main
```

Expected: Git reports that `main` was pushed to the configured `origin` without rejection.

- [ ] **Step 2: Create the live brand directory on VanAssistant**

Run:

```bash
ssh va 'mkdir -p /config/custom_components/travel_map/brand'
```

Expected: command exits successfully without output.

- [ ] **Step 3: Copy the new assets and version metadata to VanAssistant**

Run:

```bash
scp custom_components/travel_map/brand/icon.png custom_components/travel_map/brand/icon@2x.png va:/config/custom_components/travel_map/brand/
scp custom_components/travel_map/manifest.json va:/config/custom_components/travel_map/manifest.json
```

Expected: SCP reports both icon files and the manifest transferred successfully.

- [ ] **Step 4: Verify the deployed files without changing Home Assistant state**

Run:

```bash
ssh va 'ls -l /config/custom_components/travel_map/brand/icon.png /config/custom_components/travel_map/brand/icon@2x.png && grep '"version"' /config/custom_components/travel_map/manifest.json'
```

Expected: both files exist and the manifest reports `"version": "0.1.2"`.

- [ ] **Step 5: Restart Home Assistant through its UI and verify the brand icon**

After the user restarts Home Assistant, open **Settings → Devices & services → Travel Map**. Hard-refresh the frontend if necessary and confirm the Open Road icon appears on the integration surface in both light and dark themes. The sidebar should continue to show `mdi:map-marker-path`; that is intentional and outside the raster brand-image surface.

- [ ] **Step 6: Record the final verification evidence**

Run:

```bash
git status --short
git rev-parse --short HEAD
git ls-remote --heads origin main
```

Expected: the working tree is clean, the local short commit identifies the branded release, and the remote `main` hash matches the local `HEAD` hash.
