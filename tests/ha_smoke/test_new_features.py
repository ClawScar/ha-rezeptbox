"""Smoke tests for the calendar, today sensor and the week services."""

from __future__ import annotations

import json

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.recipe_box.const import DOMAIN
from custom_components.recipe_box.parser import Recipe

SHOPPING_DOMAIN = "shopping_list"


def _recipe(title: str, slug: str, servings: int = 4) -> Recipe:
    """Return a small recipe with one structured ingredient."""
    return Recipe(
        title=title,
        source_url=f"https://example.com/{slug}",
        servings=servings,
        ingredients=["500 g Kartoffeln"],
        instructions=["Kochen."],
    )


async def _setup(hass: HomeAssistant, *recipes: Recipe) -> MockConfigEntry:
    """Set up the recipe box and add the given recipes."""
    entry = MockConfigEntry(domain=DOMAIN, title="Rezeptbox", data={})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    hub = entry.runtime_data
    for recipe in recipes:
        await hub.async_add_recipe(recipe)
    await hass.async_block_till_done()
    return entry


async def _setup_shopping_list(hass: HomeAssistant) -> None:
    """Set up the built-in shopping list with an empty list."""
    entry = MockConfigEntry(domain=SHOPPING_DOMAIN, data={})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    hass.data[SHOPPING_DOMAIN].items.clear()


def _plan_sensor(hass: HomeAssistant):
    """Return the meal plan sensor state."""
    for state in hass.states.async_all("sensor"):
        if isinstance(state.attributes.get("plan"), list):
            return state
    raise AssertionError("No meal plan sensor found")


def _today_sensor(hass: HomeAssistant):
    """Return the today sensor state."""
    for state in hass.states.async_all("sensor"):
        if isinstance(state.attributes.get("today"), dict):
            return state
    raise AssertionError("No today sensor found")


def _calendar_state(hass: HomeAssistant):
    """Return the meal plan calendar state."""
    for state in hass.states.async_all("calendar"):
        return state
    raise AssertionError("No meal plan calendar found")


async def test_plan_appears_in_calendar_and_today_sensor(
    hass: HomeAssistant,
) -> None:
    """A planned day shows up in the calendar and the today sensor."""
    from datetime import date

    today = date.today().isoformat()
    await _setup(hass, _recipe("Kartoffelsuppe", "kartoffelsuppe"))

    await hass.services.async_call(
        DOMAIN,
        "plan_recipe",
        {"date": today, "label": "Reste"},
        blocking=True,
    )
    await hass.async_block_till_done()

    today_state = _today_sensor(hass)
    assert today_state.entity_id == "sensor.rezeptbox_heute"
    assert today_state.state == "Reste"
    assert "tomorrow" in today_state.attributes
    assert today_state.attributes["today"]["label"] == "Reste"
    assert today_state.attributes["date"] == today

    calendar_state = _calendar_state(hass)
    assert calendar_state.entity_id == "calendar.rezeptbox_wochenplan"
    assert calendar_state.state == "on"
    assert calendar_state.attributes["message"] == "Reste"
    assert calendar_state.attributes["all_day"] is True
    assert calendar_state.attributes["start_time"].startswith(today)


async def test_week_shopping_adds_planned_recipes(hass: HomeAssistant) -> None:
    """The week service merges the planned recipes and skips label days."""
    from datetime import date, timedelta

    await _setup_shopping_list(hass)
    await _setup(hass, _recipe("Kartoffelsuppe", "woche-suppe"))

    start = date.today()
    await hass.services.async_call(
        DOMAIN,
        "plan_recipe",
        {"date": start.isoformat(), "url": "https://example.com/woche-suppe"},
        blocking=True,
    )
    await hass.services.async_call(
        DOMAIN,
        "plan_recipe",
        {"date": (start + timedelta(days=1)).isoformat(), "label": "Auswärts"},
        blocking=True,
    )
    await hass.async_block_till_done()

    result = await hass.services.async_call(
        DOMAIN,
        "add_week_to_shopping_list",
        {"date": start.isoformat()},
        blocking=True,
        return_response=True,
    )
    await hass.async_block_till_done()

    assert result["count"] == 1
    assert result["recipes"] == ["Kartoffelsuppe"]
    assert [
        str(item["name"]) for item in hass.data[SHOPPING_DOMAIN].items
    ] == ["500 g Kartoffeln"]


async def test_suggest_week_writes_open_days(hass: HomeAssistant) -> None:
    """A suggestion with apply fills the open days of the window."""
    await _setup(
        hass,
        _recipe("Kartoffelsuppe", "vorschlag-1"),
        _recipe("Lasagne", "vorschlag-2"),
        _recipe("Curry", "vorschlag-3"),
    )

    result = await hass.services.async_call(
        DOMAIN,
        "suggest_week_plan",
        {"days": 3, "apply": True},
        blocking=True,
        return_response=True,
    )
    await hass.async_block_till_done()

    assert result["applied"] is True
    assert len(result["plan"]) == 3
    assert len(_plan_sensor(hass).attributes["plan"]) == 3
    assert all(item["source_url"] for item in result["plan"])


async def test_import_recipe_file_from_content(hass: HomeAssistant) -> None:
    """A Nextcloud style JSON export is read through the service."""
    await _setup(hass)
    payload = [
        {
            "name": "Omas Apfelkuchen",
            "recipeIngredient": ["4 Äpfel", "200 g Mehl"],
            "recipeInstructions": [{"text": "Backen."}],
            "recipeYield": "8",
            "keywords": "#Kuchen",
        }
    ]

    result = await hass.services.async_call(
        DOMAIN,
        "import_recipe_file",
        {
            "content": json.dumps(payload),
            "filename": "nextcloud.json",
        },
        blocking=True,
        return_response=True,
    )
    await hass.async_block_till_done()

    assert result["imported"] == 1
    assert result["failed"] == 0
    assert result["format"] == "nextcloud"
    titles = [
        state.attributes.get("title")
        for state in hass.states.async_all("sensor")
        if state.attributes.get("source_url", "").startswith("manual://")
    ]
    assert "Omas Apfelkuchen" in titles


async def test_import_recipe_file_reports_unknown_format(
    hass: HomeAssistant,
) -> None:
    """An unusable file raises a readable validation error."""
    from homeassistant.exceptions import ServiceValidationError
    import pytest

    await _setup(hass)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            "import_recipe_file",
            {"content": "not a recipe", "filename": "notes.txt"},
            blocking=True,
            return_response=True,
        )
