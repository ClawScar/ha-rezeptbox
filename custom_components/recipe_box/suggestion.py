"""Suggest a week of meals from the recipes in the box.

The module is deliberately free of Home Assistant imports: it works on the
plain dataclasses of :mod:`parser` so it can be unit tested with stock Python.
"""

from __future__ import annotations

import random
from datetime import date, timedelta
from typing import Any, Iterable


def day_range(start: date, days: int) -> list[date]:
    """Return ``days`` consecutive days beginning at ``start``."""
    return [start + timedelta(days=offset) for offset in range(max(0, days))]


def planned_urls(
    plan: dict[str, Any], start: date, days: int, look_back: int = 14
) -> set[str]:
    """Return the recipes planned shortly before and during the window.

    A recipe cooked in the last two weeks should not come up again right away,
    and a suggestion must not repeat something that is already in the window.
    """
    first = start - timedelta(days=max(0, look_back))
    last = start + timedelta(days=max(0, days) - 1)
    seen: set[str] = set()
    for raw_date, entry in plan.items():
        try:
            current = date.fromisoformat(str(raw_date))
        except ValueError:
            continue
        if first <= current <= last:
            url = str((entry or {}).get("url") or "")
            if url:
                seen.add(url)
    return seen


def _url(recipe: Any) -> str:
    """Return the source URL used to identify a recipe."""
    return str(getattr(recipe, "source_url", "") or "")


def _minutes(recipe: Any) -> int | None:
    """Return the total time of a recipe in minutes, if it has one."""
    value = getattr(recipe, "total_minutes", None)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value) if value > 0 else None


def _matches_groups(recipe: Any, groups: list[str] | None) -> bool:
    """Return True when the recipe belongs to one of the wanted groups."""
    if not groups:
        return True
    wanted = {str(name).casefold() for name in groups}
    return any(str(name).casefold() in wanted for name in getattr(recipe, "groups", []) or [])


def candidates(
    recipes: Iterable[Any],
    plan: dict[str, Any],
    *,
    start: date,
    days: int = 7,
    max_minutes: int | None = None,
    groups: list[str] | None = None,
) -> list[Any]:
    """Return the recipes that may be suggested for the window."""
    skip = planned_urls(plan, start, days)
    result: list[Any] = []
    for recipe in recipes:
        url = str(getattr(recipe, "source_url", "") or "")
        if not url or url in skip:
            continue
        if not str(getattr(recipe, "title", "") or "").strip():
            continue
        if not _matches_groups(recipe, groups):
            continue
        if max_minutes:
            minutes = _minutes(recipe)
            if minutes is None or minutes > int(max_minutes):
                continue
        result.append(recipe)
    return result


def suggest_week(
    recipes: Iterable[Any],
    plan: dict[str, Any],
    favorites: Iterable[str] | None = None,
    *,
    start: date,
    days: int = 7,
    max_minutes: int | None = None,
    groups: list[str] | None = None,
    overwrite: bool = False,
    rng: random.Random | None = None,
) -> list[dict[str, Any]]:
    """Suggest one recipe per open day of the window.

    Favourites are three times as likely, no recipe is repeated inside the
    window, and days that already hold a recipe (or a label such as
    ``Reste``) are left alone unless ``overwrite`` is set.
    """
    picker = rng or random.Random()
    pool = candidates(
        recipes,
        plan,
        start=start,
        days=days,
        max_minutes=max_minutes,
        groups=groups,
    )
    favourite_urls = {str(url) for url in (favorites or [])}
    every_recipe = list(pool)

    def weights_for(items: list[Any]) -> list[int]:
        return [3 if _url(item) in favourite_urls else 1 for item in items]

    weights = weights_for(pool)

    suggestions: list[dict[str, Any]] = []
    last_url = ""
    for day in day_range(start, days):
        iso = day.isoformat()
        if not overwrite and plan.get(iso):
            continue
        if not pool:
            # A small collection still gets a full week: start over, but never
            # with the meal of the day before.
            pool = [item for item in every_recipe if _url(item) != last_url]
            weights = weights_for(pool)
        if not pool:
            break
        chosen = picker.choices(pool, weights=weights, k=1)[0]
        index = pool.index(chosen)
        pool.pop(index)
        weights.pop(index)
        last_url = _url(chosen)
        servings = getattr(chosen, "servings", None)
        suggestions.append(
            {
                "date": iso,
                "title": str(getattr(chosen, "title", "")),
                "source_url": str(getattr(chosen, "source_url", "")),
                "servings": servings,
            }
        )
    return suggestions
