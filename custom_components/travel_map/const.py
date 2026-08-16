"""Constants for the Travel Map integration."""

from typing import Final

DOMAIN: Final = "travel_map"
DATA_STORE: Final = "store"
CONF_ROUTE_ENTITY_ID: Final = "route_entity_id"
DEFAULT_ROUTE_ENTITY_ID: Final = "zone.home"
PANEL_URL_PATH: Final = "travel-map"
PANEL_ELEMENT_NAME: Final = "travel-map-panel"
STATIC_URL: Final = f"/api/{DOMAIN}/static"
EXPORT_URL: Final = f"/api/{DOMAIN}/export"
STORE_KEY: Final = f"{DOMAIN}.trips"
STORE_VERSION: Final = 1
MAX_PREVIEW_POINTS: Final = 5_000
MAX_EXPORT_POINTS: Final = 20_000
