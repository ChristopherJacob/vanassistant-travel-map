# VanAssistant Travel Map Integration Icon Design

**Date:** 2026-08-18  
**Status:** Approved for implementation

## Goal

Create a distinctive, production-ready brand icon for the VanAssistant Travel Map custom integration. The icon must communicate RV travel and route mapping at a glance while remaining recognizable at the small sizes used throughout Home Assistant.

## Selected Direction

The selected concept is **Open Road**: a side-profile adventure van traveling along a winding route toward a destination pin.

The composition should imply forward motion without relying on text. The van should evoke the proportions of an adventure camper van while avoiding manufacturer badges, model-specific marks, or other Mercedes-Benz and Winnebago Revel trademarks.

## Visual Design

### Composition

- A simplified side-profile camper van is the primary subject.
- A bold winding route passes behind or beneath the van.
- A destination pin terminates the route in the upper-right area.
- The overall composition is centered within a square canvas with comfortable transparent margins.
- Details that disappear below 64 pixels should be removed rather than sharpened or exaggerated.

### Palette

Use the existing Travel Map interface palette:

- Route coral: `#E76F51`
- Destination teal: `#2A9D8F`
- Van cream: `#FFF8E8`
- Outline charcoal: `#17343A`
- Window blue: approximately `#6CC6D1`
- Transparent background

The charcoal outline provides sufficient separation on both light and dark Home Assistant themes, so separate dark-mode artwork is not initially required.

### Style

- Flat vector-like shapes
- Bold, rounded strokes
- Friendly rather than technical or photorealistic
- No gradients, text, shadows, badges, or fine decoration in the production artwork
- Crisp silhouette at 32, 48, and 64 pixels

## Home Assistant Assets

Add the local integration brand assets under:

```text
custom_components/travel_map/brand/
├── icon.png       # 256 × 256
└── icon@2x.png    # 512 × 512
```

Both files must be lossless PNG images with transparency. The 256-pixel file should be derived from the same master artwork as the 512-pixel file so their geometry and colors match exactly.

Home Assistant supports local brand images for custom integrations in the integration's `brand` directory. The icon is intended for integration and configuration surfaces. The existing `mdi:map-marker-path` sidebar icon remains unchanged because the custom panel configuration expects a Material Design icon name rather than a local raster brand image.

No rectangular wordmark or separate logo is included in this scope. Home Assistant can fall back to the square icon where a logo is unavailable.

## Repository Support

Add a short README note or preview only if it materially helps users identify the integration. Avoid adding generated working files or large source artifacts unless they are needed to reproduce the final PNGs.

## Acceptance Criteria

1. `icon.png` is exactly 256 × 256 pixels in RGBA PNG format.
2. `icon@2x.png` is exactly 512 × 512 pixels in RGBA PNG format.
3. Both images use a transparent background and match the approved Open Road composition and palette.
4. The van, winding coral route, and teal destination pin are recognizable at 48 pixels.
5. The icon remains legible against representative light and dark Home Assistant backgrounds.
6. No protected manufacturer logos, model names, or copied brand artwork appear in the image.
7. The integration's existing automated tests continue to pass.
8. The repository contains no unnecessary generation artifacts.

## Verification

- Inspect dimensions, PNG format, and alpha channel programmatically.
- Render the icon at 256, 64, 48, and 32 pixels on light and dark backgrounds for visual review.
- Run the existing project test suite.
- Confirm the new files are included in the integration package and visible after deployment and a Home Assistant restart or frontend cache refresh.

## References

- [Home Assistant integration brand images](https://developers.home-assistant.io/docs/core/integration/brand_images/)
- [Home Assistant brands repository specifications](https://github.com/home-assistant/brands#readme)
