"""Assist intents and sentence triggers for Rezeptbox.

The module keeps every Home Assistant import behind a function or a
``try``/``except`` so the pure helpers can be unit tested without Home
Assistant installed. Home Assistant 2025.1 has no conversation trigger and no
public way for a custom integration to ship hassil sentences: in that case the
intent handlers are still registered (reachable through ``intent_script`` and
automations) and the sentence registration fails silently on debug level.
"""

from __future__ import annotations

import logging
import re
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

try:  # Imported as part of the integration.
    from .const import DATA_HUB, DOMAIN
except ImportError:  # Imported as a top-level module by the unit tests.
    DATA_HUB = "hub"
    DOMAIN = "recipe_box"

_LOGGER = logging.getLogger(__name__)

SERVICE_ANSWER = "answer"

INTENT_TODAY = "RecipeBoxGetTodayMeal"
INTENT_PLAN = "RecipeBoxPlanMeal"
INTENT_WEEK_SHOPPING = "RecipeBoxWeekShopping"

_DATA_KEY = f"{DOMAIN}_intents"
_QUESTION_MEAL = "meal"
_QUESTION_PLAN = "plan"
_QUESTION_SHOPPING = "week_shopping"
QUESTIONS = (_QUESTION_MEAL, _QUESTION_PLAN, _QUESTION_SHOPPING)

# Weekday names Assist may hear. ``None`` marks a spoken day word.
_WEEKDAYS = {
    "montag": 0,
    "monday": 0,
    "dienstag": 1,
    "tuesday": 1,
    "mittwoch": 2,
    "wednesday": 2,
    "donnerstag": 3,
    "thursday": 3,
    "freitag": 4,
    "friday": 4,
    "samstag": 5,
    "sonnabend": 5,
    "saturday": 5,
    "sonntag": 6,
    "sunday": 6,
}

_DAY_WORDS = {
    "heute": 0,
    "today": 0,
    "morgen": 1,
    "tomorrow": 1,
    "übermorgen": 2,
    "uebermorgen": 2,
    "day after tomorrow": 2,
}

_TRANSLITERATION = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})


# ---------------------------------------------------------------------------
# Pure helpers (no Home Assistant imports)
# ---------------------------------------------------------------------------


def normalize_name(value: Any) -> str:
    """Reduce a name to lowercase words without punctuation or umlauts."""
    text = str(value or "").casefold()
    text = text.replace("ä", "a").replace("ö", "o").replace("ü", "u")
    text = text.replace("ß", "ss")
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def _transliterated(value: Any) -> str:
    """Return the German transliteration (ä → ae) for a second comparison."""
    text = str(value or "").casefold().translate(_TRANSLITERATION)
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def _name_variants(value: Any) -> set[str]:
    """Return the two spellings a name can be spoken or typed with."""
    return {normalize_name(value), _transliterated(value)} - {""}


def _score(title: str, query: str) -> int:
    """Rate how well a title matches a spoken recipe name."""
    if not title or not query:
        return 0
    if title == query:
        return 100
    if title.startswith(query) or query.startswith(title):
        return 80
    if query in title or title in query:
        return 60
    words = set(title.split())
    wanted = query.split()
    if wanted and all(any(word.startswith(part) for word in words) for part in wanted):
        return 40
    return 0


def recipe_title(item: Any) -> str:
    """Return the title of a recipe object or dictionary."""
    if isinstance(item, dict):
        return str(item.get("title") or "")
    return str(getattr(item, "title", "") or "")


def find_recipe(recipes: Any, name: Any) -> Any | None:
    """Return the best matching recipe for a spoken name.

    ``recipes`` is either the hub mapping (URL → recipe) or a plain list. The
    match tolerates case, umlauts, punctuation and a missing part of the title.
    """
    query_variants = _name_variants(name)
    if not query_variants:
        return None
    items = list(recipes.values()) if hasattr(recipes, "values") else list(recipes)
    best: Any | None = None
    best_score = 0
    for item in items:
        title_variants = _name_variants(recipe_title(item))
        score = max(
            (
                _score(title, query)
                for title in title_variants
                for query in query_variants
            ),
            default=0,
        )
        if score > best_score:
            best, best_score = item, score
    return best if best_score >= 40 else None


def parse_day(value: Any, today: date | None = None) -> date | None:
    """Return the date a spoken or typed day refers to, or ``None``.

    Understands ``heute``/``morgen``/``übermorgen``, weekday names in German
    and English, ISO dates (``2026-12-08``) and German dates (``08.12.2026``).
    """
    today = today or date.today()
    text = " ".join(str(value or "").casefold().split())
    if not text:
        return None
    if text in _DAY_WORDS:
        return today + timedelta(days=_DAY_WORDS[text])
    if text in _WEEKDAYS:
        delta = (_WEEKDAYS[text] - today.weekday()) % 7
        return today + timedelta(days=delta)
    for pattern, read in (
        (
            r"^(\d{4})-(\d{2})-(\d{2})$",
            lambda m: (int(m[1]), int(m[2]), int(m[3])),
        ),
        (
            r"^(\d{1,2})\.(\d{1,2})\.(\d{4})$",
            lambda m: (int(m[3]), int(m[2]), int(m[1])),
        ),
    ):
        match = re.match(pattern, text)
        if not match:
            continue
        try:
            return date(*read(match))
        except ValueError:
            return None
    return None


def plan_entry_for(entries: list[dict[str, Any]], day: date) -> dict[str, Any] | None:
    """Return the plan entry of one day, if any."""
    iso = day.isoformat()
    for entry in entries or []:
        if str(entry.get("date") or "") == iso:
            return entry
    return None


def day_word(day: date, today: date, language: str = "de") -> str:
    """Return the natural name of a day relative to today."""
    delta = (day - today).days
    if language == "en":
        if delta == 0:
            return "today"
        if delta == 1:
            return "tomorrow"
        return f"on {day.strftime('%Y-%m-%d')}"
    if delta == 0:
        return "heute"
    if delta == 1:
        return "morgen"
    return f"am {day.strftime('%d.%m.%Y')}"


def describe_day(
    entries: list[dict[str, Any]],
    day: date,
    today: date | None = None,
    language: str = "de",
) -> str:
    """Return the spoken answer for one planned day."""
    today = today or date.today()
    entry = plan_entry_for(entries, day)
    if language == "en":
        when = day_word(day, today, "en")
        if entry is None:
            if when == "today":
                return "Nothing is planned for today."
            if when == "tomorrow":
                return "Nothing is planned for tomorrow."
            return f"Nothing is planned for {when[3:]}."
        title = str(entry.get("title") or "").strip()
        if entry.get("label"):
            return f"{when.capitalize()}, it's {title}."
        return f"{when.capitalize()} we're having {title}."
    when = day_word(day, today)
    if entry is None:
        if when == "heute":
            return "Für heute ist nichts geplant."
        if when == "morgen":
            return "Für morgen ist nichts geplant."
        return f"Am {day.strftime('%d.%m.%Y')} ist nichts geplant."
    title = str(entry.get("title") or "").strip()
    if entry.get("label"):
        return f"{when.capitalize()} ist {title} geplant."
    return f"{when.capitalize()} gibt es {title}."


def plan_speech(
    title: str, day: date, today: date | None = None, language: str = "de"
) -> str:
    """Return the confirmation for a newly planned recipe."""
    today = today or date.today()
    if language == "en":
        return f"I planned {title} for {day_word(day, today, 'en')}."
    delta = (day - today).days
    if delta in (0, 1):
        return f"Ich habe {title} für {day_word(day, today)} eingeplant."
    return f"Ich habe {title} für den {day.strftime('%d.%m.%Y')} eingeplant."


def shopping_speech(count: int, language: str = "de", failed: bool = False) -> str:
    """Return the answer for the weekly shopping list request."""
    if language == "en":
        if failed:
            return "I could not add the week to the shopping list."
        if count <= 0:
            return "Nothing in the meal plan can go on the shopping list."
        return f"I added {count} recipe(s) from the meal plan to the shopping list."
    if failed:
        return "Die Einkaufsliste konnte nicht gefüllt werden."
    if count <= 0:
        return (
            "Im Wochenplan steht gerade nichts, "
            "was ich auf die Einkaufsliste setzen könnte."
        )
    return (
        f"Ich habe {count} Rezept(e) aus dem Wochenplan "
        "auf die Einkaufsliste gesetzt."
    )


def slot_text(slots: Any, name: str) -> str:
    """Return one slot value as text, whatever shape the intent provides."""
    if not isinstance(slots, dict):
        return ""
    slot = slots.get(name)
    if slot is None:
        return ""
    if isinstance(slot, dict):
        for key in ("value", "text"):
            if slot.get(key) not in (None, ""):
                return str(slot[key]).strip()
        return ""
    return str(slot).strip()


def language_of(value: Any, fallback: str = "de") -> str:
    """Return ``en`` for English installations, ``de`` otherwise."""
    text = str(value or "").casefold()
    return "en" if text.startswith("en") else fallback


# ---------------------------------------------------------------------------
# Home Assistant glue
# ---------------------------------------------------------------------------


def _hub(hass: HomeAssistant) -> Any | None:
    """Return the active recipe hub, if the integration is set up."""
    hub = (hass.data.get(DOMAIN) or {}).get(DATA_HUB)
    if hub is not None:
        return hub
    for entry in hass.config_entries.async_entries(DOMAIN):
        hub = getattr(entry, "runtime_data", None)
        if hub is not None:
            return hub
    return None


def _today() -> date:
    """Return today's date in Home Assistant's time zone."""
    try:
        from homeassistant.util import dt as dt_util

        return dt_util.now().date()
    except Exception:  # pragma: no cover - only reached without Home Assistant
        return date.today()


async def _answer(
    hass: HomeAssistant,
    question: str,
    recipe: str = "",
    day_value: str = "",
    language: str = "de",
) -> str:
    """Answer one Rezeptbox question, shared by intents, sentences and service."""
    hub = _hub(hass)
    if hub is None:
        return (
            "The recipe box is not set up."
            if language == "en"
            else "Die Rezeptbox ist nicht eingerichtet."
        )
    today = _today()

    if question == _QUESTION_MEAL:
        day = parse_day(day_value, today) or today
        return describe_day(hub.plan_entries(), day, today, language)

    if question == _QUESTION_PLAN:
        if not str(recipe or "").strip():
            if language == "en":
                return "Which recipe should I plan?"
            return "Welches Rezept soll ich einplanen?"
        day = parse_day(day_value, today)
        if day is None:
            return "For which day?" if language == "en" else "Für welchen Tag?"
        match = find_recipe(hub.recipes, recipe)
        if match is None:
            return (
                f"I don't know a recipe called {recipe}."
                if language == "en"
                else f"Ich kenne kein Rezept namens {recipe}."
            )
        await hub.async_set_plan(
            day.isoformat(),
            getattr(match, "source_url", ""),
            getattr(match, "servings", None),
        )
        return plan_speech(recipe_title(match), day, today, language)

    if question == _QUESTION_SHOPPING:
        if not hass.services.has_service(DOMAIN, "add_week_to_shopping_list"):
            return shopping_speech(0, language, failed=True)
        try:
            response = await hass.services.async_call(
                DOMAIN,
                "add_week_to_shopping_list",
                {},
                blocking=True,
                return_response=True,
            )
        except Exception as err:  # noqa: BLE001 - never break the assistant
            _LOGGER.debug("Weekly shopping list failed: %s", err)
            return shopping_speech(0, language, failed=True)
        count = 0
        if isinstance(response, dict):
            try:
                count = int(response.get("count") or 0)
            except (TypeError, ValueError):
                count = 0
        return shopping_speech(count, language)

    if language == "en":
        return "That question is not supported."
    return "Diese Frage kenne ich nicht."


async def _async_answer_service(hass: HomeAssistant, call: Any) -> dict[str, str]:
    """Service handler behind the spoken sentences and for intent scripts."""
    language = language_of(hass.config.language)
    speech = await _answer(
        hass,
        str(call.data.get("question") or _QUESTION_MEAL),
        recipe=str(call.data.get("recipe") or ""),
        day_value=str(call.data.get("date") or ""),
        language=language,
    )
    return {"speech": speech}


def _register_answer_service(hass: HomeAssistant) -> None:
    """Register ``recipe_box.answer`` once, used by the sentence triggers."""
    from functools import partial

    import voluptuous as vol
    from homeassistant.core import SupportsResponse
    from homeassistant.helpers import config_validation as cv

    if hass.services.has_service(DOMAIN, SERVICE_ANSWER):
        return
    schema = vol.Schema(
        {
            vol.Required("question"): vol.In(QUESTIONS),
            vol.Optional("recipe", default=""): cv.string,
            vol.Optional("date", default=""): cv.string,
        }
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_ANSWER,
        partial(_async_answer_service, hass),
        schema=schema,
        supports_response=SupportsResponse.OPTIONAL,
    )


def _build_intent_handlers() -> list[Any]:
    """Create the intent handlers (imports Home Assistant lazily)."""
    from homeassistant.helpers import intent as ha_intent

    class _RecipeBoxIntent(ha_intent.IntentHandler):
        """Base class for the Rezeptbox intents."""

        async def async_handle(self, intent_obj: Any) -> Any:
            slots = getattr(intent_obj, "slots", None) or {}
            language = language_of(getattr(intent_obj, "language", None))
            speech = await self.async_speech(intent_obj, slots, language)
            response = intent_obj.create_response()
            response.async_set_speech(speech)
            return response

        async def async_speech(
            self, intent_obj: Any, slots: Any, language: str
        ) -> str:  # pragma: no cover - overridden
            raise NotImplementedError

    class TodayIntent(_RecipeBoxIntent):
        """Answer what is planned for today or tomorrow."""

        intent_type = INTENT_TODAY
        description = (
            "Tells which meal the Rezeptbox has planned for today or tomorrow."
        )

        async def async_speech(
            self, intent_obj: Any, slots: Any, language: str
        ) -> str:
            return await _answer(
                intent_obj.hass,
                _QUESTION_MEAL,
                day_value=slot_text(slots, "day"),
                language=language,
            )

    class PlanIntent(_RecipeBoxIntent):
        """Plan a recipe for a spoken day."""

        intent_type = INTENT_PLAN
        description = "Plans a Rezeptbox recipe for a day."

        async def async_speech(
            self, intent_obj: Any, slots: Any, language: str
        ) -> str:
            return await _answer(
                intent_obj.hass,
                _QUESTION_PLAN,
                recipe=slot_text(slots, "recipe"),
                day_value=slot_text(slots, "date"),
                language=language,
            )

    class WeekShoppingIntent(_RecipeBoxIntent):
        """Put the visible week's recipes on the shopping list."""

        intent_type = INTENT_WEEK_SHOPPING
        description = "Adds the meal plan week to the shopping list."

        async def async_speech(
            self, intent_obj: Any, slots: Any, language: str
        ) -> str:
            return await _answer(intent_obj.hass, _QUESTION_SHOPPING, language=language)

    return [TodayIntent(), PlanIntent(), WeekShoppingIntent()]


def _sentence_groups() -> list[dict[str, Any]]:
    """Return the spoken sentences with the question they ask."""
    return [
        {
            "question": _QUESTION_MEAL,
            "commands": [
                "was koche ich heute",
                "was gibt es heute zu essen",
                "was steht heute auf dem plan",
                "was gibt es heute",
                "what am i cooking today",
                "what is for dinner today",
            ],
            "data": {},
        },
        {
            "question": _QUESTION_MEAL,
            "commands": [
                "was steht morgen auf dem plan",
                "was gibt es morgen zu essen",
                "was koche ich morgen",
                "what is planned for tomorrow",
                "what are we eating tomorrow",
            ],
            "data": {"date": "morgen"},
        },
        {
            "question": _QUESTION_PLAN,
            "commands": [
                "setze {recipe} auf den plan",
                "plane {recipe} für {date}",
                "plane {recipe} am {date}",
                "plan {recipe} for {date}",
                "add {recipe} to the meal plan",
            ],
            "data": {
                "recipe": "{{ trigger.slots.recipe | default('') }}",
                "date": "{{ trigger.slots.date | default('') }}",
            },
        },
        {
            "question": _QUESTION_SHOPPING,
            "commands": [
                "woche auf die einkaufsliste",
                "setze die woche auf die einkaufsliste",
                "add the week to the shopping list",
            ],
            "data": {},
        },
    ]


def _sentence_action(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the script action answering a matched sentence."""
    payload: dict[str, Any] = {"question": data.get("question", _QUESTION_MEAL)}
    payload.update(data.get("data") or {})
    return [
        {
            "action": f"{DOMAIN}.{SERVICE_ANSWER}",
            "data": payload,
            "response_variable": "rezeptbox_answer",
        },
        {
            "set_conversation_response": "{{ rezeptbox_answer.speech }}"
        },
    ]


async def _async_register_sentences(hass: HomeAssistant) -> None:
    """Register the spoken sentences as conversation triggers (best effort)."""
    if "conversation" not in hass.config.components:
        return
    try:
        from homeassistant.helpers import trigger as trigger_helper
    except (ImportError, AttributeError):
        _LOGGER.debug("Conversation triggers are not available")
        return
    initialize = getattr(trigger_helper, "async_initialize_triggers", None)
    if initialize is None:
        _LOGGER.debug("async_initialize_triggers is not available")
        return
    validate = getattr(trigger_helper, "async_validate_trigger_config", None)
    if validate is None:
        try:
            from homeassistant.helpers import config_validation as ha_config

            validate = getattr(ha_config, "async_validate_trigger_config", None)
        except ImportError:
            validate = None

    unsubs: list[Any] = []
    keepalive: list[Any] = []
    for group in _sentence_groups():
        configs: list[dict[str, Any]] = [
            {"trigger": "conversation", "command": command}
            for command in group["commands"]
        ]
        try:
            if validate is not None:
                validated: list[dict[str, Any]] = []
                for config in configs:
                    result = await validate(hass, config)
                    validated.extend(result if isinstance(result, list) else [result])
                configs = validated
            action, script = _sentence_runner(hass, group)
            if script is not None:
                keepalive.append(script)
            unsub = await initialize(
                hass,
                configs,
                action,
                DOMAIN,
                "Rezeptbox",
                _log_trigger,
            )
        except Exception as err:  # noqa: BLE001 - old HA versions reject the trigger
            _LOGGER.debug("Conversation sentences are not supported: %s", err)
            continue
        if unsub is not None:
            unsubs.append(unsub)

    if unsubs:
        data = hass.data.setdefault(_DATA_KEY, {})
        data["triggers"] = unsubs
        data["scripts"] = keepalive
        _LOGGER.debug("Registered %s Rezeptbox sentence groups", len(unsubs))


def _sentence_runner(
    hass: HomeAssistant, group: dict[str, Any]
) -> tuple[Any, Any]:
    """Return a callable answering one sentence group, plus its Script.

    Conversation triggers call their action with ``(variables, context)`` and
    read ``conversation_response`` from the returned script result, so the
    speech-producing action has to run as a Home Assistant script. Older
    versions without a usable Script fall back to the plain action list.
    """
    action = _sentence_action(group)
    try:
        from homeassistant.helpers.script import Script

        script = Script(hass, action, "Rezeptbox", DOMAIN)
        return script.async_run, script
    except Exception as err:  # noqa: BLE001 - fall back to the raw action
        _LOGGER.debug("Could not build a sentence script: %s", err)
        return action, None


def _log_trigger(message: str, *args: Any) -> None:
    """Log a trigger problem on debug level only."""
    _LOGGER.debug(message, *args)


async def async_setup_intents(hass: HomeAssistant) -> None:
    """Register the Rezeptbox intents, the answer service and the sentences."""
    data = hass.data.setdefault(_DATA_KEY, {})
    if data.get("registered"):
        return

    try:
        from homeassistant.helpers import intent as ha_intent

        for handler in _build_intent_handlers():
            ha_intent.async_register(hass, handler)
        data["registered"] = True
    except Exception:  # noqa: BLE001 - setup must never fail because of intents
        _LOGGER.warning("Could not register the Rezeptbox intents", exc_info=True)
        return

    try:
        _register_answer_service(hass)
    except Exception:  # noqa: BLE001
        _LOGGER.warning("Could not register recipe_box.answer", exc_info=True)
        return

    try:
        await _async_register_sentences(hass)
    except Exception:  # noqa: BLE001 - sentences are optional
        _LOGGER.debug("Could not register the Rezeptbox sentences", exc_info=True)


async def async_remove_intents(hass: HomeAssistant) -> None:
    """Remove the intents, the service and the sentence triggers again."""
    data = hass.data.pop(_DATA_KEY, None) or {}
    for unsub in data.get("triggers") or []:
        try:
            unsub()
        except Exception:  # noqa: BLE001
            _LOGGER.debug("Could not remove a sentence trigger", exc_info=True)
    try:
        from homeassistant.helpers import intent as ha_intent

        for intent_type in (INTENT_TODAY, INTENT_PLAN, INTENT_WEEK_SHOPPING):
            ha_intent.async_remove(hass, intent_type)
    except Exception:  # noqa: BLE001
        _LOGGER.debug("Could not remove the Rezeptbox intents", exc_info=True)
    if hass.services.has_service(DOMAIN, SERVICE_ANSWER):
        hass.services.async_remove(DOMAIN, SERVICE_ANSWER)
