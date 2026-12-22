"""Only a live worker's title takes the Agents colours in the roster or the HUD, and `● main`'s meter their glint."""

from __future__ import annotations

import unittest

from _tui_lines import line_text, lines_text
from test_tui_agent_view import agent_app, agent_event
from test_tui_panels import agent_row, hud_payload, with_agents
from test_tui_subagents import FIRST, SECOND, feed
from omh.tui.keys import DOWN, Key
from omh.tui.panels import HudSnapshot
from omh.tui.style import COLOR_16, COLOR_256, NO_COLOR, TRUECOLOR, Line
from omh.tui.subagents import MAIN_ID, Roster
from omh.tui.theme import DEFAULT_THEME, theme_named, workflow_aura
from omh.tui.width import line_width


def title_spans(row: Line) -> Line:
    base, glint = workflow_aura(DEFAULT_THEME, "agents")
    return tuple(span for span in row if span.style in (*base, *glint))


class LiveAgentsColourTests(unittest.TestCase):
    def test_simultaneous_workers_glint_independently_and_selection_keeps_its_bar(self) -> None:
        clock = [0.0]
        app, _ = agent_app(clock=lambda: clock[0], environ={"COLORTERM": "truecolor"}, frames=[])
        goal = "Review the API and integration tests"
        for key in (FIRST, SECOND):
            agent_event(app, "start", key, goal=goal)
        plain = app.roster.view_lines(96, app.theme, 0, 6, 0.0)
        first = app._agent_view(96, 32)
        self.assertEqual(lines_text(first), lines_text(plain))
        self.assertEqual(first[0], plain[0])
        for row in first[1:]:
            self.assertEqual(line_text(title_spans(row)), goal)
            self.assertGreater(len({s.style.fg for s in title_spans(row)}), 3)
            self.assertEqual(row[1], plain[1][1])  # spinner
            self.assertEqual(row[-1], plain[1][-1])  # right-hand figures
        self.assertNotEqual(title_spans(first[1]), title_spans(first[2]))
        clock[0] = .51
        moved = app._agent_view(96, 32)
        self.assertNotEqual(title_spans(first[1]), title_spans(moved[1]))
        app._on_input(Key(DOWN))
        listed = app._agent_view(96, 32)
        self.assertEqual(app.listed, (MAIN_ID, FIRST, SECOND))
        self.assertEqual({span.style for span in listed[1]}, {app.theme.menu_current})
        self.assertEqual(listed[2], moved[2])

    def test_main_queue_finished_and_dag_workers_keep_their_original_styles(self) -> None:
        roster = Roster()
        feed(roster, "spawn_requested", subagent_id="q", goal="Waiting for a slot")
        feed(roster, "start", subagent_id="dag", goal="Update tests [dag:run/tests]")
        self.assertTrue(roster.agents["dag"].dag_node)
        for result in ("completed", "failed", "interrupted", "cancelled"):
            feed(roster, "start", subagent_id=result, goal="Inspect the changes")
            feed(roster, "complete", subagent_id=result, status=result)
        plain = roster.view_lines(90, DEFAULT_THEME, 0, 10, 2.0)
        lit = roster.view_lines(90, DEFAULT_THEME, 0, 10, 2.0, aura=11)
        self.assertEqual(lit[1:], plain[1:])
        # `● main` keeps its own too, but for the band that runs along its meter's open cells while agents are out.
        self.assertEqual(line_text(lit[0]), line_text(plain[0]))
        was, now = ([(char, span.style) for span in row for char in span.text] for row in (plain[0], lit[0]))
        self.assertEqual({char for (char, style), (_, new) in zip(was, now) if new != style}, {"─"})

    def test_no_band_without_motion_truecolour_or_contrast_and_focus_holds_the_band(self) -> None:
        clock = [1.0]
        app, _ = agent_app(clock=lambda: clock[0])
        for depth, motion, theme in (
            (NO_COLOR, False, DEFAULT_THEME), (COLOR_16, True, DEFAULT_THEME), (COLOR_256, True, DEFAULT_THEME),
            (TRUECOLOR, False, DEFAULT_THEME), (TRUECOLOR, True, theme_named("default", "#808080")),
        ):
            with self.subTest(depth=depth, motion=motion):
                app.color_depth, app.motion, app.theme = depth, motion, theme
                rows = app.roster.view_lines(92, theme, app._spinner_frame(), 6, clock[0])
                self.assertEqual(app._agent_view(92, 32), rows)
        app.color_depth, app.motion, app.theme = TRUECOLOR, True, DEFAULT_THEME
        app.decoder.unfocused_at = clock[0]
        first = app._agent_view(92, 32)
        clock[0] += .51
        self.assertEqual(title_spans(first[1]), title_spans(app._agent_view(92, 32)[1]))
        app.decoder.unfocused_at = None
        self.assertNotEqual(title_spans(first[1]), title_spans(app._agent_view(92, 32)[1]))

    def test_narrow_and_collapsed_views_keep_whole_clusters_and_the_same_text(self) -> None:
        roster = Roster()
        for index in range(5):
            feed(roster, "start", subagent_id=str(index), goal="Review 👩🏽‍💻 테스트 and café")
        for width in (2, 6, 13, 19, 37, 92):
            with self.subTest(width=width):
                plain = roster.view_lines(width, DEFAULT_THEME, 0, 3, 4.0)
                actual = roster.view_lines(width, DEFAULT_THEME, 0, 3, 4.0, aura=7)
                self.assertEqual(lines_text(actual), lines_text(plain))
                self.assertEqual([line_width(row) for row in actual], [line_width(row) for row in plain])
                self.assertEqual(actual[-1], plain[-1])
                if "👩🏽‍💻" in line_text(plain[1]):
                    self.assertTrue(any("👩🏽‍💻" in span.text for span in actual[1]))

    def test_hud_fallback_colours_only_live_native_titles_and_preserves_the_grid(self) -> None:
        app, _ = agent_app(frames=[], environ={"COLORTERM": "truecolor"}, wall_clock=lambda: 0.0)
        goal = "Check workflow tests"
        rows = [agent_row(i, role="hermes-native", action=goal) for i in range(2)]
        payload = with_agents(hud_payload(), rows)
        payload["maestro"] = {"rows": [agent_row(2, role="hermes-native")]}
        app.hud = HudSnapshot(app.stored_id, payload, 0.0)
        live = app._agent_view(124, 48)
        self.assertEqual([line_text(title_spans(row)) for row in live], ["", "", goal, goal])
        self.assertNotEqual(title_spans(live[2]), title_spans(live[3]))
        plain = app._hud_view(payload, 124, 7, decorate=lambda _, line: line)
        self.assertEqual(lines_text(live), lines_text(plain))
        self.assertEqual(live[:2], plain[:2])
        for depth, motion in ((NO_COLOR, True), (COLOR_256, True), (TRUECOLOR, False)):
            app.color_depth, app.motion = depth, motion
            self.assertEqual(app._agent_view(124, 48), plain)

    def test_hud_fallback_excludes_board_unidentified_and_settled_workers(self) -> None:
        app, _ = agent_app(frames=[], environ={"COLORTERM": "truecolor"})
        for changes in ({"lane_backend": "kanban"}, {"state": "done"}, {"state": "queued"}, {"role": ""},
                        {"task_id": ""}, {"action": ""}, {"action": "Review [dag:run/tests]"}):
            with self.subTest(changes=changes):
                row = agent_row(0, role="hermes-native")
                row.update(changes)
                payload = with_agents(hud_payload(), [row])
                app.hud = HudSnapshot(app.stored_id, payload, 0.0)
                lines = app._agent_view(124, 48)
                self.assertEqual(len(lines), 2)
                self.assertFalse(title_spans(lines[1]))
                payload["active"] = False
                self.assertFalse(app._agent_view(124, 48))
