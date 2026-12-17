"""Data models for Travel Map."""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from .const import ROUTE_PENDING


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


@dataclass(frozen=True, slots=True)
class Trip:
    """Metadata that identifies a named historical journey."""

    id: str
    name: str
    entity_id: str
    start: datetime
    end: datetime
    point_count: int
    distance_meters: float
    created_at: datetime
    route_status: str = ROUTE_PENDING

    def as_dict(self) -> dict[str, Any]:
        """Return the stable on-disk representation."""
        return {
            "id": self.id,
            "name": self.name,
            "entity_id": self.entity_id,
            "start": self.start.astimezone(UTC).isoformat(),
            "end": self.end.astimezone(UTC).isoformat(),
            "point_count": self.point_count,
            "distance_meters": self.distance_meters,
            "created_at": self.created_at.astimezone(UTC).isoformat(),
            "route_status": self.route_status,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Trip":
        """Restore a trip saved by :meth:`as_dict`."""
        return cls(
            id=data["id"],
            name=data["name"],
            entity_id=data["entity_id"],
            start=datetime.fromisoformat(data["start"]),
            end=datetime.fromisoformat(data["end"]),
            point_count=int(data["point_count"]),
            distance_meters=float(data["distance_meters"]),
            created_at=datetime.fromisoformat(data["created_at"]),
            route_status=data.get("route_status", ROUTE_PENDING),
        )
