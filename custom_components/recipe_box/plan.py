"""Meal plan entries: recipes and free-text days such as leftovers."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

MAX_PLAN_LABEL = 40
UID_PREFIX = "recipe_box-meal"


def clean_plan_label(value: Any) -> str:
    """Return a short single-line label for a day without a recipe."""
    return " ".join(str(value or "").split())[:MAX_PLAN_LABEL].strip()


def make_plan_entry(
    url: str = "", servings: Any = None, label: str = ""
) -> dict[str, Any]:
    """Build one stored plan entry; a label replaces the recipe."""
    text = clean_plan_label(label)
    entry: dict[str, Any] = {
        "url": "" if text else str(url or ""),
        "servings": servings,
    }
    if text:
        entry["label"] = text
    return entry


def parse_plan_date(value: Any) -> date | None:
    """Return a ISO date or None when the value is not a real day."""
    try:
        return date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None


def build_events(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Turn plan entries into all-day calendar events.

    One event per planned day, so the meal plan shows up in Home Assistant's
    calendar and in every dashboard that renders calendar entities. Start and
    end are plain dates: Home Assistant treats those as all-day events.
    """
    events: list[dict[str, Any]] = []
    for entry in entries:
        day = parse_plan_date(entry.get("date"))
        title = str(entry.get("title") or "").strip()
        if day is None or not title:
            continue
        events.append(
            {
                "start": day,
                "end": day + timedelta(days=1),
                "summary": title,
                "description": str(entry.get("source_url") or ""),
                "uid": f"{UID_PREFIX}-{day.isoformat()}",
            }
        )
    return events


def normalize_plan_entry(entry: Any) -> dict[str, Any] | None:
    """Return a stored plan entry or None when it points at nothing."""
    if not isinstance(entry, dict):
        return None
    label = clean_plan_label(entry.get("label"))
    url = str(entry.get("url") or "")
    if not label and not url:
        return None
    return make_plan_entry(url, entry.get("servings"), label)
