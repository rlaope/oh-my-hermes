"""The live dock: rows arrive one after another at their final height, a batch reads as one meter, an end lights up."""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from _local_package import load_local_package

load_local_package()

from _tui_lines import line_text, lines_text  # noqa: E402
from omh.tui.app import REDUCED_TICK_SECONDS, TICK_SECONDS  # noqa: E402
from omh.tui.gateway import Event  # noqa: E402
from omh.tui.layout import AIRY_ROWS, max_height  # noqa: E402
from omh.tui.motion import (  # noqa: E402
    ENTER_SECONDS, ENTER_SPREAD, ENTER_STAGGER, ENTER_TICK_SECONDS, METER_CELLS, SETTLE_SECONDS, Arrival, batch_meter, entered,
    entering, share_meter,
)
from omh.tui.panels import HudSnapshot  # noqa: E402
from omh.tui.style import Span  # noqa: E402
from omh.tui.subagents import Roster, _plain_said  # noqa: E402
from omh.tui.theme import DEFAULT_THEME as THEME  # noqa: E402
from omh.tui.width import line_width  # noqa: E402
from test_tui_agent_view import pinned  # noqa: E402
from test_tui_dag_tree import tree_app  # noqa: E402
from test_tui_modes import SID, make_app  # noqa: E402
from test_tui_panels import hud_payload  # noqa: E402
from test_tui_subagents import feed  # noqa: E402

GOALS = ("Audit the guidance text", "Review the toolkit code", "Check the 한글 rows 👩🏽‍💻")
CALL = {"tool_id": "d1", "name": "delegate_task", "context": "3 tasks",
        "args": {"tasks": [{"goal": f"{goal} [dag:run/n{at}]"} for at, goal in enumerate(GOALS)]}}
AGENTS = {**CALL, "args": {"tasks": [{"goal": goal} for goal in GOALS]}}


def roster(count: int = 3) -> Roster:
    held = Roster()
    for index in range(count):
        feed(held, "start", 0.0, f"sa-{index}", goal=GOALS[index % 3])
    return held


class ArrivalTests(unittest.TestCase):
    def test_an_arriving_row_grows_by_whole_clusters_and_ends_as_itself(self) -> None:
        line = (Span("  ├─ ", THEME.dim), Span("한글 👩🏽‍💻 test", THEME.text))
        before = -1
        for step in range(11):
            drawn = entering(line, step / 10, THEME.user, keep=1)
            text = line_text(drawn)
            self.assertTrue(line_text(line).startswith(text), text)
            self.assertGreaterEqual(line_width(drawn), before)
            before = line_width(drawn)
        self.assertEqual(entering(line, 1.0, THEME.user, keep=1), line)
        self.assertEqual((entered(None, 5.0), entered(1.0, None)), (1.0, 1.0))

    def test_a_batchs_rows_arrive_in_order_and_the_view_never_changes_height(self) -> None:
        held = roster()
        starts = [agent.enters_at for agent in held.agents.values()]
        for at, start in enumerate(starts):
            self.assertAlmostEqual(start, at * ENTER_STAGGER)
        whole = held.view_lines(120, THEME, 0, 7, 0.0)
        for moment in (0.0, 0.1, 0.2, 0.3):
            rows = held.view_lines(120, THEME, 0, 7, moment, motion=True)
            self.assertEqual(len(rows), len(whole))
            widths = [line_width(row) for row in rows[1:]]
            self.assertEqual(widths, sorted(widths, reverse=True), "an earlier agent is never behind a later one")
        self.assertTrue(held.arriving(starts[-1]))
        self.assertFalse(held.arriving(starts[-1] + ENTER_SECONDS + 0.01))

    def test_reduced_motion_shows_every_row_whole_at_once(self) -> None:
        app, _client = make_app(busy=True, rows=36, cols=120, clock=lambda: 5.0)
        app.motion = False
        app._on_event(Event("tool.start", SID, CALL))
        text = "\n".join(lines_text(app._tail(120)))
        for goal in GOALS:
            self.assertIn(goal, text)

    def test_the_dock_ticks_for_what_moves_and_an_ended_rows_light_goes_out(self) -> None:
        now = [10.0]
        app, _client = make_app(rows=36, cols=120, clock=lambda: now[0])
        self.assertIsNone(app._dock_tick())
        app._on_event(Event("subagent.start", SID, {"subagent_id": "sa-0", "goal": GOALS[0]}))
        app._render_when_due()
        self.assertEqual(app._dock_tick(), ENTER_TICK_SECONDS)
        now[0] += 1.0
        app._render_when_due()
        self.assertFalse(app._busy())
        self.assertEqual(app._dock_tick(), TICK_SECONDS, "a child outlives the turn, so its row keeps turning")
        for still in ("unfocused", "reduced"):
            app.decoder.unfocused_at, app.motion = (now[0], True) if still == "unfocused" else (None, False)
            self.assertEqual(app._dock_tick(), REDUCED_TICK_SECONDS, f"{still}: only its clock counts on")
        app.motion = True
        app._on_event(Event("subagent.complete", SID, {"subagent_id": "sa-0", "status": "completed"}))
        app._render_when_due()
        now[0] += SETTLE_SECONDS + 5
        self.assertEqual(app._dock_tick(), TICK_SECONDS, "the last frame drew it lit: one more puts the light out")
        self.assertTrue(app._dock_due(now[0]))
        app._render_when_due()
        self.assertIsNone(app._dock_tick(), "and an idle session is still again")

    def test_a_figure_dropped_never_comes_back_as_the_row_narrows(self) -> None:
        for cells in (2, 3, 15, 16, 19, 20, 21):
            held = Roster()
            feed(held, "start", 0.0, "sa-0", goal="find usages of old_api in the tree", model="m" * cells)
            kept = None
            for width in range(140, 20, -1):
                row = line_text(held.view_lines(width, THEME, 0, 7, 10.0)[1])
                shown = ("m" * cells in row, "10s" in row, "0 tools" in row)
                if kept is not None:
                    self.assertFalse(any(new and not old for new, old in zip(shown, kept)), (cells, width, row))
                kept = shown

    def test_the_main_rows_figures_never_come_back_and_its_words_outlast_the_meter(self) -> None:
        held = Roster()
        for at in range(7):
            feed(held, "start" if at != 2 else "spawn_requested", 0.0, f"sa-{at}", goal=f"goal {at}")
        for at, status in ((3, "failed"), (4, "completed"), (5, "completed"), (6, "interrupted")):
            feed(held, "complete", 5.0, f"sa-{at}", status=status)
        kept = None
        for width in range(120, 18, -1):
            row = line_text(held.view_lines(width, THEME, 0, 9, 12.0)[0])
            self.assertLessEqual(len(row), width)
            shown = ("0 tools" in row, "━" in row, "1 failed" in row)
            if kept is not None:
                self.assertFalse(any(new and not old for new, old in zip(shown, kept)), (width, row))
            self.assertTrue(shown[2] or not shown[1], f"the meter's colour alone says what failed: {width} {row}")
            kept = shown

    def test_an_unfocused_window_shows_every_row_whole_and_leaves_none_lit(self) -> None:
        now = [10.0]
        app, _client = make_app(rows=36, cols=120, clock=lambda: now[0])
        app.decoder.unfocused_at = 9.0
        app._on_event(Event("subagent.spawn_requested", SID, {"subagent_id": "sa-0", "goal": GOALS[0]}))
        app._render()
        self.assertIn(GOALS[0], line_text(app._agent_view(120, 36)[1]))
        self.assertEqual(app._dock_tick(), REDUCED_TICK_SECONDS, "a waiting agent's clock counts on too")
        app.decoder.unfocused_at = None
        app._on_event(Event("subagent.complete", SID, {"subagent_id": "sa-0", "status": "completed"}))
        app._render()
        app.decoder.unfocused_at = now[0]
        self.assertIsNotNone(app._dock_tick(), "the last frame drew it lit: one more, although focus is gone")
        app._render()
        self.assertIsNone(app._dock_tick())

    def test_a_large_batch_is_soon_there_and_a_view_without_rows_asks_for_no_frames(self) -> None:
        held = Roster()
        for at in range(60):
            feed(held, "start", 3.0, f"sa-{at}", goal="g")
        self.assertFalse(held.arriving(3.0 + ENTER_SPREAD + ENTER_SECONDS))
        app, _client = make_app(rows=5, cols=120, clock=lambda: 5.0)
        app._on_event(Event("subagent.start", SID, {"subagent_id": "sa-0", "goal": GOALS[0]}))
        app._render()
        self.assertEqual(app.frame_budget.agents, 0)
        self.assertIsNone(app._dock_tick())

    def test_the_apps_own_tree_types_a_new_layer_in_only_while_focused(self) -> None:
        for focused in (True, False):
            now = [10.0]
            app, _client = tree_app(rows=40, children=False)
            app.clock = lambda: now[0]
            del app.tree_arrival.draw  # the app's own `Arrival`, which `make_app` stands in for
            app.decoder.unfocused_at = None if focused else 9.0
            first = lines_text(app._agent_view(120, 40))
            self.assertEqual("DAG" not in first[0], focused, first)
            self.assertEqual(app.tree_arrival.moving(now[0]), focused)
            now[0] += 2.0
            whole = lines_text(app._agent_view(120, 40))
            self.assertIn("DAG", whole[0])
            app.decoder.unfocused_at = None
            self.assertEqual(lines_text(app._agent_view(120, 40)), whole, "nothing replays once focus is back")

    def test_the_blank_row_goes_with_the_view(self) -> None:
        for rows in (AIRY_ROWS - 1, AIRY_ROWS, 50):
            app, _client = make_app(rows=rows, cols=120, clock=lambda: 5.0)
            pinned(app)
            before = app.region.height
            for at in range(3):
                app._on_event(Event("subagent.start", SID, {"subagent_id": f"sa-{at}", "goal": GOALS[at % len(GOALS)]}))
            app._render()
            self.assertGreater(app.region.height, before)
            app.roster.agents.clear()
            app._render()
            self.assertEqual(app.region.height, before, rows)

    def test_a_tall_terminal_sets_the_view_off_by_a_blank_row_and_a_short_one_does_not(self) -> None:
        for rows, gap in ((AIRY_ROWS - 1, 0), (AIRY_ROWS, 1), (50, 1)):
            app, _client = make_app(rows=rows, cols=120, clock=lambda: 5.0)
            for at in range(2):
                app._on_event(Event("subagent.start", SID, {"subagent_id": f"sa-{at}", "goal": GOALS[at]}))
            app._render()
            self.assertEqual((app.frame_budget.agents, app.frame_budget.agents_gap), (3, gap), rows)
            self.assertLessEqual(app.frame_budget.total, max_height(rows))

    def test_new_rows_of_a_run_arrive_and_the_ones_on_screen_stay(self) -> None:
        arrival, lines = Arrival(), [(Span("  "), Span(f"row {at} of the run"),) for at in range(20)]
        keys = [f"n{at}" for at in range(20)]
        first = arrival.draw("run", lines[:2], keys[:2], 0.0, THEME.user)
        self.assertEqual([line_text(line) for line in first], ["  ", "  "])
        self.assertEqual(arrival.draw("run", lines[:2], keys[:2], 1.0, THEME.user), lines[:2])
        later = arrival.draw("run", lines, keys, 2.0, THEME.user)
        self.assertEqual(later[:2], lines[:2])
        self.assertNotEqual(later[2:], lines[2:])
        self.assertFalse(arrival.moving(2.0 + ENTER_SPREAD + ENTER_SECONDS), "however many rows, they are soon there")
        self.assertEqual([line_text(line) for line in arrival.draw("next", lines[:1], keys[:1], 9.0, THEME.user)], ["  "])


class LaunchTests(unittest.TestCase):
    def test_a_launch_is_a_tree_of_titles_without_markers(self) -> None:
        now = [1.0]
        app, _client = make_app(busy=True, rows=36, cols=120, clock=lambda: now[0])
        app._on_event(Event("tool.start", SID, CALL))
        now[0] = 3.0
        rows = [row.rstrip() for row in lines_text(app.transcript.live_lines(120, THEME, now=now[0]))]
        self.assertIn("┃ ○ 3 agents launching…", rows)
        self.assertIn(f"┃   ├─ {GOALS[0]}", rows)
        self.assertIn(f"┃   └─ {GOALS[2]}", rows)
        app._on_event(Event("tool.complete", SID, {**CALL, "result": {"status": "dispatched"}, "duration_s": 0.7}))
        rows = [row.rstrip() for row in lines_text(app.transcript.live_lines(120, THEME, now=now[0]))]
        self.assertIn("┃ ● 3 agents launched  (↓ to manage)  0.7s", rows)

    def launch_rows(self, *routes: dict, call: dict = AGENTS, width: int = 120, turn_between: bool = False,
                    dags: tuple[dict, ...] = ()) -> list[str]:
        app, _client = make_app(busy=True, rows=36, cols=width, clock=lambda: 9.0)
        app._on_event(Event("message.start", SID, {}))
        for at, result in enumerate(routes):
            route = {"tool_id": f"r{at}", "name": "omh_delegate_route", "args": {}}
            app._on_event(Event("tool.start", SID, route))
            app._on_event(Event("tool.complete", SID, {**route, "result": result}))
        for at, dag in enumerate(dags):
            asked = {"tool_id": f"g{at}", "name": "omh_dag", "args": {"action": "ready"}}
            app._on_event(Event("tool.start", SID, asked))
            app._on_event(Event("tool.complete", SID, {**asked, "result": dag}))
        if turn_between:
            app._on_event(Event("message.complete", SID, {"text": "", "status": "complete"}))
            app._on_event(Event("message.start", SID, {}))
        app._on_event(Event("tool.start", SID, call))
        app._on_event(Event("tool.complete", SID, {**call, "result": {"status": "dispatched"}}))
        rows = [row.rstrip() for row in lines_text(app.transcript.live_lines(width, THEME))]
        return [row for row in rows if "├─" in row or "└─" in row]

    def test_every_agent_of_a_launch_says_what_it_runs_as(self) -> None:
        routed = {"status": "routed", "category": "visual-engineering"}
        self.assertEqual(self.launch_rows(routed), [
            f"┃   ├─ {GOALS[0]} (visual-engineering)", f"┃   ├─ {GOALS[1]} (visual-engineering)",
            f"┃   └─ {GOALS[2]} (visual-engineering)"])
        for results, label in (
            ([routed, {"status": "fell_back", "category": "writing"}], "writing"),
            ([{**routed, "identity": "builtin:reviewer"}], "reviewer"),
            ([routed, {"status": "error", "error": "no"}], "visual-engineering"),
            ([routed, {"status": "status", "category": "deep"}], "visual-engineering"),
        ):
            for row in self.launch_rows(*results):
                self.assertTrue(row.endswith(f" ({label})"), row)

    def test_an_agent_with_no_route_to_name_keeps_its_title_alone(self) -> None:
        routed = {"status": "routed", "category": "visual-engineering"}
        bare = [f"┃   ├─ {GOALS[0]}", f"┃   ├─ {GOALS[1]}", f"┃   └─ {GOALS[2]}"]
        self.assertEqual(self.launch_rows(), bare)
        self.assertEqual(self.launch_rows({"status": "routed", "category": "unspecified-high"}), bare)
        self.assertEqual(self.launch_rows({"status": "not_applied", "category": "deep"}), bare)
        for status in ("exhausted_to_inherit", "cleared", "restored", "foreign_edit", "foreign_config",
                       "unrecorded_value_not_ours"):
            self.assertEqual(self.launch_rows(routed, {"status": status}), bare, status)
        self.assertEqual(self.launch_rows(routed, turn_between=True), bare, "a route ends with its turn")

    def test_a_tasks_own_role_or_option_names_it_alone(self) -> None:
        tasks = [{"goal": "Read it", "omh_role": "reviewer"}, {"goal": "Draw it", "option": "opus"}, {"goal": "Ship it"}]
        call = {**CALL, "args": {"tasks": tasks}}
        rows = self.launch_rows({"status": "option_selected", "option": "opus", "category": "artistry"}, call=call)
        self.assertEqual(rows, ["┃   ├─ Read it (reviewer)", "┃   ├─ Draw it (artistry)", "┃   └─ Ship it"])

    def test_an_option_two_routes_share_names_neither(self) -> None:
        call = {**CALL, "args": {"tasks": [{"goal": "Draw it", "option": "big"}]}}
        chosen = [{"status": "option_selected", "option": "big", "category": name} for name in ("deep", "artistry", "deep")]
        self.assertEqual(self.launch_rows(chosen[0], chosen[0], call=call), ["┃   └─ Draw it (deep)"])
        self.assertEqual(self.launch_rows(*chosen[:2], call=call), ["┃   └─ Draw it"])
        self.assertEqual(self.launch_rows(*chosen, call=call), ["┃   └─ Draw it"], "a third choice settles nothing")

    def test_a_dag_nodes_child_is_named_by_its_node_and_by_no_other_route(self) -> None:
        dag = {"status": "ok", "run": "run", "nodes": [
            {"id": "n0", "category": "deep"}, {"id": "n1", "category": "deep", "identity": "custom:critic"},
            {"id": "n2", "category": "unspecified-low"}]}
        named = [f"┃   ├─ {GOALS[0]} (deep)", f"┃   ├─ {GOALS[1]} (critic)", f"┃   └─ {GOALS[2]}"]
        routed = {"status": "routed", "category": "writing"}
        self.assertEqual(self.launch_rows(dags=(dag,), call=CALL), named)
        self.assertEqual(self.launch_rows(routed, dags=(dag,), call=CALL), named)
        self.assertEqual(self.launch_rows(dags=(dag,), call=CALL, turn_between=True), named, "a node outlives a turn")
        other = {"status": "ok", "run": "other", "nodes": [{"id": "n0", "category": "quick"}]}
        refused = {"status": "refused", "reason": "invalid_run_id"}
        self.assertEqual(self.launch_rows(dags=(dag, other, refused), call=CALL), named, "each run keeps its own nodes")
        for row in self.launch_rows(routed, dags=(other,), call=CALL):
            self.assertTrue(row.endswith(" (writing)"), row)
        option = {"status": "option_selected", "option": "big", "category": "writing"}
        call = {**CALL, "args": {"tasks": [{"goal": f"{GOALS[0]} [dag:run/n9]", "option": "big"}]}}
        self.assertEqual(self.launch_rows(option, call=call), [f"┃   └─ {GOALS[0]}"])

    def test_a_label_is_drawn_clean_and_beside_the_count_of_the_rest(self) -> None:
        tasks = [{"goal": f"Read part {at}", "omh_role": "\x1b[31mre\u202eviewer\x1b[0m\nmore"} for at in range(14)]
        rows = self.launch_rows(call={**CALL, "args": {"tasks": tasks}})
        self.assertEqual(rows[0], "┃   ├─ Read part 0 (reviewer)")
        self.assertEqual(rows[-1], "┃   └─ +5 more")

    def test_a_narrow_launch_cuts_the_title_before_its_label_and_then_drops_the_label(self) -> None:
        call = {**CALL, "args": {"tasks": [{"goal": "Audit every page of the public site for 한글 rows"}]}}
        routed = {"status": "routed", "category": "visual-engineering"}
        for width in range(24, 90):
            (row,) = self.launch_rows(routed, call=call, width=width)
            self.assertLessEqual(line_width((Span(row),)), width)
            self.assertIn("Audit", row)
            self.assertEqual("(" in row, row.endswith("(visual-engineering)"), "a label is whole or not there")
        self.assertIn("(visual-engineering)", self.launch_rows(routed, call=call, width=60)[0])
        self.assertNotIn("(", self.launch_rows(routed, call=call, width=36)[0])

    def test_a_launch_in_an_unfocused_window_is_whole_from_its_first_frame(self) -> None:
        for focused in (True, False):
            now = [1.0]
            app, _client = make_app(busy=True, rows=36, cols=120, clock=lambda: now[0])
            app.motion = True
            app.decoder.unfocused_at = None if focused else 0.5
            app._on_event(Event("tool.start", SID, CALL))
            view = SimpleNamespace(transcript=app.transcript, subagent_id="none")  # an agent's own view, the same
            for draw in (lambda: app._view_tail(view, 120), lambda: app._tail(120)):
                text = "\n".join(lines_text(draw()))
                self.assertEqual(all(goal in text for goal in GOALS), not focused)
            self.assertEqual(app.transcript.arriving(now[0]), focused)
            if not focused:  # nor does it type itself in as the focus comes back
                app.decoder.unfocused_at = None
                self.assertIn(GOALS[2], "\n".join(lines_text(app._tail(120))))

    def test_a_control_action_and_a_failed_launch_keep_the_calls_own_row(self) -> None:
        for args, result in (({"action": "list"}, {}), (CALL["args"], {"error": "too many tasks"}),
                             (CALL["args"], {"results": [{"status": "failed", "error": "boom"}]})):
            app, _client = make_app(busy=True, rows=36, cols=120, clock=lambda: 9.0)
            app._on_event(Event("tool.start", SID, {**CALL, "args": args}))
            app._on_event(Event("tool.complete", SID, {**CALL, "args": args, "result": result}))
            text = "\n".join(lines_text(app.transcript.live_lines(120, THEME)))
            self.assertIn("delegate_task", text)
            self.assertNotIn("launched", text)


class OwnCallsTests(unittest.TestCase):
    def test_the_info_line_counts_this_sessions_calls_and_never_another_ones(self) -> None:
        now = [10.0]
        app, _client = make_app(busy=True, rows=36, cols=160, clock=lambda: now[0])
        payload = hud_payload()
        payload["activity"].update(live=True, post_tool_call_observed=True, open_call_count=19,
                                   oldest_open_elapsed_seconds=784)
        app.hud = HudSnapshot(app.stored_id, payload, 0.0)
        self.assertNotIn("tool", line_text(app._info_line(160)))
        app._on_event(Event("tool.start", SID, {"tool_id": "t1", "name": "terminal", "args": {"command": "ls"}}))
        now[0] = 15.0
        self.assertIn("1 tool · 5s", line_text(app._info_line(160)))
        app._on_event(Event("tool.start", SID, {"tool_id": "t2", "name": "terminal", "args": {"command": "pwd"}}))
        app._on_event(Event("tool.complete", SID, {"tool_id": "t1", "name": "terminal", "result": {"output": "a"}}))
        self.assertIn("1 tool · 0s", line_text(app._info_line(160)), "the oldest call now is another one")
        app._on_event(Event("tool.complete", SID, {"tool_id": "t2", "name": "terminal", "result": {"output": "a"}}))
        self.assertNotIn("1 tool", line_text(app._info_line(160)))


class MeterTests(unittest.TestCase):
    def test_a_batch_meter_keeps_its_width_and_never_hides_a_failure(self) -> None:
        for total in (1, 5, 12, 40):
            widths = set()
            for done in range(total + 1):
                for failed in range(total - done + 1):
                    meter = batch_meter(done, failed, total, THEME, THEME.user, phase=done)
                    widths.add(line_width(meter))
                    self.assertEqual(any(span.style == THEME.error for span in meter), failed > 0)
            self.assertEqual(len(widths), 1)

    def test_a_meter_is_full_exactly_when_every_member_settled(self) -> None:
        for total in (1, 5, 12, 13, 16, 24, 40):
            for failed in range(min(total, 4) + 1):
                for stopped in range(min(total - failed, 4) + 1):
                    for done in range(total - failed - stopped + 1):
                        meter = batch_meter(done, failed, total, THEME, THEME.user, stopped=stopped)
                        out = total - done - failed - stopped
                        self.assertEqual("─" in line_text(meter), out > 0, (total, done, failed, stopped))
                        self.assertEqual(any(span.style == THEME.error for span in meter), failed > 0)

    def test_what_was_stopped_settles_the_meter_without_reading_as_done(self) -> None:
        for total in (1, 3, 7, 40):
            meter = batch_meter(total - 1, 0, total, THEME, THEME.user, stopped=1)
            self.assertEqual(line_text(meter).count("━"), line_width(meter), total)
            self.assertIn(THEME.muted, [span.style for span in meter])

    def test_each_wait_of_a_persistent_run_counts_down_from_full(self) -> None:
        app, _client = make_app(rows=36, cols=120, clock=lambda: 0.0)
        now = [100.0]
        app.wall_clock = lambda: now[0]
        for wait in (60.0, 10.0):
            due = now[0] + wait
            app.persistent = SimpleNamespace(state="waiting", due_in=lambda due=due: due - now[0], status=lambda: {
                "rounds": 1, "max_rounds": 50, "elapsed_seconds": 0, "max_seconds": 7200, "wait_seconds": 1,
                "progress": "0 steps", "review": "pending", "strategy": "Auto", "reason": ""})
            self.assertEqual(line_text(app._persistent_line(120)).count("━"), METER_CELLS, wait)
            now[0] += wait / 2
            self.assertEqual(line_text(app._persistent_line(120)).count("━"), METER_CELLS // 2, wait)

    def test_a_reply_loses_its_marks_and_nothing_else(self) -> None:
        for said, kept in (("## **Found** `x` leak", "Found x leak"), ("> - one", "one"), ("---", ""),
                           ("-5% on p95", "-5% on p95"), ("--no-color is unused", "--no-color is unused"),
                           ("*.py keep 2**3 = 8", "*.py keep 2**3 = 8"), ("#3396 is fixed", "#3396 is fixed")):
            self.assertEqual(_plain_said(said), kept)

    def test_a_share_shows_any_progress_and_is_full_only_when_whole(self) -> None:
        self.assertEqual(line_text(share_meter(0.001, THEME.ok, THEME.dim)).count("━"), 1)
        self.assertEqual(line_text(share_meter(0.999, THEME.ok, THEME.dim)).count("━"), METER_CELLS - 1)
        self.assertEqual(line_text(share_meter(1.0, THEME.ok, THEME.dim)), "━" * METER_CELLS)

    def test_a_row_says_what_its_agent_does_and_then_what_it_found(self) -> None:
        held = roster(1)
        feed(held, "tool", 1.0, "sa-0", tool_name="read_file", tool_preview="src/tui/app.py", tool_count=1)
        self.assertIn("read_file src/tui/app.py", line_text(held.view_lines(120, THEME, 0, 7, 2.0)[1]))
        feed(held, "complete", 3.0, "sa-0", status="completed", summary="**Two** dead helpers.")
        self.assertIn("Two dead helpers.", line_text(held.view_lines(120, THEME, 0, 7, 9.0)[1]))


if __name__ == "__main__":
    unittest.main()
