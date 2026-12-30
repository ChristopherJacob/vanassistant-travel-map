"""The Trip prep list: what the plan needs done, plus the person's own items."""

from datetime import date, datetime
from uuid import uuid4

from homeassistant.components.todo import (
    TodoItem,
    TodoItemStatus,
    TodoListEntity,
    TodoListEntityFeature,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DATA_PLANNER, DOMAIN
from .plan_manager import PlanManager
from .planner import PlanError


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the list."""
    async_add_entities([TripPrepList(hass.data[DOMAIN][DATA_PLANNER], entry)])


def _due(value: str | None) -> date | datetime | None:
    if not value:
        return None
    if "T" in value:
        return datetime.fromisoformat(value)
    return date.fromisoformat(value)


class TripPrepList(TodoListEntity):
    """A normal to-do list that the plan keeps topped up."""

    _attr_name = "Trip prep"
    _attr_icon = "mdi:clipboard-check-outline"
    _attr_should_poll = False
    _attr_supported_features = (
        TodoListEntityFeature.CREATE_TODO_ITEM
        | TodoListEntityFeature.UPDATE_TODO_ITEM
        | TodoListEntityFeature.DELETE_TODO_ITEM
        | TodoListEntityFeature.MOVE_TODO_ITEM
        | TodoListEntityFeature.SET_DUE_DATE_ON_ITEM
        | TodoListEntityFeature.SET_DUE_DATETIME_ON_ITEM
        | TodoListEntityFeature.SET_DESCRIPTION_ON_ITEM
    )

    def __init__(self, manager: PlanManager, entry: ConfigEntry) -> None:
        self._manager = manager
        self._attr_unique_id = f"{entry.entry_id}_trip_prep"

    async def async_added_to_hass(self) -> None:
        """Follow the plan."""
        await super().async_added_to_hass()
        self.async_on_remove(self._manager.async_listen(self.async_write_ha_state))

    @property
    def todo_items(self) -> list[TodoItem]:
        """Return the items in the person's order."""
        return [
            TodoItem(
                uid=item["uid"],
                summary=item["summary"],
                status=(
                    TodoItemStatus.COMPLETED
                    if item["done"]
                    else TodoItemStatus.NEEDS_ACTION
                ),
                due=_due(item.get("due")),
                description=item.get("description") or None,
            )
            for item in self._manager.data["prep"]
        ]

    async def _put(self, uid: str, item: TodoItem) -> None:
        try:
            await self._manager.async_put_prep(
                {
                    "uid": uid,
                    "summary": (item.summary or "").strip()[:255],
                    "done": item.status == TodoItemStatus.COMPLETED,
                    "due": item.due.isoformat() if item.due else None,
                    "description": (item.description or "")[:2000],
                }
            )
        except PlanError as error:
            raise HomeAssistantError(str(error)) from error

    async def async_create_todo_item(self, item: TodoItem) -> None:
        """Add an item."""
        await self._put(uuid4().hex, item)

    async def async_update_todo_item(self, item: TodoItem) -> None:
        """Change an item."""
        if item.uid:
            await self._put(item.uid, item)

    async def async_delete_todo_items(self, uids: list[str]) -> None:
        """Delete items."""
        await self._manager.async_delete_prep(uids)

    async def async_move_todo_item(
        self, uid: str, previous_uid: str | None = None
    ) -> None:
        """Reorder the list."""
        await self._manager.async_move_prep(uid, previous_uid)
