"""Data models for Travel Map."""

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class RoutePoint:
    """A timestamped geographic position."""

    timestamp: datetime
    latitude: float
    longitude: float

    def as_dict(self) -> dict[str, str | float]:
        """Return a JSON-serializable representation."""
        return {
            "timestamp": self.timestamp.isoformat(),
            "latitude": self.latitude,
            "longitude": self.longitude,
        }
