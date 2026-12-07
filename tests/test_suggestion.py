"""Tests for the weekly meal plan suggestion."""

from __future__ import annotations

import random
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "custom_components" / "recipe_box"))

import suggestion  # noqa: E402

START = date(2026, 12, 7)


class FakeRecipe:
    """Minimal stand-in for parser.Recipe."""

    def __init__(
        self,
        title: str,
        url: str,
        minutes: int | None = None,
        groups: list[str] | None = None,
        servings: int | None = None,
    ) -> None:
        self.title = title
        self.source_url = url
        self.total_minutes = minutes
        self.groups = groups or []
        self.servings = servings


def recipe(index: int, **kwargs) -> FakeRecipe:
    """Return a recipe with a predictable title and URL."""
    return FakeRecipe(f"Rezept {index}", f"https://example.org/{index}", **kwargs)


class SuggestWeekTest(unittest.TestCase):
    def test_fills_only_open_days_by_default(self) -> None:
        plan = {"2026-12-08": {"url": "https://example.org/1", "servings": None}}
        result = suggestion.suggest_week(
            [recipe(index) for index in range(1, 9)],
            plan,
            start=START,
            rng=random.Random(0),
        )
        dates = [item["date"] for item in result]
        self.assertEqual(len(dates), 6)
        self.assertNotIn("2026-12-08", dates)

    def test_overwrite_replaces_planned_days(self) -> None:
        plan = {"2026-12-08": {"url": "https://example.org/9", "servings": None}}
        result = suggestion.suggest_week(
            [recipe(1), recipe(2)],
            plan,
            start=START,
            overwrite=True,
            rng=random.Random(0),
        )
        self.assertIn("2026-12-08", [item["date"] for item in result])

    def test_recently_planned_recipes_are_skipped(self) -> None:
        recent = (START - timedelta(days=3)).isoformat()
        plan = {recent: {"url": "https://example.org/1", "servings": None}}
        result = suggestion.suggest_week(
            [recipe(1), recipe(2)],
            plan,
            start=START,
            days=7,
            overwrite=True,
            rng=random.Random(0),
        )
        self.assertNotIn("https://example.org/1", [item["source_url"] for item in result])

    def test_old_plan_entries_do_not_block_a_recipe(self) -> None:
        old = (START - timedelta(days=40)).isoformat()
        plan = {old: {"url": "https://example.org/1", "servings": None}}
        pool = suggestion.candidates([recipe(1)], plan, start=START)
        self.assertEqual([item.source_url for item in pool], ["https://example.org/1"])

    def test_no_recipe_repeats_while_the_box_has_enough(self) -> None:
        result = suggestion.suggest_week(
            [recipe(index) for index in range(1, 8)],
            {},
            start=START,
            rng=random.Random(3),
        )
        urls = [item["source_url"] for item in result]
        self.assertEqual(len(urls), len(set(urls)))

    def test_small_box_still_fills_the_week_without_back_to_back_meals(self) -> None:
        result = suggestion.suggest_week(
            [recipe(1), recipe(2), recipe(3)],
            {},
            start=START,
            rng=random.Random(7),
        )
        urls = [item["source_url"] for item in result]
        self.assertEqual(len(urls), 7)
        for before, after in zip(urls, urls[1:]):
            self.assertNotEqual(before, after)

    def test_stops_when_the_box_runs_out(self) -> None:
        result = suggestion.suggest_week([recipe(1)], {}, start=START, days=7)
        self.assertEqual(len(result), 1)

    def test_empty_box_gives_no_suggestion(self) -> None:
        self.assertEqual(suggestion.suggest_week([], {}, start=START), [])

    def test_max_minutes_filters_slow_recipes(self) -> None:
        pool = suggestion.candidates(
            [recipe(1, minutes=20), recipe(2, minutes=90), recipe(3)],
            {},
            start=START,
            max_minutes=45,
        )
        self.assertEqual([item.source_url for item in pool], ["https://example.org/1"])

    def test_groups_filter_ignores_case(self) -> None:
        pool = suggestion.candidates(
            [recipe(1, groups=["Familie"]), recipe(2, groups=["Backen"])],
            {},
            start=START,
            groups=["familie"],
        )
        self.assertEqual([item.source_url for item in pool], ["https://example.org/1"])

    def test_label_days_are_left_alone(self) -> None:
        plan = {"2026-12-09": {"url": "", "label": "Reste"}}
        result = suggestion.suggest_week(
            [recipe(1), recipe(2)],
            plan,
            start=START,
            days=3,
            rng=random.Random(5),
        )
        self.assertEqual([item["date"] for item in result], ["2026-12-07", "2026-12-08"])

    def test_servings_travel_with_the_suggestion(self) -> None:
        result = suggestion.suggest_week(
            [recipe(1, servings=4)], {}, start=START, days=1
        )
        self.assertEqual(result[0]["servings"], 4)

    def test_favourites_are_preferred(self) -> None:
        favourite = recipe(1)
        other = recipe(2)
        counted = 0
        for seed in range(120):
            pick = suggestion.suggest_week(
                [favourite, other],
                {},
                favorites={"https://example.org/1"},
                start=START,
                days=1,
                rng=random.Random(seed),
            )
            counted += pick[0]["source_url"] == "https://example.org/1"
        self.assertGreater(counted, 75)

    def test_window_is_consecutive_days(self) -> None:
        days = suggestion.day_range(START, 3)
        self.assertEqual(days, [START, START + timedelta(days=1), START + timedelta(days=2)])


class BuildEventsTest(unittest.TestCase):
    def setUp(self) -> None:
        import plan as meal_plan

        self.meal_plan = meal_plan

    def test_one_all_day_event_per_plan_entry(self) -> None:
        events = self.meal_plan.build_events(
            [
                {
                    "date": "2026-12-07",
                    "title": "Lasagne",
                    "source_url": "https://example.org/1",
                }
            ]
        )
        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertEqual(event["summary"], "Lasagne")
        self.assertEqual(event["description"], "https://example.org/1")
        self.assertEqual(event["uid"], "recipe_box-meal-2026-12-07")
        self.assertEqual(event["start"], date(2026, 12, 7))
        self.assertEqual(event["end"], date(2026, 12, 8))

    def test_label_days_become_events_too(self) -> None:
        events = self.meal_plan.build_events(
            [{"date": "2026-12-08", "title": "Reste", "source_url": ""}]
        )
        self.assertEqual(events[0]["summary"], "Reste")
        self.assertEqual(events[0]["description"], "")

    def test_invalid_entries_are_ignored(self) -> None:
        events = self.meal_plan.build_events(
            [
                {"date": "not-a-date", "title": "Kaputt"},
                {"date": "2026-12-09", "title": "   "},
                {"date": "2026-12-10"},
            ]
        )
        self.assertEqual(events, [])

    def test_parse_plan_date_accepts_iso_only(self) -> None:
        self.assertEqual(
            self.meal_plan.parse_plan_date("2026-12-07T10:00:00"), date(2026, 12, 7)
        )
        self.assertIsNone(self.meal_plan.parse_plan_date("07.12.2026"))
        self.assertIsNone(self.meal_plan.parse_plan_date(None))


if __name__ == "__main__":
    unittest.main()
