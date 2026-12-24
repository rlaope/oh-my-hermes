"""A live group of calls never gets shorter, so no band of blank rows opens over the composer.

The owner's report (2026-12-24): two `terminal` calls went out together, the first finished and opened its output,
the second started and both folded into `terminal · 2 calls`. The region keeps its height on the bottom rows, so the
rows the output gave up stood blank through eleven seconds of thinking, and the reply then filled them at once.
"""

from __future__ import annotations

from itertools import product
import unittest

from _tui_lines import line_text
from omh.tui.gateway import Event
from omh.tui.keys import CHAR, Key
from omh.tui.theme import DEFAULT_THEME
from omh.tui.transcript import ToolGroup, block_rows
from test_tui_modes import SID, drawn, make_app

PRINTED = {"output": "\n".join(f"line {n}" for n in range(40)), "exit_code": 0}
FAILED = {"output": "boom", "exit_code": 1, "error": "exit 1"}


class Turn:
    """A turn on the screen's bottom rows, its calls sent one event at a time."""

    def __init__(self, rows: int = 40) -> None:
        self.app, _client = make_app(busy=True, rows=rows, cols=100)
        self.app._on_input(Key(CHAR, "l", ctrl=True))
        drawn(self.app)
        self.app.transcript.add_notice("\n".join(f"above {n}" for n in range(rows * 2)))
        drawn(self.app)
        self.event("message.start")

    def event(self, kind: str, **payload: object) -> None:
        self.app._on_event(Event(kind, SID, payload))

    def draft(self, name: str = "terminal") -> None:
        self.event("tool.generating", name=name)

    def start(self, call: str, name: str = "terminal") -> None:
        self.event("tool.start", tool_id=call, name=name, args={"command": f"run {call}"}, context=f"run {call}")

    def complete(self, call: str, name: str = "terminal", result: dict | None = None) -> None:
        self.event("tool.complete", tool_id=call, name=name, args={"command": f"run {call}"},
                   result=PRINTED if result is None else result, duration_s=0.4)

    def pad(self) -> int:
        drawn(self.app)
        return self.app.frame_budget.pad

    def group(self) -> list[str]:
        group = next(block for block in reversed(self.app.transcript.blocks) if isinstance(block, ToolGroup))
        return [line_text(row).rstrip() for row in block_rows(group, 100, DEFAULT_THEME)]


class LiveRunHeightTests(unittest.TestCase):
    def test_two_calls_sent_together_fold_from_the_first_frame_and_leave_no_blank_band(self) -> None:
        turn = Turn()
        turn.event("message.delta", text="Checking both.")
        turn.draft()
        turn.draft()
        self.assertEqual(turn.group(), ["┃ ◌ terminal · 2 calls", "┃   ⎿  …", "┃      …"])
        self.assertEqual(turn.pad(), 0)
        for call in ("a", "b"):
            turn.start(call)
            self.assertEqual(turn.pad(), 0, f"{call} started")
            turn.complete(call)
            self.assertEqual(turn.pad(), 0, f"{call} finished")
        self.assertEqual(turn.group(), ["┃ ● terminal · 2 calls  0.8s", "┃   ⎿  run a  0.4s", "┃      run b  0.4s"])
        self.assertEqual(turn.app.region.last_row(40), 39)

    def test_a_call_that_comes_later_takes_the_rows_of_the_output_it_folds(self) -> None:
        turn = Turn()
        turn.draft()
        turn.start("a")
        turn.complete("a")
        self.assertEqual(turn.group(), ["┃ ● terminal(run a)  0.4s", "┃   ⎿  … +37 lines · ctrl+o shows all",
                                        "┃      line 37", "┃      line 38", "┃      line 39"])
        self.assertEqual(turn.pad(), 0)
        turn.draft()
        self.assertEqual(turn.group(), ["┃ ◌ terminal · 2 calls", "┃   ⎿  run a  0.4s", "┃        line 38",
                                        "┃        line 39", "┃      …"])
        for call, left in (("b", ["line 38", "line 39"]), ("c", ["line 39"]), ("d", []), ("e", [])):
            if call != "b":
                turn.draft()
            turn.start(call)
            self.assertEqual(turn.pad(), 0, f"{call} started")
            turn.complete(call)
            self.assertEqual(turn.pad(), 0, f"{call} finished")
            self.assertEqual([row.strip("┃ ") for row in turn.group() if "line " in row], left, call)

    def test_the_settled_run_shows_its_commands_alone(self) -> None:
        turn = Turn()
        for call in ("a", "b"):
            turn.draft()
            turn.start(call)
            turn.complete(call)
        self.assertTrue(any("line 39" in row for row in turn.group()))
        turn.event("message.delta", text="Both passed.")
        self.assertEqual(turn.group(), ["┃ ● terminal · 2 calls  0.8s", "┃   ⎿  run a  0.4s", "┃      run b  0.4s"])
        self.assertEqual(turn.pad(), 0)

    def test_a_first_call_that_printed_nothing_leaves_nothing_under_it(self) -> None:
        turn = Turn()
        for call in ("a", "b"):
            turn.start(call)
            turn.complete(call, result={"output": "", "exit_code": 0})
        self.assertEqual(turn.group(), ["┃ ● terminal · 2 calls  0.8s", "┃   ⎿  run a  0.4s", "┃      run b  0.4s"])

    def test_a_lone_draft_keeps_its_name(self) -> None:
        for name in ("terminal", "skill_view"):
            with self.subTest(name=name):
                turn = Turn()
                turn.draft(name)
                self.assertEqual(turn.group(), [f"┃ ◌ {name}"])

    def test_a_bridge_draft_under_another_call_waits_for_the_tool_it_reaches(self) -> None:
        turn = Turn()
        turn.draft("tool_call")
        self.assertEqual(turn.group(), ["┃ ◌ tool_call"])
        turn.start("a", "omh_status")
        turn.complete("a", "omh_status")
        before = turn.group()
        turn.draft("tool_call")
        self.assertEqual(turn.group(), before)
        turn.start("b", "omh_status")
        self.assertEqual(len(turn.group()), len(before))
        self.assertIn("omh_status · 2 calls", turn.group()[0])

    def test_no_order_of_calls_makes_a_live_group_shorter(self) -> None:
        # Each call: its tool, whether the model wrote it with the one before it, and whether it fails.
        kinds = [(name, together, result) for name in ("terminal", "skill_view", "bridged")
                 for together in (False, True) for result in (PRINTED, FAILED)]
        for calls in product(kinds, repeat=3):
            turn = Turn.__new__(Turn)
            turn.app, _client = make_app(busy=True, rows=40, cols=100)
            turn.event("message.start")
            messages: list[list[tuple[str, str, dict]]] = []
            for index, (name, together, result) in enumerate(calls):
                if not together or not messages:
                    messages.append([])
                messages[-1].append((f"c{index}", name, result))
            height, seen = 0, []
            label = [(name, together, result is FAILED) for name, together, result in calls]

            def grew(step: str) -> None:
                nonlocal height
                rows = turn.group()
                seen.append((step, len(rows)))
                self.assertGreaterEqual(len(rows), height, f"{label}: {seen}")
                height = len(rows)

            for message in messages:
                for _call, name, _result in message:
                    turn.draft("tool_call" if name == "bridged" else name)
                    grew("draft")
                for call, name, result in message:
                    tool = "omh_status" if name == "bridged" else name
                    turn.start(call, tool)
                    grew(f"start {call}")
                    turn.complete(call, tool, result)
                    grew(f"complete {call}")


if __name__ == "__main__":
    unittest.main()
