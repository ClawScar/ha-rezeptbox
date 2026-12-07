"""Calendar platform for Rezeptbox.

The meal plan as a calendar entity: every planned day becomes an all-day
event, so the plan is visible in Home Assistant's calendar, on dashboards and
readable by automations without going through the card.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN, NAME
from .coordinator import RecipeHub
from .plan import build_events


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add the meal plan calendar."""
    hub: RecipeHub = entry.runtime_data
    async_add_entities([RecipePlanCalendar(hub)])


class RecipePlanCalendar(CoordinatorEntity[RecipeHub], CalendarEntity):
    """The weekly meal plan as all-day calendar events."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_unique_id = f"{DOMAIN}_meal_plan_calendar"

    def __init__(self, hub: RecipeHub) -> None:
        super().__init__(hub)
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, "meal_plan")},
            name=f"{NAME} Wochenplan",
            manufacturer=NAME,
            entry_type=DeviceEntryType.SERVICE,
        )

    def _events(self, start: date, end: date) -> list[CalendarEvent]:
        """Return the plan entries overlapping the given window."""
        events: list[CalendarEvent] = []
        for item in build_events(self.coordinator.plan_entries()):
            if item["end"] <= start or item["start"] >= end:
                continue
            events.append(
                CalendarEvent(
                    start=item["start"],
                    end=item["end"],
                    summary=item["summary"],
                    description=item["description"],
                    uid=item["uid"],
                )
            )
        return events

    @property
    def event(self) -> CalendarEvent | None:
        """Return the next planned day."""
        today = dt_util.now().date()
        upcoming = [
            event
            for event in self._events(
                today - timedelta(days=1), today + timedelta(days=366)
            )
            if event.end and event.end > today
        ]
        if not upcoming:
            return None
        return min(upcoming, key=lambda event: event.start)

    async def async_get_events(
        self,
        hass: HomeAssistant,
        start_date: datetime,
        end_date: datetime,
    ) -> list[CalendarEvent]:
        """Return all planned days between two moments."""
        return self._events(start_date.date(), end_date.date())
