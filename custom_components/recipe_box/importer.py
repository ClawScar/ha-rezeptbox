"""Import recipes from other recipe collections.

Supported formats: Paprika (``.paprikarecipes``), Mealie JSON exports,
Nextcloud Cookbook JSON, the export of this integration and, when ``pypdf`` is
available, PDF files with a text layer.

The module deliberately has no Home Assistant imports at module level so the
parsers can be unit-tested with plain Python (see ``tests/test_importer.py``);
only :func:`async_import_recipes` touches ``hass`` and the hub.
"""

from __future__ import annotations

import base64
import binascii
import gzip
import io
import json
import re
import zipfile
from pathlib import Path
from typing import Any
from uuid import uuid4

try:  # Imported as a package by the integration.
    from .parser import Recipe, clean_text, parse_ingredient_text
except ImportError:  # Imported as a plain module by the unit tests.
    from parser import Recipe, clean_text, parse_ingredient_text  # type: ignore[no-redef]

MAX_FILE_BYTES = 25 * 1024 * 1024
MANUAL_URL_PREFIX = "manual://"
FORMATS = ("paprika", "mealie", "nextcloud", "recipe_box", "pdf")

_SERVINGS_RE = re.compile(r"\d+")
_TAG_RE = re.compile(r"#([^\s#]+)")
_SECTION_RE = re.compile(
    r"^(zutaten|ingredients|zubereitung|anleitung|instructions|directions|steps)\b",
    re.IGNORECASE,
)
_INGREDIENT_SECTIONS = {"zutaten", "ingredients"}
_STEP_SECTIONS = {"zubereitung", "anleitung", "instructions", "directions", "steps"}


class ImportFileError(Exception):
    """Raised when a file cannot be imported.

    ``code`` is a short, translation friendly identifier for the caller.
    """

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------


def detect_format(filename: str, data: bytes) -> str:
    """Return the format of an uploaded file, ``unknown`` when not supported."""
    name = (filename or "").strip().lower()
    if name.endswith(".paprikarecipes") or _is_zip(data):
        return "paprika"
    if name.endswith(".pdf") or data[:5] == b"%PDF-":
        return "pdf"

    payload = _load_json(data)
    if payload is None:
        return "unknown"
    if isinstance(payload, dict):
        if isinstance(payload.get("recipes"), (list, dict)):
            return "recipe_box"
        if isinstance(payload.get("items"), list):
            payload = payload["items"]
        else:
            return "unknown"
    if not isinstance(payload, list):
        return "unknown"

    first = next((item for item in payload if isinstance(item, dict)), None)
    if first is None:
        return "unknown"
    # Nextcloud exports carry ``keywords``; Mealie uses ``tags`` plus orgURL.
    if "keywords" in first or ("url" in first and "id" in first):
        return "nextcloud"
    if "orgURL" in first or "dateAdded" in first:
        return "mealie"
    if "recipeIngredient" in first:
        return "mealie"
    return "unknown"


def _is_zip(data: bytes) -> bool:
    """Return True for a ZIP archive, including an empty one."""
    return data[:2] == b"PK" and data[2:4] in (b"\x03\x04", b"\x05\x06")


def _load_json(data: bytes) -> Any:
    """Decode JSON, returning ``None`` for anything that is not valid JSON."""
    for encoding in ("utf-8-sig", "utf-16"):
        try:
            text = data.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
        try:
            return json.loads(text)
        except (json.JSONDecodeError, ValueError):
            continue
    return None


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


def parse_import(
    data: bytes, *, filename: str = "", fmt: str = "auto"
) -> list[dict[str, Any]]:
    """Return normalized recipe dicts from ``data``."""
    items, _errors = _parse(data, filename=filename, fmt=fmt)
    return items


def _parse(
    data: bytes, *, filename: str = "", fmt: str = "auto"
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    resolved = (fmt or "auto").strip().lower()
    if resolved in ("", "auto"):
        resolved = detect_format(filename, data)
    if resolved not in FORMATS:
        raise ImportFileError(
            "unknown_format",
            "Das Dateiformat wurde nicht erkannt. Unterstuetzt werden "
            "Paprika, Mealie, Nextcloud Cookbook, der eigene Export und PDF.",
        )

    if resolved == "paprika":
        return _parse_paprika(data)
    if resolved == "pdf":
        return _parse_pdf(data), []

    payload = _load_json(data)
    if payload is None:
        raise ImportFileError("invalid_file", "Die Datei enthaelt kein gueltiges JSON.")
    if resolved == "mealie":
        return _parse_mealie(payload), []
    if resolved == "nextcloud":
        return _parse_nextcloud(payload), []
    return _parse_recipe_box(payload), []


def _parse_paprika(data: bytes) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Read a Paprika archive: a ZIP of gzip compressed ``.paprika`` files."""
    items: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as err:
        raise ImportFileError(
            "invalid_file", "Die Paprika-Datei ist kein gueltiges ZIP-Archiv."
        ) from err

    with archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            if not info.filename.lower().endswith((".paprika", ".paprikarecipe", ".json")):
                continue
            try:
                raw = archive.read(info)
            except (OSError, RuntimeError, zipfile.BadZipFile):
                errors.append({"title": info.filename, "code": "invalid_file"})
                continue
            try:
                raw = gzip.decompress(raw)
            except OSError:
                pass  # Some exports store plain JSON inside the ZIP.
            try:
                payload = json.loads(raw.decode("utf-8-sig"))
            except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
                errors.append({"title": info.filename, "code": "invalid_file"})
                continue
            if isinstance(payload, dict) and isinstance(payload.get("recipe"), dict):
                payload = payload["recipe"]
            if not isinstance(payload, dict):
                errors.append({"title": info.filename, "code": "invalid_file"})
                continue
            recipe = _normalize_paprika(payload)
            if recipe is None:
                errors.append(
                    {"title": str(payload.get("name") or info.filename), "code": "no_recipe"}
                )
            else:
                items.append(recipe)

    if not items and not errors:
        raise ImportFileError("no_recipes", "Das Archiv enthaelt keine Rezepte.")
    return items, errors


def _normalize_paprika(payload: dict[str, Any]) -> dict[str, Any] | None:
    return _normalize(
        title=payload.get("name") or payload.get("title"),
        ingredients=payload.get("ingredients"),
        instructions=payload.get("directions") or payload.get("instructions"),
        servings=payload.get("servings"),
        tags=payload.get("categories") or payload.get("tags"),
        image_url=_absolute_image(payload.get("image")),
        site="Paprika",
        description=payload.get("description"),
        source_url=_absolute_image(payload.get("source_url")),
    )


def _parse_mealie(payload: Any) -> list[dict[str, Any]]:
    """Read a Mealie export (list of recipes or ``{"items": [...]}``)."""
    entries = _as_list(payload)
    if not entries:
        raise ImportFileError("no_recipes", "Der Mealie-Export enthaelt keine Rezepte.")
    items: list[dict[str, Any]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        recipe = _normalize(
            title=entry.get("name") or entry.get("title"),
            ingredients=entry.get("recipeIngredient") or entry.get("ingredients"),
            instructions=_mealie_instructions(entry.get("recipeInstructions")),
            servings=entry.get("recipeYield") or entry.get("servings"),
            tags=_merge_tags(entry.get("tags"), entry.get("recipeCategory")),
            image_url=_absolute_image(entry.get("image") or entry.get("imageUrl")),
            site="Mealie",
            description=entry.get("description"),
            source_url=_absolute_image(entry.get("orgURL") or entry.get("orgUrl")),
        )
        if recipe is not None:
            items.append(recipe)
    if not items:
        raise ImportFileError("no_recipes", "Der Mealie-Export enthaelt keine Rezepte.")
    return items


def _mealie_instructions(value: Any) -> list[str]:
    """Flatten Mealie instruction lists, including instruction groups."""
    if isinstance(value, dict):
        for key in ("instructionGroups", "steps"):
            if key in value:
                return _mealie_instructions(value[key])
        return _lines(value.get("text")) if value.get("text") else []
    if isinstance(value, list):
        lines: list[str] = []
        for item in value:
            if isinstance(item, dict):
                if "instructionGroups" in item or "steps" in item:
                    lines.extend(_mealie_instructions(item))
                elif item.get("text"):
                    lines.extend(_lines(item.get("text")))
            else:
                lines.extend(_lines(item))
        return lines
    return _lines(value)


def _parse_nextcloud(payload: Any) -> list[dict[str, Any]]:
    """Read a Nextcloud Cookbook export."""
    entries = _as_list(payload)
    if not entries:
        raise ImportFileError(
            "no_recipes", "Der Nextcloud-Cookbook-Export enthaelt keine Rezepte."
        )
    items: list[dict[str, Any]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        recipe = _normalize(
            title=entry.get("name") or entry.get("title"),
            ingredients=entry.get("recipeIngredient") or entry.get("ingredients"),
            instructions=_mealie_instructions(entry.get("recipeInstructions")),
            servings=entry.get("recipeYield") or entry.get("servings"),
            tags=_merge_tags(entry.get("keywords"), entry.get("recipeCategory")),
            image_url=_absolute_image(entry.get("image")),
            site="Nextcloud Cookbook",
            description=entry.get("description"),
            source_url=_absolute_image(entry.get("url")),
        )
        if recipe is not None:
            items.append(recipe)
    if not items:
        raise ImportFileError(
            "no_recipes", "Der Nextcloud-Cookbook-Export enthaelt keine Rezepte."
        )
    return items


def _parse_recipe_box(payload: Any) -> list[dict[str, Any]]:
    """Read the integration's own export."""
    if not isinstance(payload, dict):
        raise ImportFileError("invalid_file", "Der Export ist kein Rezeptbox-Export.")
    recipes = payload.get("recipes")
    if isinstance(recipes, dict):
        recipes = list(recipes.values())
    if not isinstance(recipes, list) or not recipes:
        raise ImportFileError("no_recipes", "Der Export enthaelt keine Rezepte.")

    items: list[dict[str, Any]] = []
    for entry in recipes:
        if not isinstance(entry, dict):
            continue
        structured = entry.get("ingredients_structured")
        recipe = _normalize(
            title=entry.get("title"),
            ingredients=entry.get("ingredients"),
            instructions=entry.get("instructions"),
            servings=entry.get("servings"),
            tags=entry.get("tags"),
            image_url=_absolute_image(entry.get("image_url")),
            site=clean_text(entry.get("site")),
            description=entry.get("description"),
            source_url=clean_text(entry.get("source_url")),
            structured=structured if isinstance(structured, list) else None,
        )
        if recipe is not None:
            items.append(recipe)
    if not items:
        raise ImportFileError("no_recipes", "Der Export enthaelt keine Rezepte.")
    return items


def _parse_pdf(data: bytes) -> list[dict[str, Any]]:
    """Read a PDF with a text layer; scanned PDFs need the photo scanner."""
    try:
        from pypdf import PdfReader
    except ImportError as err:  # pragma: no cover - depends on the installation
        raise ImportFileError(
            "pdf_without_text",
            "PDF-Import braucht pypdf. Ohne pypdf hilft der Foto-Scanner der Karte.",
        ) from err

    try:
        reader = PdfReader(io.BytesIO(data))
        text = "\n".join((page.extract_text() or "") for page in reader.pages)
    except Exception as err:  # noqa: BLE001 - pypdf raises many types
        raise ImportFileError("invalid_file", "Das PDF konnte nicht gelesen werden.") from err

    lines = [clean_text(line) for line in text.splitlines()]
    lines = [line for line in lines if line]
    if not lines:
        raise ImportFileError(
            "pdf_without_text",
            "Das PDF enthaelt keinen Text. Fotografiere die Seiten stattdessen "
            "mit dem Foto-Scanner.",
        )

    title = lines[0]
    section: str | None = None
    ingredients: list[str] = []
    instructions: list[str] = []
    for line in lines[1:]:
        match = _SECTION_RE.match(line)
        if match and len(line) <= 40:
            section = match.group(1).lower()
            continue
        if section in _INGREDIENT_SECTIONS:
            ingredients.append(line)
        elif section in _STEP_SECTIONS:
            instructions.append(line)

    if not ingredients:
        raise ImportFileError(
            "pdf_without_text",
            "Im PDF wurden keine Zutaten erkannt. Nutze bitte den Foto-Scanner.",
        )
    return [
        _normalize(
            title=title,
            ingredients=ingredients,
            instructions=instructions,
            servings=None,
            tags=None,
            image_url="",
            site="PDF",
            description="",
            source_url="",
        )
    ]


# ---------------------------------------------------------------------------
# Normalization helpers
# ---------------------------------------------------------------------------


def _normalize(
    *,
    title: Any,
    ingredients: Any,
    instructions: Any,
    servings: Any,
    tags: Any,
    image_url: Any,
    site: Any,
    description: Any,
    source_url: Any,
    structured: list[Any] | None = None,
) -> dict[str, Any] | None:
    """Return one recipe dict with the fields the integration expects."""
    clean_title = clean_text(title)
    lines = _lines(ingredients)
    if not clean_title or not lines:
        return None
    return {
        "title": clean_title,
        "ingredients": lines,
        "ingredients_structured": _structure(structured, lines),
        "instructions": _lines(instructions),
        "servings": _servings(servings),
        "tags": _merge_tags(tags),
        "image_url": clean_text(image_url),
        "site": clean_text(site),
        "description": clean_text(description),
        "source_url": clean_text(source_url),
    }


def _structure(
    provided: list[Any] | None, lines: list[str]
) -> list[dict[str, Any]]:
    if provided:
        structured = [dict(item) for item in provided if isinstance(item, dict)]
        if structured:
            return structured
    return [parse_ingredient_text(line) for line in lines]


def _lines(value: Any) -> list[str]:
    """Return cleaned, non-empty lines from text, lists or dict entries."""
    if value is None:
        return []
    if isinstance(value, str):
        parts: list[Any] = re.split(r"\r?\n", value)
    elif isinstance(value, (list, tuple, set)):
        parts = []
        for item in value:
            if isinstance(item, str):
                parts.extend(re.split(r"\r?\n", item))
            elif isinstance(item, dict):
                text = item.get("text") or item.get("name") or item.get("step") or ""
                parts.extend(re.split(r"\r?\n", str(text)))
    else:
        return []

    lines: list[str] = []
    for part in parts:
        cleaned = clean_text(part)
        if cleaned:
            lines.append(cleaned)
    return lines


def _servings(value: Any) -> int | None:
    """Return a positive serving count from ``4``, ``"4 servings"`` or a dict."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return int(value) if value > 0 else None
    if isinstance(value, dict):
        for key in ("servings", "quantity", "value", "yield"):
            if key in value:
                return _servings(value[key])
        return None
    match = _SERVINGS_RE.search(clean_text(value))
    if match:
        count = int(match.group())
        return count if count > 0 else None
    return None


def _merge_tags(*values: Any) -> list[str]:
    """Collect tags from lists, dicts, ``#hashtags`` and comma separated text."""
    tags: list[str] = []

    def add(text: str) -> None:
        cleaned = clean_text(text).strip("# ")
        if cleaned and cleaned.casefold() not in {tag.casefold() for tag in tags}:
            tags.append(cleaned)

    for value in values:
        if not value:
            continue
        if isinstance(value, str):
            if "#" in value:
                for match in _TAG_RE.findall(value):
                    add(match)
            else:
                for part in re.split(r"[,;]", value):
                    add(part)
        elif isinstance(value, (list, tuple, set)):
            for item in value:
                if isinstance(item, str):
                    add(item)
                elif isinstance(item, dict):
                    for key in ("name", "title", "label"):
                        if item.get(key):
                            add(str(item[key]))
                            break
    return tags


def _absolute_image(value: Any) -> str:
    """Return an http(s) image URL, ignoring dicts, ``None`` and local paths."""
    if isinstance(value, dict):
        value = value.get("url") or value.get("path") or ""
    text = clean_text(value)
    if text.lower() in {"", "none", "null"}:
        return ""
    if text.startswith(("http://", "https://")):
        return text
    return ""


def _as_list(payload: Any) -> list[Any]:
    if isinstance(payload, dict):
        for key in ("items", "recipes", "results"):
            if isinstance(payload.get(key), list):
                return payload[key]
        return []
    return payload if isinstance(payload, list) else []


def _manual_source_url(title: str) -> str:
    """Return a stable-looking key for a recipe without a source page."""
    slug = re.sub(r"[^a-z0-9]+", "-", title.casefold()).strip("-")[:40]
    return f"{MANUAL_URL_PREFIX}{slug or 'rezept'}-{uuid4().hex[:8]}"


# ---------------------------------------------------------------------------
# Import into the hub
# ---------------------------------------------------------------------------


async def async_import_recipes(
    hass: Any,
    hub: Any,
    *,
    path: str = "",
    content: str = "",
    encoding: str = "text",
    filename: str = "",
    fmt: str = "auto",
    groups: list[str] | None = None,
) -> dict[str, Any]:
    """Import recipes from a server side path or uploaded content."""
    data, resolved_name = _load_payload(
        hass, path=path, content=content, encoding=encoding, filename=filename
    )

    resolved = (fmt or "auto").strip().lower()
    if resolved in ("", "auto"):
        resolved = detect_format(resolved_name, data)
    if resolved not in FORMATS:
        raise ImportFileError(
            "unknown_format",
            "Das Dateiformat wurde nicht erkannt.",
        )

    items, errors = _parse(data, filename=resolved_name, fmt=resolved)

    imported = 0
    known_urls = set(hub.recipes)
    known_titles = {str(recipe.title).casefold() for recipe in hub.recipes.values()}
    for item in items:
        title = item["title"]
        source_url = str(item.get("source_url") or "").strip()
        if source_url and source_url in known_urls:
            errors.append({"title": title, "code": "duplicate"})
            continue
        if not source_url:
            if title.casefold() in known_titles:
                errors.append({"title": title, "code": "duplicate"})
                continue
            source_url = _manual_source_url(title)

        recipe = Recipe(
            title=title,
            source_url=source_url,
            site=str(item.get("site") or ""),
            description=str(item.get("description") or ""),
            image_url=str(item.get("image_url") or ""),
            servings=item.get("servings"),
            ingredients=list(item.get("ingredients") or []),
            ingredients_structured=list(item.get("ingredients_structured") or []),
            instructions=list(item.get("instructions") or []),
            tags=list(item.get("tags") or []),
            groups=list(groups or []),
        )
        try:
            await hub.async_add_recipe(recipe)
        except Exception:  # noqa: BLE001 - one broken recipe must not stop the import
            errors.append({"title": title, "code": "import_failed"})
            continue
        imported += 1
        known_urls.add(source_url)
        known_titles.add(title.casefold())

    return {
        "imported": imported,
        "failed": len(errors),
        "total": len(items) + len([e for e in errors if e["code"] != "duplicate"]),
        "format": resolved,
        "errors": errors,
    }


def _load_payload(
    hass: Any, *, path: str, content: str, encoding: str, filename: str
) -> tuple[bytes, str]:
    """Return the file bytes and a name, from a path or from uploaded content."""
    if path:
        base = Path(hass.config.path()).resolve()
        candidate = Path(path)
        target = (candidate if candidate.is_absolute() else base / candidate).resolve()
        if target != base and base not in target.parents:
            raise ImportFileError(
                "path_outside_config",
                "Die Datei muss im Home-Assistant-Konfigurationsordner liegen.",
            )
        if not target.is_file():
            raise ImportFileError("invalid_file", "Die angegebene Datei existiert nicht.")
        if target.stat().st_size > MAX_FILE_BYTES:
            raise ImportFileError("file_too_large", "Die Datei ist groesser als 25 MB.")
        return target.read_bytes(), filename or target.name

    if not content:
        raise ImportFileError("invalid_file", "Es wurde keine Datei angegeben.")

    if (encoding or "text").lower() == "base64":
        try:
            data = base64.b64decode(content, validate=False)
        except (binascii.Error, ValueError) as err:
            raise ImportFileError(
                "invalid_file", "Der base64-Inhalt konnte nicht gelesen werden."
            ) from err
    else:
        data = content.encode("utf-8")

    if len(data) > MAX_FILE_BYTES:
        raise ImportFileError("file_too_large", "Die Datei ist groesser als 25 MB.")
    return data, filename
