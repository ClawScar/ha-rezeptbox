"""Tests for importing recipes from other collections (no Home Assistant)."""

from __future__ import annotations

import asyncio
import base64
import gzip
import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "custom_components" / "recipe_box"))

import importer  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures"


class FakeConfig:
    """Minimal ``hass.config`` with a config directory."""

    def __init__(self, base: Path) -> None:
        self._base = base

    def path(self, *parts: str) -> str:
        return str(self._base.joinpath(*parts)) if parts else str(self._base)


class FakeHass:
    def __init__(self, base: Path) -> None:
        self.config = FakeConfig(base)


class FakeHub:
    """Collects recipes the way the real hub does."""

    def __init__(self) -> None:
        self.recipes: dict[str, object] = {}

    async def async_add_recipe(self, recipe: object) -> bool:
        added = recipe.source_url not in self.recipes  # type: ignore[attr-defined]
        self.recipes[recipe.source_url] = recipe  # type: ignore[attr-defined]
        return added


def paprika_archive(recipes: list[dict]) -> bytes:
    """Build a Paprika archive: a ZIP of gzip compressed JSON files."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for index, recipe in enumerate(recipes):
            name = f"{recipe.get('name', 'rezept')}-{index}.paprika"
            archive.writestr(name, gzip.compress(json.dumps(recipe).encode("utf-8")))
    return buffer.getvalue()


class DetectFormatTest(unittest.TestCase):
    def test_zip_magic_is_paprika(self) -> None:
        archive = paprika_archive([{"name": "X", "ingredients": ["1 Ei"]}])
        self.assertEqual(importer.detect_format("sammlung.zip", archive), "paprika")

    def test_extension_is_paprika(self) -> None:
        self.assertEqual(importer.detect_format("Rezepte.paprikarecipes", b""), "paprika")

    def test_mealie_fixture(self) -> None:
        data = (FIXTURES / "mealie_export.json").read_bytes()
        self.assertEqual(importer.detect_format("mealie.json", data), "mealie")

    def test_nextcloud_fixture(self) -> None:
        data = (FIXTURES / "nextcloud_export.json").read_bytes()
        self.assertEqual(importer.detect_format("cookbook.json", data), "nextcloud")

    def test_recipe_box_export(self) -> None:
        data = json.dumps({"recipes": [{"title": "X"}], "plan": {}}).encode()
        self.assertEqual(importer.detect_format("sicherung.json", data), "recipe_box")

    def test_pdf_by_header_and_extension(self) -> None:
        self.assertEqual(importer.detect_format("", b"%PDF-1.7\n"), "pdf")
        self.assertEqual(importer.detect_format("rezept.pdf", b""), "pdf")

    def test_unknown_binary(self) -> None:
        self.assertEqual(importer.detect_format("bild.jpg", b"\xff\xd8\xff"), "unknown")


class PaprikaImportTest(unittest.TestCase):
    def setUp(self) -> None:
        self.data = paprika_archive(
            [
                {
                    "name": "Apfelkuchen",
                    "ingredients": "4 Äpfel\n200 g Mehl\n2 Eier",
                    "directions": "Äpfel schälen.\nTeig rühren und backen.",
                    "servings": "8 servings",
                    "categories": ["Backen", "Kuchen"],
                    "image": "https://example.org/kuchen.jpg",
                    "source_url": "https://example.org/apfelkuchen",
                    "description": "Omas Rezept",
                }
            ]
        )

    def test_parses_a_paprika_recipe(self) -> None:
        recipes = importer.parse_import(self.data, filename="Rezepte.paprikarecipes")
        self.assertEqual(len(recipes), 1)
        recipe = recipes[0]
        self.assertEqual(recipe["title"], "Apfelkuchen")
        self.assertEqual(recipe["ingredients"], ["4 Äpfel", "200 g Mehl", "2 Eier"])
        self.assertEqual(len(recipe["instructions"]), 2)
        self.assertEqual(recipe["servings"], 8)
        self.assertEqual(recipe["tags"], ["Backen", "Kuchen"])
        self.assertEqual(recipe["image_url"], "https://example.org/kuchen.jpg")
        self.assertEqual(recipe["source_url"], "https://example.org/apfelkuchen")
        self.assertEqual(recipe["site"], "Paprika")
        self.assertEqual(recipe["description"], "Omas Rezept")

    def test_structured_ingredients_are_scalable(self) -> None:
        recipe = importer.parse_import(self.data, fmt="paprika")[0]
        flour = recipe["ingredients_structured"][1]
        self.assertEqual(flour["amount"], 200)
        self.assertEqual(flour["unit"], "g")
        self.assertEqual(flour["name"], "Mehl")
        self.assertEqual(flour["text"], "200 g Mehl")

    def test_broken_file_is_skipped_not_fatal(self) -> None:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("gut.paprika", gzip.compress(json.dumps({
                "name": "Gut",
                "ingredients": ["1 Zwiebel"],
            }).encode()))
            archive.writestr("kaputt.paprika", b"kein json")
        items, errors = importer._parse(buffer.getvalue(), fmt="paprika")
        self.assertEqual([item["title"] for item in items], ["Gut"])
        self.assertEqual(errors[0]["code"], "invalid_file")

    def test_recipe_without_ingredients_is_reported(self) -> None:
        data = paprika_archive([{"name": "Leer", "ingredients": []}])
        items, errors = importer._parse(data, fmt="paprika")
        self.assertEqual(items, [])
        self.assertEqual(errors[0]["code"], "no_recipe")


class JsonImportTest(unittest.TestCase):
    def test_mealie_export(self) -> None:
        recipes = importer.parse_import(
            (FIXTURES / "mealie_export.json").read_bytes(), filename="mealie.json"
        )
        self.assertEqual(len(recipes), 2)
        soup = recipes[0]
        self.assertEqual(soup["title"], "Kürbissuppe")
        self.assertEqual(soup["site"], "Mealie")
        self.assertEqual(soup["servings"], 4)
        self.assertEqual(soup["tags"], ["Herbst", "Suppe"])
        self.assertEqual(soup["source_url"], "https://mealie.example.org/g/home/r/kurbissuppe")
        self.assertEqual(len(soup["instructions"]), 3)

        vegetables = recipes[1]
        self.assertEqual(vegetables["servings"], 2)
        # Both instruction groups are flattened in order.
        self.assertEqual(
            vegetables["instructions"],
            ["Gemüse schneiden.", "25 Minuten bei 200 Grad backen."],
        )
        self.assertEqual(vegetables["source_url"], "")

    def test_nextcloud_export(self) -> None:
        recipes = importer.parse_import(
            (FIXTURES / "nextcloud_export.json").read_bytes(), filename="cookbook.json"
        )
        self.assertEqual(len(recipes), 2)
        pancakes = recipes[0]
        self.assertEqual(pancakes["title"], "Pfannkuchen")
        self.assertEqual(pancakes["site"], "Nextcloud Cookbook")
        self.assertEqual(pancakes["servings"], 8)
        self.assertEqual(pancakes["tags"], ["Frühstück", "süß"])
        self.assertEqual(
            pancakes["source_url"],
            "https://cookbook.example.org/index.php/apps/cookbook/recipe/12",
        )
        self.assertEqual(len(pancakes["instructions"]), 2)

    def test_recipe_box_export_keeps_structured_ingredients(self) -> None:
        structured = [{"amount": 250, "unit": "g", "name": "Mehl", "text": "250 g Mehl"}]
        data = json.dumps(
            {
                "recipes": [
                    {
                        "title": "Kuchen",
                        "source_url": "https://example.org/kuchen",
                        "ingredients": ["250 g Mehl"],
                        "ingredients_structured": structured,
                        "instructions": ["Backen."],
                        "servings": 8,
                        "tags": ["Backen"],
                        "image_url": "https://example.org/k.jpg",
                    }
                ],
                "plan": {},
            }
        ).encode()
        recipes = importer.parse_import(data, filename="sicherung.json")
        self.assertEqual(recipes[0]["ingredients_structured"], structured)
        self.assertEqual(recipes[0]["title"], "Kuchen")

    def test_unknown_format_raises(self) -> None:
        with self.assertRaises(importer.ImportFileError) as context:
            importer.parse_import(b"kein json", filename="notiz.txt")
        self.assertEqual(context.exception.code, "unknown_format")

    def test_empty_recipe_box_export_raises(self) -> None:
        data = json.dumps({"recipes": [], "plan": {}}).encode()
        with self.assertRaises(importer.ImportFileError) as context:
            importer.parse_import(data, filename="sicherung.json")
        self.assertEqual(context.exception.code, "no_recipes")

    def test_pdf_without_text_layer_raises(self) -> None:
        with self.assertRaises(importer.ImportFileError) as context:
            importer.parse_import(b"%PDF-1.4\nkaputt", filename="rezept.pdf")
        self.assertIn(context.exception.code, {"pdf_without_text", "invalid_file"})


def _pdf_with_text(lines: list[str]) -> bytes:
    """Build a minimal one-page PDF with a real text layer."""
    content_lines = ["BT", "/F1 12 Tf", "20 700 Td", "16 TL"]
    for index, line in enumerate(lines):
        safe = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        if index:
            content_lines.append("T*")
        content_lines.append(f"({safe}) Tj")
    content_lines.append("ET")
    content = "\n".join(content_lines).encode("latin-1")

    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length "
        + str(len(content)).encode()
        + b" >>\nstream\n"
        + content
        + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]

    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"

    xref_offset = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref_offset}\n%%EOF\n"
    ).encode()
    return bytes(out)


try:  # pragma: no cover - depends on the test environment
    import pypdf  # noqa: F401

    HAS_PYPDF = True
except ImportError:  # pragma: no cover
    HAS_PYPDF = False


class PdfImportTest(unittest.TestCase):
    @unittest.skipUnless(HAS_PYPDF, "pypdf fehlt (steht in manifest.json)")
    def test_pdf_with_text_layer_is_read(self) -> None:
        data = _pdf_with_text(
            [
                "Omas Apfelkuchen",
                "Zutaten",
                "4 Aepfel",
                "200 g Mehl",
                "Zubereitung",
                "Teig ruehren und backen.",
            ]
        )
        recipes = importer.parse_import(data, filename="rezept.pdf")
        self.assertEqual(len(recipes), 1)
        self.assertEqual(recipes[0]["title"], "Omas Apfelkuchen")
        self.assertEqual(recipes[0]["ingredients"], ["4 Aepfel", "200 g Mehl"])
        self.assertEqual(recipes[0]["instructions"], ["Teig ruehren und backen."])


class AsyncImportTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.hass = FakeHass(self.base)
        self.hub = FakeHub()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_import(self, **kwargs) -> dict:
        return asyncio.run(importer.async_import_recipes(self.hass, self.hub, **kwargs))

    def test_import_from_uploaded_content(self) -> None:
        content = (FIXTURES / "nextcloud_export.json").read_text(encoding="utf-8")
        result = self.run_import(content=content, filename="cookbook.json")
        self.assertEqual(result["imported"], 2)
        self.assertEqual(result["failed"], 0)
        self.assertEqual(result["format"], "nextcloud")
        self.assertEqual(len(self.hub.recipes), 2)
        # A recipe without a source page gets a manual key.
        manual = [url for url in self.hub.recipes if url.startswith("manual://")]
        self.assertEqual(len(manual), 1)
        self.assertTrue(manual[0].startswith("manual://linseneintopf-"))

    def test_groups_are_applied(self) -> None:
        content = (FIXTURES / "mealie_export.json").read_text(encoding="utf-8")
        self.run_import(content=content, filename="mealie.json", groups=["Familie"])
        self.assertTrue(
            all(recipe.groups == ["Familie"] for recipe in self.hub.recipes.values())
        )

    def test_duplicates_are_reported_not_raised(self) -> None:
        content = (FIXTURES / "nextcloud_export.json").read_text(encoding="utf-8")
        self.run_import(content=content, filename="cookbook.json")
        second = self.run_import(content=content, filename="cookbook.json")
        self.assertEqual(second["imported"], 0)
        self.assertEqual(second["failed"], 2)
        self.assertEqual({error["code"] for error in second["errors"]}, {"duplicate"})
        self.assertEqual(len(self.hub.recipes), 2)

    def test_base64_content(self) -> None:
        raw = (FIXTURES / "mealie_export.json").read_bytes()
        content = base64.b64encode(raw).decode("ascii")
        result = self.run_import(
            content=content, encoding="base64", filename="mealie.json"
        )
        self.assertEqual(result["imported"], 2)

    def test_file_inside_config_directory(self) -> None:
        target = self.base / "mealie.json"
        target.write_bytes((FIXTURES / "mealie_export.json").read_bytes())
        result = self.run_import(path="mealie.json")
        self.assertEqual(result["imported"], 2)
        self.assertEqual(result["format"], "mealie")

    def test_path_outside_config_is_rejected(self) -> None:
        outside = self.base.parent / "aussen.json"
        outside.write_text("{}", encoding="utf-8")
        try:
            with self.assertRaises(importer.ImportFileError) as context:
                self.run_import(path="../aussen.json")
            self.assertEqual(context.exception.code, "path_outside_config")
        finally:
            outside.unlink(missing_ok=True)

    def test_missing_input_is_rejected(self) -> None:
        with self.assertRaises(importer.ImportFileError) as context:
            self.run_import()
        self.assertEqual(context.exception.code, "invalid_file")

    def test_missing_path_is_rejected(self) -> None:
        with self.assertRaises(importer.ImportFileError) as context:
            self.run_import(path="gibtsnicht.json")
        self.assertEqual(context.exception.code, "invalid_file")

    def test_size_limit(self) -> None:
        original = importer.MAX_FILE_BYTES
        importer.MAX_FILE_BYTES = 10
        try:
            with self.assertRaises(importer.ImportFileError) as context:
                self.run_import(content="x" * 50, filename="gross.json")
            self.assertEqual(context.exception.code, "file_too_large")
        finally:
            importer.MAX_FILE_BYTES = original


if __name__ == "__main__":
    unittest.main()
