"""Constants for the Travel Map integration."""

from typing import Final

DOMAIN: Final = "travel_map"
DATA_STORE: Final = "store"
DATA_COMMANDS_REGISTERED: Final = "commands_registered"
DATA_STATIC_REGISTERED: Final = "static_registered"
DATA_VIEW_REGISTERED: Final = "view_registered"
CONF_ROUTE_ENTITY_ID: Final = "route_entity_id"
DEFAULT_ROUTE_ENTITY_ID: Final = "zone.home"
PANEL_URL_PATH: Final = "travel-map"
PANEL_ELEMENT_NAME: Final = "travel-map-panel"
STATIC_URL: Final = f"/api/{DOMAIN}/static"
EXPORT_URL: Final = f"/api/{DOMAIN}/export"
STORE_KEY: Final = f"{DOMAIN}.trips"
STORE_VERSION: Final = 1
ROUTE_STORE_KEY_PREFIX: Final = f"{DOMAIN}.route."
ROUTE_STORE_VERSION: Final = 1
ROUTE_PENDING: Final = "pending"
ROUTE_COMPLETE: Final = "complete"
ROUTE_PARTIAL: Final = "partial"
ROUTE_UNAVAILABLE: Final = "unavailable"
ARCHIVED_STATUSES: Final = frozenset({ROUTE_COMPLETE, ROUTE_PARTIAL})
MAX_PREVIEW_POINTS: Final = 5_000
MAX_EXPORT_POINTS: Final = 20_000
MAX_TRIP_NAME_LENGTH: Final = 80
MAX_TRIP_DURATION_DAYS: Final = 180
MAX_RAW_ROUTE_POINTS: Final = 300_000
