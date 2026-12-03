"""The omher desktop app has a documented contribution path and MIT metadata."""
from __future__ import annotations

import json
import re
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COMPONENT_OPTIONS = (
    "OMH plugin / skills",
    "omher desktop app",
    "omher bridge",
    "TUI",
    "site / docs",
    "Not sure",
)


def _component_block(form: Path) -> str:
    # The suite has no YAML dependency, so cut the `id: component` item out of the body by text.
    items = re.split(r"(?m)^  - type: ", form.read_text(encoding="utf-8"))
    blocks = [item for item in items if re.search(r"(?m)^    id: component$", item)]
    return blocks[0] if len(blocks) == 1 else ""


class ContributingOmherTests(unittest.TestCase):
    def test_contributing_has_an_omher_section(self) -> None:
        text = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
        self.assertIn("## Working on the omher desktop app", text)
        self.assertIn("apps/omher", text)
        self.assertIn("pnpm tauri dev", text)
        self.assertIn("apps/omher/README.md#develop", text)

    def test_issue_forms_have_a_required_component_dropdown(self) -> None:
        for name in ("bug_report.yml", "feature_request.yml"):
            with self.subTest(form=name):
                block = _component_block(ROOT / ".github" / "ISSUE_TEMPLATE" / name)
                self.assertTrue(block.startswith("dropdown"), f"{name}: no component dropdown")
                for option in COMPONENT_OPTIONS:
                    self.assertIn(f"\n        - {option}\n", block + "\n")
                self.assertRegex(block, r"(?m)^      required: true$")

    def test_pull_request_template_lists_the_omher_surface(self) -> None:
        text = (ROOT / ".github" / "pull_request_template.md").read_text(encoding="utf-8")
        self.assertIn("- [ ] omher desktop app (apps/omher)", text)

    def test_omher_packages_declare_the_mit_license(self) -> None:
        package = json.loads((ROOT / "apps/omher/package.json").read_text(encoding="utf-8"))
        self.assertEqual(package["license"], "MIT")
        self.assertIs(package["private"], True)
        cargo = tomllib.loads((ROOT / "apps/omher/src-tauri/Cargo.toml").read_text(encoding="utf-8"))
        self.assertEqual(cargo["package"]["license"], "MIT")


if __name__ == "__main__":
    unittest.main()
