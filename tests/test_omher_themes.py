"""The terminal themes that come with omher are the ones `themes/make.py` makes (docs/OMHER-BOUNDARY.md, rule 120)."""
from __future__ import annotations

import importlib.util
import json
import unittest
from pathlib import Path

THEMES = Path(__file__).resolve().parents[1] / "apps" / "omher" / "src-tauri" / "themes"


def _maker():
    spec = importlib.util.spec_from_file_location("omher_themes_make", THEMES / "make.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class OmherThemesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.make = _maker()

    def test_every_theme_file_is_what_the_table_says(self) -> None:
        folders = sorted(p.name for p in THEMES.iterdir() if p.is_dir() and p.name != "__pycache__")
        self.assertEqual(folders, sorted(row[0] for row in self.make.THEMES))
        for row in self.make.THEMES:
            folder = THEMES / row[0]
            self.assertEqual((folder / "theme.json").read_text(encoding="utf-8"), self.make.theme_json(row), row[0])
            files = {"theme.json", "scene.jpg", "strip.jpg"} if self.make.drawing(row[4]) else {"theme.json"}
            self.assertEqual({p.name for p in folder.iterdir()}, files, row[0])

    def test_every_picture_was_made_by_make_py_as_it_is_now(self) -> None:
        # not drawn again here: another numpy or JPEG encoder may give other bytes
        made = json.loads((THEMES / "made.json").read_text(encoding="utf-8"))
        pictures = sorted(p for p in THEMES.glob("*/*.jpg"))
        self.assertEqual(sorted(made), sorted(["make.py", *(p.relative_to(THEMES).as_posix() for p in pictures)]))
        for name, digest in made.items():
            self.assertEqual(self.make.sha256(THEMES / name), digest, f"{name}: run themes/make.py")

    def test_the_themes_stay_small(self) -> None:
        # they are part of every download of omher
        self.assertLess(sum(p.stat().st_size for p in THEMES.glob("*/*")), 2 * 1024 * 1024)


if __name__ == "__main__":
    unittest.main()
