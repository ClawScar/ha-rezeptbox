"""Tests for the Assist intents and spoken answers of Rezeptbox."""

from __future__ import annotations

import asyncio
import inspect
import sys
import unittest
from dataclasses import dataclass
from datetime import date
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "custom_components" / "recipe_box"))

import intents as recipe_intents  # noqa: E402

TODAY = date(2026, 12, 7)  # a Monday


@dataclass
class FakeRecipe:
    """Minimal recipe with the attributes the intents read."""

    title: str
    source_url: str
    servings: int | None = 4


def plan_entries() -> list[dict[str, object]]:
    """Return a small plan for the tests."""
    return [
        {"date": "2026-12-07", "title": "Lasagne", "source_url": "https://x/1"},
        {"date": "2026-12-08", "title": "Reste", "label": "Reste", "source_url": ""},
    ]


class FindRecipeTest(unittest.TestCase):
    """Matching a spoken recipe name against the stored titles."""

    def setUp(self) -> None:
        self.recipes = {
            "https://x/1": FakeRecipe("Lasagne", "https://x/1"),
            "https://x/2": FakeRecipe("Käsespätzle mit Röstzwiebeln", "https://x/2"),
        }

    def test_exact_title(self) -> None:
        self.assertEqual(
            recipe_intents.find_recipe(self.recipes, "Lasagne").source_url,
            "https://x/1",
        )

    def test_tolerates_case_and_punctuation(self) -> None:
        self.assertEqual(
            recipe_intents.find_recipe(self.recipes, "  lasagne! ").source_url,
            "https://x/1",
        )

    def test_tolerates_umlauts_and_transliteration(self) -> None:
        self.assertEqual(
            recipe_intents.find_recipe(self.recipes, "Kaesespaetzle").source_url,
            "https://x/2",
        )
        self.assertEqual(
            recipe_intents.find_recipe(self.recipes, "käsespätzle").source_url,
            "https://x/2",
        )

    def test_accepts_part_of_the_title(self) -> None:
        self.assertEqual(
            recipe_intents.find_recipe(self.recipes, "Spätzle").source_url,
            "https://x/2",
        )

    def test_unknown_name_returns_none(self) -> None:
        self.assertIsNone(recipe_intents.find_recipe(self.recipes, "Sushi"))
        self.assertIsNone(recipe_intents.find_recipe(self.recipes, ""))

    def test_accepts_a_plain_list_and_dicts(self) -> None:
        recipes = [{"title": "Lasagne", "source_url": "https://x/1"}]
        self.assertEqual(
            recipe_intents.find_recipe(recipes, "lasagne")["source_url"],
            "https://x/1",
        )

    def test_prefers_the_better_match(self) -> None:
        recipes = {
            "a": FakeRecipe("Lasagne", "a"),
            "b": FakeRecipe("Lasagne-Suppe", "b"),
        }
        self.assertEqual(recipe_intents.find_recipe(recipes, "Lasagne").source_url, "a")


class ParseDayTest(unittest.TestCase):
    """Turning a spoken day into a date."""

    def test_day_words(self) -> None:
        self.assertEqual(recipe_intents.parse_day("heute", TODAY), TODAY)
        self.assertEqual(recipe_intents.parse_day("morgen", TODAY), date(2026, 12, 8))
        self.assertEqual(
            recipe_intents.parse_day("übermorgen", TODAY), date(2026, 12, 9)
        )
        self.assertEqual(
            recipe_intents.parse_day("tomorrow", TODAY), date(2026, 12, 8)
        )

    def test_weekday_names(self) -> None:
        self.assertEqual(
            recipe_intents.parse_day("Freitag", TODAY), date(2026, 12, 11)
        )
        self.assertEqual(
            recipe_intents.parse_day("friday", TODAY), date(2026, 12, 11)
        )
        # The same weekday is today, not next week.
        self.assertEqual(recipe_intents.parse_day("Montag", TODAY), TODAY)

    def test_dates(self) -> None:
        self.assertEqual(
            recipe_intents.parse_day("2026-12-24", TODAY), date(2026, 12, 24)
        )
        self.assertEqual(
            recipe_intents.parse_day("24.12.2026", TODAY), date(2026, 12, 24)
        )

    def test_unknown_and_empty(self) -> None:
        self.assertIsNone(recipe_intents.parse_day("irgendwann", TODAY))
        self.assertIsNone(recipe_intents.parse_day("", TODAY))
        self.assertIsNone(recipe_intents.parse_day("32.13.2026", TODAY))


class DescribeDayTest(unittest.TestCase):
    """The spoken answer for a planned or empty day."""

    def test_recipe_today(self) -> None:
        self.assertEqual(
            recipe_intents.describe_day(plan_entries(), TODAY, TODAY),
            "Heute gibt es Lasagne.",
        )

    def test_recipe_tomorrow(self) -> None:
        self.assertEqual(
            recipe_intents.describe_day(plan_entries(), date(2026, 12, 8), TODAY),
            "Morgen ist Reste geplant.",
        )

    def test_empty_day(self) -> None:
        self.assertEqual(
            recipe_intents.describe_day(plan_entries(), TODAY, TODAY),
            "Heute gibt es Lasagne.",
        )
        self.assertEqual(
            recipe_intents.describe_day([], TODAY, TODAY),
            "Für heute ist nichts geplant.",
        )
        self.assertEqual(
            recipe_intents.describe_day([], date(2026, 12, 8), TODAY),
            "Für morgen ist nichts geplant.",
        )
        self.assertEqual(
            recipe_intents.describe_day([], date(2026, 12, 20), TODAY),
            "Am 20.12.2026 ist nichts geplant.",
        )

    def test_english_answers(self) -> None:
        self.assertEqual(
            recipe_intents.describe_day(plan_entries(), TODAY, TODAY, "en"),
            "Today we're having Lasagne.",
        )
        self.assertEqual(
            recipe_intents.describe_day(plan_entries(), date(2026, 12, 8), TODAY, "en"),
            "Tomorrow, it's Reste.",
        )
        self.assertEqual(
            recipe_intents.describe_day([], TODAY, TODAY, "en"),
            "Nothing is planned for today.",
        )

    def test_planning_confirmation(self) -> None:
        self.assertEqual(
            recipe_intents.plan_speech("Lasagne", date(2026, 12, 11), TODAY),
            "Ich habe Lasagne für den 11.12.2026 eingeplant.",
        )
        self.assertEqual(
            recipe_intents.plan_speech("Lasagne", TODAY, TODAY),
            "Ich habe Lasagne für heute eingeplant.",
        )


class ShoppingSpeechTest(unittest.TestCase):
    """The spoken answer for the weekly shopping list."""

    def test_counts(self) -> None:
        self.assertIn(
            "3", recipe_intents.shopping_speech(3)
        )
        self.assertIn(
            "nichts", recipe_intents.shopping_speech(0)
        )

    def test_failure(self) -> None:
        self.assertEqual(
            recipe_intents.shopping_speech(0, "de", failed=True),
            "Die Einkaufsliste konnte nicht gefüllt werden.",
        )
        self.assertEqual(
            recipe_intents.shopping_speech(0, "en", failed=True),
            "I could not add the week to the shopping list.",
        )


class SlotTest(unittest.TestCase):
    """Reading slot values from the different intent shapes."""

    def test_slot_shapes(self) -> None:
        slot_text = recipe_intents.slot_text
        self.assertEqual(slot_text({"day": {"value": "morgen"}}, "day"), "morgen")
        self.assertEqual(
            slot_text({"recipe": {"text": " Lasagne "}}, "recipe"), "Lasagne"
        )
        self.assertEqual(slot_text({"recipe": "Lasagne"}, "recipe"), "Lasagne")
        self.assertEqual(slot_text({}, "recipe"), "")
        self.assertEqual(slot_text(None, "recipe"), "")
        self.assertEqual(slot_text({"x": {"value": ""}}, "x"), "")

    def test_language(self) -> None:
        self.assertEqual(recipe_intents.language_of("en-GB"), "en")
        self.assertEqual(recipe_intents.language_of("de-DE"), "de")
        self.assertEqual(recipe_intents.language_of(None), "de")


class SentenceTest(unittest.TestCase):
    """The sentences stay consistent with the questions and the service."""

    def test_every_group_asks_a_known_question(self) -> None:
        groups = recipe_intents._sentence_groups()
        self.assertEqual(len(groups), 4)
        for group in groups:
            self.assertIn(group["question"], recipe_intents.QUESTIONS)
            self.assertTrue(group["commands"])

    def test_plan_sentences_pass_recipe_and_date(self) -> None:
        plan_group = recipe_intents._sentence_groups()[2]
        self.assertEqual(plan_group["question"], recipe_intents._QUESTION_PLAN)
        self.assertIn("trigger.slots.recipe", plan_group["data"]["recipe"])
        self.assertIn("trigger.slots.date", plan_group["data"]["date"])

    def test_sentence_action_answers_through_the_service(self) -> None:
        group = recipe_intents._sentence_groups()[0]
        action = recipe_intents._sentence_action(group)
        self.assertEqual(action[0]["action"], "recipe_box.answer")
        self.assertEqual(action[0]["data"]["question"], recipe_intents._QUESTION_MEAL)
        self.assertIn("rezeptbox_answer.speech", action[1]["set_conversation_response"])

    def test_setup_entry_point_is_a_coroutine(self) -> None:
        self.assertTrue(
            asyncio.iscoroutinefunction(recipe_intents.async_setup_intents)
        )
        self.assertEqual(
            list(inspect.signature(recipe_intents.async_setup_intents).parameters),
            ["hass"],
        )


if __name__ == "__main__":
    unittest.main()
