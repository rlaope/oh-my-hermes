"""Model-routing table invariants, without a committed-HTML byte gate.

Pages regenerates the table on catalog changes. Compare the renderer output
with the current catalog, and exercise --check only on isolated fixtures so
model onboarding never requires a generated site update in the same PR.
"""
from __future__ import annotations

from contextlib import redirect_stdout
from copy import deepcopy
import html
import importlib.util
import io
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

from omh.catalogs.model_chain_table import (
    CHAIN_SURFACE_PURPOSES,
    MODEL_DISPLAY_LABELS,
    chain_table_rows,
)
from omh.coding.model_recommendations import SHIPPED_MODEL_RECOMMENDATIONS

ROOT = Path(__file__).resolve().parents[1]


def _renderer():
    spec = importlib.util.spec_from_file_location(
        "render_site_model_chains_under_test", ROOT / "tools" / "render_site_model_chains.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _rows(text: str) -> list[tuple[str, str]]:
    return [
        (html.unescape(row_id), body)
        for row_id, body in re.findall(r'<tr data-chain-surface="([^"]+)">(.*?)</tr>', text, re.S)
    ]


def _entries(body: str) -> list[tuple[str, str, str, str]]:
    return [
        tuple(html.unescape(value) for value in entry)
        for entry in re.findall(
            r'<li data-model-alias="([^"]*)" data-reasoning-effort="([^"]*)">'
            r'<span class="model-chain-label">([^<]*)</span>(.*?)</li>', body, re.S
        )
    ]


class SiteModelChainTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.renderer = _renderer()

    def test_every_catalog_surface_is_rendered_in_projection_order(self) -> None:
        rows = _rows(self.renderer.render_region())
        catalog_ids = []
        for section, prefix in (
            ("role_suggestions", "role."),
            ("categories", ""),
            ("domain_affinities", "domain."),
            ("last_resort", "last_resort."),
        ):
            catalog_ids.extend(prefix + key for key in SHIPPED_MODEL_RECOMMENDATIONS[section])
        self.assertEqual([row_id for row_id, _ in rows], catalog_ids)
        self.assertEqual(len(rows), len(chain_table_rows()))
        self.assertEqual(len(rows), len({row_id for row_id, _ in rows}))
        surfaces = {row.row_id: row.surface.replace("`", "") for row in chain_table_rows()}
        for row_id, body in rows:
            shown = re.search(r'<th scope="row">(.*?)</th>', body, re.S).group(1)
            self.assertEqual(html.unescape(re.sub(r"</?code>", "", shown)), surfaces[row_id])

    def test_categories_models_labels_efforts_and_purposes_match_the_catalog(self) -> None:
        rows = dict(_rows(self.renderer.render_region()))
        for section, prefix in (
            ("role_suggestions", "role."),
            ("categories", ""),
            ("domain_affinities", "domain."),
            ("last_resort", "last_resort."),
        ):
            for key, chain in SHIPPED_MODEL_RECOMMENDATIONS[section].items():
                row_id = prefix + key
                with self.subTest(surface=row_id):
                    body = rows[row_id]
                    purpose = re.search(r"<td>(.*?)</td>", body, re.S).group(1)
                    self.assertEqual(html.unescape(purpose), CHAIN_SURFACE_PURPOSES[row_id])
                    shown = _entries(body)
                    self.assertEqual(
                        [(alias, effort, label) for alias, effort, label, _ in shown],
                        [(e["model_alias"], e["reasoning_effort"], MODEL_DISPLAY_LABELS[e["model_alias"]]) for e in chain],
                    )
                    self.assertIn('<ol class="model-chain-order">', body)
                    for _, effort, _, visible_effort in shown:
                        expected = f' <code class="model-chain-effort">{effort}</code>' if effort else ""
                        self.assertEqual(visible_effort, expected)

    def test_home_cards_preview_first_three_shipped_models_with_matching_logos(self) -> None:
        logos = {
            "claude": "claude-color.svg", "gpt": "openai.svg", "gemini": "gemini-color.svg",
            "kimi": "moonshot.svg", "deepseek": "deepseek-color.svg",
        }
        for locale in ("", "ja", "ko", "zh"):
            page = (ROOT / "site" / locale / "index.html").read_text(encoding="utf-8")
            for category in ("ultrabrain", "visual-engineering", "writing", "quick"):
                with self.subTest(locale=locale or "en", category=category):
                    card = page.split(f'<p data-i18n="chain.{category}">', 1)[1].split("</ol>", 1)[0]
                    shown = re.findall(r'<img src="/?assets/models/([^"]+)"[^>]*>([^<]+)</li>', card)
                    chain = SHIPPED_MODEL_RECOMMENDATIONS["categories"][category]
                    expected = [
                        (logos[entry["model_family"]], MODEL_DISPLAY_LABELS[entry["model_alias"]])
                        for entry in chain[:3]
                    ]
                    self.assertEqual(shown, expected)

    def test_changed_catalog_is_reflected_without_updating_the_committed_page(self) -> None:
        catalog = deepcopy(SHIPPED_MODEL_RECOMMENDATIONS)
        catalog["categories"]["quick"] = list(reversed(catalog["categories"]["quick"]))
        catalog["categories"]["quick"][0]["reasoning_effort"] = "high"
        shown = _entries(dict(_rows(self.renderer.render_region(catalog)))["quick"])
        self.assertEqual(
            [(alias, effort) for alias, effort, _, _ in shown],
            [(entry["model_alias"], entry["reasoning_effort"]) for entry in catalog["categories"]["quick"]],
        )

    def test_empty_chain_and_inherited_effort_do_not_invent_values(self) -> None:
        catalog = deepcopy(SHIPPED_MODEL_RECOMMENDATIONS)
        catalog["categories"]["quick"] = []
        catalog["categories"]["deep"][0]["reasoning_effort"] = ""
        rows = dict(_rows(self.renderer.render_region(catalog)))
        self.assertIn("<td>(none shipped)</td>", rows["quick"])
        self.assertEqual(_entries(rows["quick"]), [])
        self.assertEqual(_entries(rows["deep"])[0][1::2], ("", ""))

    def test_source_values_are_html_escaped_in_text_and_attributes(self) -> None:
        catalog = deepcopy(SHIPPED_MODEL_RECOMMENDATIONS)
        alias = 'test<&"alias'
        effort = 'high<&"effort'
        label = 'Model <unsafe> & "label"'
        purpose = 'Purpose <unsafe> & "text"'
        catalog["categories"]["quick"] = [{"model_alias": alias, "reasoning_effort": effort}]
        with patch.dict(MODEL_DISPLAY_LABELS, {alias: label}), patch.dict(CHAIN_SURFACE_PURPOSES, {"quick": purpose}):
            output = self.renderer.render_region(catalog)
        body = dict(_rows(output))["quick"]
        for value in (alias, effort, label, purpose):
            self.assertIn(html.escape(value), body)
            self.assertNotIn(value, body)
        self.assertEqual(_entries(body)[0][:3], (alias, effort, label))
        self.assertEqual(self.renderer._inline_code('`<surface>` & "text"'), '<code>&lt;surface&gt;</code> &amp; &quot;text&quot;')

    def test_apply_preserves_everything_outside_the_marked_region(self) -> None:
        renderer = self.renderer
        before, after = '<h2 id="existing">Existing heading</h2>\n', '\n<p>Existing copy.</p>'
        current = before + renderer.BEGIN + "\nold\n" + renderer.END + after
        output = renderer.apply(current)
        self.assertEqual(output, before + renderer.render_region() + after)
        self.assertEqual(renderer.apply(output), output)
        page = renderer.PAGE.read_text(encoding="utf-8")
        self.assertEqual(page.count(renderer.BEGIN), 1)
        self.assertEqual(page.count(renderer.END), 1)
        # Marker existence is structural; committed catalog bytes are not a CI gate.

    def test_missing_duplicate_and_reversed_markers_are_refused(self) -> None:
        renderer = self.renderer
        for text in ("no markers", renderer.BEGIN, renderer.BEGIN * 2 + renderer.END, renderer.END + renderer.BEGIN):
            with self.subTest(text=text), self.assertRaises(ValueError):
                renderer.apply(text)

    def test_check_and_write_modes_on_an_isolated_fixture(self) -> None:
        renderer = self.renderer
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "index.html"
            stale = "before\n" + renderer.BEGIN + "\nstale\n" + renderer.END + "\nafter"
            path.write_text(stale, encoding="utf-8")
            with patch.object(renderer, "PAGE", path), redirect_stdout(io.StringIO()) as output:
                self.assertEqual(renderer.main(["--check"]), 1)
                self.assertIn("--write", output.getvalue())
                self.assertEqual(path.read_text(encoding="utf-8"), stale)
                self.assertEqual(renderer.main(["--write"]), 0)
                self.assertEqual(path.read_text(encoding="utf-8"), renderer.apply(stale))
                self.assertEqual(renderer.main(["--check"]), 0)

    def test_mobile_table_overflow_is_scoped_to_a_focusable_wrapper(self) -> None:
        output = self.renderer.render_region()
        self.assertRegex(
            output,
            r'<div class="model-chain-table-scroll" role="region" aria-label="Shipped model chains" tabindex="0">\s*<table class="model-chain-table">',
        )
        self.assertIn('scope="col"', output)
        self.assertIn('scope="row"', output)
        self.assertIn("</table>\n</div>", output)
        css = (ROOT / "site" / "styles.css").read_text(encoding="utf-8")
        wrapper = re.search(r"\.model-chain-table-scroll\s*\{([^}]+)\}", css).group(1)
        self.assertRegex(wrapper, r"max-width:\s*100%")
        self.assertRegex(wrapper, r"overflow-x:\s*auto")
        table = re.search(r"\.model-chain-table\s*\{([^}]+)\}", css).group(1)
        self.assertRegex(table, r"min-width:\s*48rem")
        self.assertNotIn("overflow-x", table)

    def test_pages_refreshes_the_table_before_preparing_the_site(self) -> None:
        workflow = (ROOT / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8")
        command = "python tools/render_site_model_chains.py --write"
        self.assertIn(command, workflow)
        self.assertLess(workflow.index(command), workflow.index("name: Prepare static site"))
        self.assertNotIn("python tools/render_site_model_chains.py --check", workflow)
        for path in (
            "tools/render_site_model_chains.py", "src/catalogs/model_chain_table.py",
            "src/coding/model_recommendations.py", "src/coding/model_routing.py",
        ):
            self.assertIn(f'"{path}"', workflow)


if __name__ == "__main__":
    unittest.main()
