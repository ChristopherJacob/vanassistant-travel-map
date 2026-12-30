"""The Van trips calendar, filled from the active plan and read-only."""

from datetime import datetime, timedelta

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import plan_text
from .const import DATA_PLANNER, DOMAIN
from .plan_manager import PlanManager


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the calendar."""
    async_add_entities([TripCalendar(hass.data[DOMAIN][DATA_PLANNER], entry)])


class TripCalendar(CalendarEntity):
    """Driving days and nights of the active plan."""

    _attr_name = "Van trips"
    _attr_icon = "mdi:map-marker-path"
    _attr_should_poll = False

    def __init__(self, manager: PlanManager, entry: ConfigEntry) -> None:
        self._manager = manager
        self._attr_unique_id = f"{entry.entry_id}_van_trips"

    async def async_added_to_hass(self) -> None:
        """Follow the plan."""
        self.async_on_remove(self._manager.async_listen(self.async_write_ha_state))

    def _events(self) -> list[CalendarEvent]:
        plan = self._manager.data["plan"]
        if plan is None:
            return []
        events = []
        before = plan["from"]["name"]
        for index, day in enumerate(plan["days"]):
            place = plan_text.short(day["place"])
            fuel = [
                plan_text.stop_name(stop)
                for stop in plan["fuel"]["stops"]
                if day["from"] < stop["at"] <= day["to"]
            ]
            leave = datetime.fromisoformat(day["leave"])
            # Home Assistant refuses an event that ends before it starts.
            arrive = max(
                datetime.fromisoformat(day["arrive"]), leave + timedelta(minutes=1)
            )
            events.append(
                CalendarEvent(
                    start=leave,
                    end=arrive,
                    summary=f"Drive to {place}, {day['miles']:.0f} miles",
                    description="\n".join(
                        [
                            f"From {plan_text.short(before)}.",
                            *(f"Fuel: {f}" for f in fuel),
                        ]
                    ),
                    location=day["place"],
                    uid=f"{plan['id']}-drive-{index}",
                )
            )
            before = day["place"]
            if index < len(plan["nights"]):
                stay = plan["nights"][index]
                events.append(
                    CalendarEvent(
                        start=arrive,
                        end=max(
                            datetime.fromisoformat(plan["days"][index + 1]["leave"]),
                            arrive + timedelta(minutes=1),
                        ),
                        summary=f"Night in {place}",
                        description=". ".join(
                            part
                            for part in (
                                plan_text.stay_name(stay),
                                plan_text.pet_rule(stay),
                            )
                            if part
                        ),
                        location=stay["town"],
                        uid=f"{plan['id']}-night-{index}",
                    )
                )
        return events

    @property
    def event(self) -> CalendarEvent | None:
        """Return what is on now, or next."""
        now = dt_util.now()
        return next((e for e in self._events() if e.end_datetime_local > now), None)

    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        """Return the events that touch a period."""
        return [
            event
            for event in self._events()
            if event.end_datetime_local > start_date
            and event.start_datetime_local < end_date
        ]
