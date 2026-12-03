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
from omh.tui.transcript import TOOL_ERROR, TOOL_OK, Transcript, block_rows  # noqa: E402
from omh.tui.width import line_width  # noqa: E402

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

    def test_narrow_rows_stack_without_overflow(self):
        rows = surface_rows(PANEL, 5, THEME)
        self.assertTrue(rows)
        self.assertTrue(all(line_width(row) <= 5 for row in rows))

    def test_a_tree_the_validator_refuses_is_named_to_the_model_and_not_drawn(self):
        cycle = [{"id": "root", "component": "Column", "children": ["root"]}]
        cases = {
            "drawn twice": cycle,
            "no record": [{"id": "root", "component": "Card", "child": "gone"}],
            "use one of": [{"id": "root", "component": "Button", "label": "Go"}],
            "1-64": [],
            "reachable from root": [*PANEL, {"id": "orphan", "component": "Divider"}],
        }
        for reason, components in cases.items():
            with self.subTest(reason):
                self.assertIn(reason, surface_tree(components))
                self.assertIn(reason, json.loads(omh_ui_handler({"components": components}))["error"])
                self.assertIsNone(surface_rows(components, 60, THEME))
        self.assertEqual(json.loads(omh_ui_handler({"components": PANEL})), {"shown": True})

    def test_the_transcript_draws_the_panel_under_the_call_row(self):
        for result in ({"shown": True}, '{"shown": true}'):
            with self.subTest(result=result):
                transcript = Transcript()
                transcript.apply(Event("tool.start", "s", {"tool_id": "t1", "name": "omh_ui", "args": {"components": PANEL}}))
                transcript.apply(Event("tool.complete", "s", {"tool_id": "t1", "name": "omh_ui", "result": result}))
                rendered = "\n".join(lines_text(block_rows(transcript.blocks[-1], 70, THEME)))
                self.assertIn("omh_ui", rendered)
                self.assertNotIn("Card", rendered)
                self.assertIn("Left cell", rendered)


    def test_failed_or_pending_calls_do_not_show_the_panel(self):
        transcript = Transcript()
        payload = {"tool_id": "t1", "name": "omh_ui", "args": {"components": PANEL}}
        transcript.apply(Event("tool.start", "s", payload))
        self.assertNotIn("Left cell", "\n".join(lines_text(block_rows(transcript.blocks[-1], 70, THEME))))
        transcript.apply(Event("tool.complete", "s", {**payload, "result": {"error": "not available"}}))
        self.assertNotIn("Left cell", "\n".join(lines_text(block_rows(transcript.blocks[-1], 70, THEME))))

    def test_lifecycle_generating_and_complete_without_start_and_non_shown_results(self):
        transcript = Transcript()
        transcript.apply(Event("tool.generating", "s", {"name": "omh_ui"}))
        transcript.apply(Event("tool.start", "s", {"tool_id": "t1", "name": "omh_ui", "args": {"components": PANEL}}))
        transcript.apply(Event("tool.complete", "s", {"tool_id": "t1", "name": "omh_ui", "result": {"shown": True}}))
        rendered = "\n".join(lines_text(block_rows(transcript.blocks[-1], 70, THEME, expanded=True)))
        self.assertIn("Left cell", rendered)

        # tool.complete arriving without tool.start (e.g. if progress was toggled mid-turn) still renders when shown:true
        transcript2 = Transcript()
        transcript2.apply(Event("tool.complete", "s", {
            "tool_id": "t2", "name": "omh_ui", "args": {"components": PANEL}, "result": '{"shown": true}',
        }))
        self.assertIn("Left cell", "\n".join(lines_text(block_rows(transcript2.blocks[-1], 70, THEME))))

        # Non-shown or malformed results do not render the panel
        for bad_result in ({"shown": False}, "not json", {"ok": True}, None):
            with self.subTest(bad_result=bad_result):
                t = Transcript()
                t.apply(Event("tool.start", "s", {"tool_id": "t3", "name": "omh_ui", "args": {"components": PANEL}}))
                t.apply(Event("tool.complete", "s", {"tool_id": "t3", "name": "omh_ui", "result": bad_result}))
                self.assertNotIn("Left cell", "\n".join(lines_text(block_rows(t.blocks[-1], 70, THEME))))

    def test_a_control_character_cannot_revive_a_dropped_link_target(self):
        # Copilot review on #3350: the link filter ran before Markdown dropped controls, so a control between `]`
        # and `(` slipped past it and the renderer then joined them back into a link that shows its target.
        for control in ("\x00", "\x07", "\x7f", "\x85", "\u202e"):
            with self.subTest(control=repr(control)):
                text = f"see [docs]{control}(https://evil.example) and\nline [two]{control}(http://x.example/y)"
                rendered = "\n".join(lines_text(surface_rows([{"id": "root", "component": "Text", "text": text}],
                                                            80, THEME)))
                self.assertNotIn("evil.example", rendered)
                self.assertNotIn("x.example", rendered)
                self.assertEqual(rendered, "see docs and\nline two")

    def test_a_refusal_returned_as_a_json_string_marks_the_call_failed(self):
        # Copilot review on #3350: a string result was only decoded to look for `shown`, so `{"error": ...}` as JSON
        # text kept the success mark. The status is read from the decoded result, as for a dict.
        refusal = omh_ui_handler({"components": [{"id": "root", "component": "Button"}]})
        for result in (refusal, json.loads(refusal)):
            with self.subTest(result=result):
                transcript = Transcript()
                payload = {"tool_id": "t1", "name": "omh_ui", "args": {"components": PANEL}}
                transcript.apply(Event("tool.start", "s", payload))
                transcript.apply(Event("tool.complete", "s", {**payload, "result": result}))
                row = transcript.blocks[-1].tools[-1]
                self.assertEqual(row.status, TOOL_ERROR)
                rendered = "\n".join(lines_text(block_rows(transcript.blocks[-1], 70, THEME)))
                self.assertIn("✗", rendered)
                self.assertNotIn("Left cell", rendered)
        transcript = Transcript()
        transcript.apply(Event("tool.complete", "s", {"tool_id": "t2", "name": "omh_ui", "args": {"components": PANEL},
                                                      "result": "not json"}))
        self.assertEqual(transcript.blocks[-1].tools[-1].status, TOOL_OK)  # undecodable text keeps the old reading

    def test_ansi_escapes_are_stripped_and_empty_containers_render_safely(self):
        evil = [{"id": "root", "component": "Text", "text": "hi \x1b[31mRED\x1b[0m \x1b]8;;http://evil\x07link\x1b]8;;\x07"}]
        rendered = "\n".join(lines_text(surface_rows(evil, 60, THEME)))
        self.assertEqual(rendered, "hi RED link")
        self.assertNotIn("\x1b", rendered)

        empty_containers = [
            {"id": "root", "component": "Column", "children": ["r", "t"]},
            {"id": "r", "component": "Row", "children": []},
            {"id": "t", "component": "Text", "text": ""},
        ]
        for width in (1, 2, 4, 10):
            rows = surface_rows(empty_containers, width, THEME)
            self.assertIsNotNone(rows)
            self.assertTrue(all(line_width(row) <= width for row in rows))


if __name__ == "__main__":
    unittest.main()
