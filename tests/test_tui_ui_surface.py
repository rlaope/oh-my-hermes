"""omh_ui: one validator for the model and the TUI, a read-only panel drawn from the call's own arguments."""
import json
import unittest

from _local_package import load_local_package
from _tui_lines import lines_text
from test_tui_modes import drawn, make_app, type_text

load_local_package()

from omh.plugin_bundle.omh.tools.ui_tool import omh_ui_handler, surface_tree  # noqa: E402
from omh.tui.a2ui_surface import surface_rows  # noqa: E402
from omh.tui.app import Notification  # noqa: E402
from omh.tui.attach.gateway_attach import Adapter  # noqa: E402
from omh.tui.gateway import Event, ServerRequest  # noqa: E402
from omh.tui.keys import BUTTON_LEFT, CHAR, ENTER, ESCAPE, LEFT, RIGHT, Key, Mouse  # noqa: E402
from omh.tui.width import line_width  # noqa: E402
from omh.tui.theme import DEFAULT_THEME as THEME  # noqa: E402
from omh.tui.transcript import TOOL_ERROR, TOOL_OK, Transcript, block_rows  # noqa: E402
from omh.tui.ui_chart import ChartPager, ChartSnapshot  # noqa: E402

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


def chart(*, title="Deploy latency", points=None):
    if points is None:
        points = [{"label": f"Day {i:02}", "value": i} for i in range(1, 19)]
    return [{"id": "root", "component": "Chart", "title": title, "points": points}]


def deliver_chart(app, components, *, sid=None, tool_id="chart", result=None):
    sid = app.sid if sid is None else sid
    app._on_event(Event("tool.start", sid, {"tool_id": tool_id, "name": "omh_ui", "args": {"components": components}}))
    app._on_event(Event("tool.complete", sid, {"tool_id": tool_id, "name": "omh_ui",
                                              "result": result if result is not None else {"shown": True}}))


class ResumeSurfaceTests(unittest.TestCase):
    def replay(self, components, receipts, *, display_overrides=None, duplicate_display=False):
        args = {"components": components}
        call = {"id": "ui-1", "type": "function", "function": {"name": "omh_ui", "arguments": json.dumps(args)}}
        stored = [{"role": "assistant", "content": None, "tool_calls": [call]}, *receipts]
        # The owner sends the stored conversation separately from its compact display projection.
        row = {"role": "tool", "name": "omh_ui", "tool_call_id": "ui-1", "args": args,
               "context": '{"components": [raw preview]}', **(display_overrides or {})}
        display = [row, dict(row)] if duplicate_display else [row]
        adapter = Adapter({})
        [(_, request)] = adapter.from_client({"id": 1, "method": "session.resume", "params": {"session_id": "saved"}})
        self.assertTrue(request["params"]["display_projection"])
        [(_, reply)] = adapter.from_owner({"id": 1, "result": {
            "session_id": "saved", "messages": stored, "display_messages": display,
        }})
        app, client = make_app()
        app._draw_history(reply["result"]["messages"])
        self.assertIsNone(app.transcript.chart_view)
        self.assertIsNone(app.pager)
        self.assertEqual(client.calls, [])
        text = "\n".join(lines_text(app.transcript.history_lines(80, THEME, details=False)))
        return text

    @staticmethod
    def receipt(content='{"shown": true}', **fields):
        return {"role": "tool", "tool_name": "omh_ui", "tool_call_id": "ui-1", "content": content, **fields}

    def test_resume_draws_the_accepted_card_and_static_chart(self):
        for components, marker in ((PANEL, "Left cell"), (chart(), "Day 12")):
            with self.subTest(marker=marker):
                text = self.replay(components, [self.receipt()])
                self.assertIn(marker, text)
                self.assertNotIn("components", text)
                self.assertNotIn("^O zoom", text)
                self.assertNotIn("http", text)
                if marker == "Day 12":
                    self.assertIn("Deploy latency", text)
                    self.assertNotIn("Day 11", text)

    def test_resume_never_guesses_acceptance_or_prints_the_payload(self):
        for receipts in (
            [], [self.receipt('{"shown": 1}')], [self.receipt("not json")],
            [self.receipt('{"shown": true, "error": "refused"}')],
            [self.receipt('{"shown": true, "status": "blocked"}')],
            [self.receipt(tool_name="other")], [self.receipt(tool_call_id="other")],
            [self.receipt(), self.receipt('{"error": "same ID"}')],
        ):
            with self.subTest(receipts=receipts):
                text = self.replay(PANEL, receipts)
                self.assertIn("omh_ui", text)
                self.assertNotIn("Left cell", text)
                self.assertNotIn("components", text)

    def test_resume_ignores_ambiguous_or_unmatched_projected_results(self):
        ambiguous = self.replay(PANEL, [self.receipt()], duplicate_display=True)
        unmatched = self.replay(PANEL, [], display_overrides={"content": '{"shown": true}'})
        for text in (ambiguous, unmatched):
            self.assertIn("omh_ui", text)
            self.assertNotIn("Left cell", text)
            self.assertNotIn("components", text)


class ChartTests(unittest.TestCase):
    def test_invalid_payloads_do_not_draw(self):
        bad_points = [[], [{"label": "x", "value": 1}] * 31, [{"label": "", "value": 1}],
                      [{"label": "x" * 81, "value": 1}], [{"label": "x", "value": 1, "action": "click"}]]
        bad_points += [[{"label": "x", "value": value}] for value in (True, "2", -1, 10**12 + 1,
                                                                       float("inf"), float("nan"))]
        for components in [*(chart(points=points) for points in bad_points), chart(title=" "),
                           [{**chart()[0], "id": "other"}], [*PANEL, {**chart()[0], "id": "nested"}]]:
            with self.subTest(components=components):
                self.assertIn("error", json.loads(omh_ui_handler({"components": components})))
                self.assertIsNone(surface_rows(components, 80, THEME))

    def test_snapshot_labels_are_inert_and_fit_narrow_columns_even_at_zero(self):
        components = chart(title="[Latency](https://hidden/(x))", points=[
            {"label": "界界\x1b[31m界", "value": 0}, {"label": "[Zero](https://hidden)", "value": 0.0}])
        rows = surface_rows(components, 20, THEME)
        text = "\n".join(lines_text(rows))
        self.assertIn("Latency", text)
        self.assertIn("Zero", text)
        for forbidden in ("https://", "\x1b", "█"):
            self.assertNotIn(forbidden, text)
        self.assertTrue(all(line_width(row) <= 20 for row in rows))

    def test_chart_filters_in_place_and_closes_without_a_gateway_call(self):
        for cols, rows in ((80, 24), (120, 40)):
            with self.subTest(cols=cols, rows=rows):
                app, client = make_app(busy=True, cols=cols, rows=rows)
                app.adopt_cursor_row(1)  # mouse reports need a known physical origin
                deliver_chart(app, chart())
                screen = "\n".join(drawn(app))
                self.assertIn("18 of 18 points · scale 0–18", screen)
                self.assertEqual(screen.count("Deploy latency"), 1)
                self.assertIsNone(app.pager)
                app._on_input(Key(LEFT))
                self.assertIn("14 of 18 points · scale 0–18", "\n".join(drawn(app)))
                type_text(app, "draft")
                app._on_input(Key(LEFT))
                self.assertEqual(app.composer.caret, 4)
                self.assertEqual(app.transcript.chart_view.count, 14)
                view, above, hits = app.chart_clickable
                last = app.region.last_row(rows)
                app._on_input(Mouse(BUTTON_LEFT, hits[0].start + 2, last - above + 1))
                self.assertEqual(view.count, 7)
                app._on_input(Key(CHAR, "o", ctrl=True))
                short = "\n".join(drawn(app))
                self.assertIn("7 of 18 points · scale 0–18", short)
                self.assertNotIn("Day 11", short)
                self.assertIn("Day 12", short)
                app._on_input(Key(RIGHT))
                app._on_input(Key(ESCAPE))
                self.assertIsNone(app.pager)
                self.assertEqual(app.transcript.chart_view.count, 14)
                self.assertEqual(client.calls, [])  # ranges, zoom and leaving zoom stay local
                app._on_input(Key(ESCAPE))  # a turn runs: this Esc stops it, as it does with no chart docked
                self.assertIsNone(app.transcript.chart_view)
                self.assertIn("14 of 18 points", "\n".join(drawn(app)))
                self.assertEqual(app.composer.text, "draft")
                self.assertEqual([method for method, _ in client.calls], ["session.interrupt"])
                self.assertEqual(client.answers, [])

    def test_short_dock_keeps_zoom_but_not_hidden_range_keys(self):
        for rows, with_notice in ((8, False), (11, False), (12, True)):
            with self.subTest(rows=rows, with_notice=with_notice):
                app, client = make_app(rows=rows)
                if with_notice:
                    app._on_event(Event("notification.show", app.sid, {"text": "A competing notification"}))
                deliver_chart(app, chart())
                screen = "\n".join(drawn(app))
                self.assertIn("Deploy latency", screen)
                self.assertNotIn("[All]", screen)
                self.assertNotIn("← → range", screen)
                self.assertIsNone(app.chart_clickable)
                if with_notice:
                    self.assertIn("A competing notification", screen)
                app._on_input(Key(LEFT))
                self.assertEqual(app.transcript.chart_view.count, 18)
                app._on_input(Key(CHAR, "o", ctrl=True))
                self.assertIsInstance(app.pager, ChartPager)
                app._on_input(Key(LEFT))
                self.assertEqual(app.transcript.chart_view.count, 14)
                self.assertEqual(client.calls, [])

    def test_no_chart_slot_means_no_chart_shortcuts(self):
        app, _ = make_app(rows=8)
        app._on_event(Event("notification.show", app.sid, {"text": "Gateway notice"}))
        app.copy_note = Notification("Copied", "info", "copy")
        deliver_chart(app, chart())
        screen = "\n".join(drawn(app))
        for text in ("Gateway notice", "Copied"):
            self.assertIn(text, screen)
        for text in ("Deploy latency", "^O zoom", "← → range"):
            self.assertNotIn(text, screen)
        app._on_input(Key(LEFT))
        app._on_input(Key(ESCAPE))
        self.assertEqual(app.transcript.chart_view.count, 18)
        app._on_input(Key(CHAR, "o", ctrl=True))
        self.assertNotIsInstance(app.pager, ChartPager)

    def test_replacing_a_zoomed_chart_exits_zoom_and_keeps_its_selected_range(self):
        for input_before_redraw in (False, True):
            with self.subTest(input_before_redraw=input_before_redraw):
                app, client = make_app()
                deliver_chart(app, chart())
                app._on_input(Key(CHAR, "o", ctrl=True))
                self.assertIsInstance(app.pager, ChartPager)
                app._on_input(Key(LEFT))
                deliver_chart(app, chart(title="Refused"), tool_id="failed", result={"error": "refused"})
                self.assertIsInstance(app.pager, ChartPager)
                deliver_chart(app, chart(title="Second chart"), tool_id="second")
                if input_before_redraw:
                    app._on_input(Key(LEFT))
                self.assertIn("Second chart", "\n".join(drawn(app)))
                self.assertIsNone(app.pager)
                self.assertEqual(app.transcript.chart_view.count, 18)
                app._on_input(Key(LEFT))
                self.assertEqual(app.transcript.chart_view.count, 14)
                snapshots = [block for block in app.transcript.shown_blocks() if isinstance(block, ChartSnapshot)]
                self.assertEqual([(block.chart.title, block.count) for block in snapshots], [("Deploy latency", 14)])
                self.assertEqual(client.calls, [])

    def test_chart_stays_in_its_session_and_yields_to_clarify(self):
        app, client = make_app()
        deliver_chart(app, chart(title="Outside"), sid="other-session")
        self.assertIsNone(app.transcript.chart_view)
        deliver_chart(app, chart())
        deliver_chart(app, chart(title="Failed"), tool_id="failed", result={"error": "refused"})
        self.assertEqual(app.transcript.chart_view.chart.title, "Deploy latency")
        app._on_input(Key(CHAR, "o", ctrl=True))
        self.assertIsNotNone(app.pager)
        app._on_server_request(ServerRequest("q", "clarify", {
            "questions": [{"qid": "q0", "question": "Which?", "choices": ["red", "blue"]}],
        }))
        self.assertIsNone(app.pager)
        self.assertIsNone(app.transcript.chart_view)
        self.assertEqual(app.slot.method, "clarify")
        self.assertEqual(client.calls, [])
        self.assertEqual(client.answers, [])

    def test_replacing_or_sending_freezes_the_selected_chart(self):
        app, client = make_app()
        deliver_chart(app, chart())
        app._on_input(Key(LEFT))
        deliver_chart(app, chart(title="Second chart"), tool_id="second")
        self.assertEqual(app.transcript.chart_view.chart.title, "Second chart")
        type_text(app, "next question")
        app._on_input(Key(ENTER))
        self.assertIsNone(app.transcript.chart_view)
        snapshots = [block for block in app.transcript.shown_blocks() if isinstance(block, ChartSnapshot)]
        self.assertEqual([(block.chart.title, block.count) for block in snapshots],
                         [("Deploy latency", 14), ("Second chart", 18)])

    def test_escape_during_a_turn_still_interrupts_and_keeps_the_chart_snapshot(self):
        app, client = make_app(busy=True)
        deliver_chart(app, chart())
        app._on_input(Key(LEFT))
        drawn(app)
        app._on_input(Key(ESCAPE))
        self.assertEqual([method for method, _ in client.calls], ["session.interrupt"])
        self.assertIsNone(app.transcript.chart_view)
        snapshots = [block for block in app.transcript.shown_blocks() if isinstance(block, ChartSnapshot)]
        self.assertEqual([(block.chart.title, block.count) for block in snapshots], [("Deploy latency", 14)])


if __name__ == "__main__":
    unittest.main()
