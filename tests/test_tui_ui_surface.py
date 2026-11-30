"""omh_ui: one validator for the model and the TUI, a read-only panel drawn from the call's own arguments."""
import json
import unittest

from _local_package import load_local_package
from _tui_lines import lines_text

load_local_package()

from omh.plugin_bundle.omh.tools.ui_tool import omh_ui_handler, surface_tree  # noqa: E402
from omh.tui.a2ui_surface import surface_rows  # noqa: E402
from omh.tui.gateway import Event  # noqa: E402
from omh.tui.theme import DEFAULT_THEME as THEME  # noqa: E402
from omh.tui.transcript import Transcript, block_rows  # noqa: E402

PANEL = [
    {"id": "root", "component": "Card", "child": "body"},
    {"id": "body", "component": "Column", "children": ["title", "line", "cols", "items"]},
    {"id": "title", "component": "Text", "text": "**Deploy** [docs](http://a/(b)) done"},
    {"id": "line", "component": "Divider"},
    {"id": "cols", "component": "Row", "children": ["left", "right"]},
    {"id": "left", "component": "Text", "text": "Left cell"},
    {"id": "right", "component": "Text", "text": "Right cell"},
    {"id": "items", "component": "List", "children": ["one", "two"]},
    {"id": "one", "component": "Text", "text": "first"},
    {"id": "two", "component": "Text", "text": "second"},
]


class UiSurfaceTests(unittest.TestCase):
    def test_nested_layout_draws_inside_a_card_with_link_targets_dropped(self):
        rendered = lines_text(surface_rows(PANEL, 60, THEME))
        self.assertTrue(rendered[0].startswith("╭") and rendered[-1].startswith("╰"))
        text = "\n".join(rendered)
        self.assertIn("Deploy docs done", text)
        self.assertNotIn("http", text)
        self.assertTrue(any("Left cell" in row and "Right cell" in row for row in rendered))
        self.assertIn("• first", text)
        self.assertIn("─" * 10, text)

    def test_a_tree_the_validator_refuses_is_named_to_the_model_and_not_drawn(self):
        cycle = [{"id": "root", "component": "Column", "children": ["root"]}]
        cases = {
            "drawn twice": cycle,
            "no record": [{"id": "root", "component": "Card", "child": "gone"}],
            "use one of": [{"id": "root", "component": "Button", "label": "Go"}],
            "1-64": [],
        }
        for reason, components in cases.items():
            with self.subTest(reason):
                self.assertIn(reason, surface_tree(components))
                self.assertIn(reason, json.loads(omh_ui_handler({"components": components}))["error"])
                self.assertIsNone(surface_rows(components, 60, THEME))
        self.assertEqual(json.loads(omh_ui_handler({"components": PANEL})), {"shown": True})

    def test_the_transcript_draws_the_panel_under_the_call_row(self):
        transcript = Transcript()
        transcript.apply(Event("tool.start", "s", {"tool_id": "t1", "name": "omh_ui", "args": {"components": PANEL}}))
        transcript.apply(Event("tool.complete", "s", {"tool_id": "t1", "name": "omh_ui", "result": {"shown": True}}))
        rendered = "\n".join(lines_text(block_rows(transcript.blocks[-1], 70, THEME)))
        self.assertIn("omh_ui", rendered)
        self.assertNotIn("Card", rendered)
        self.assertIn("Left cell", rendered)


if __name__ == "__main__":
    unittest.main()
