"""Static command parity: classify names, not the execution authority behind them.

The matrix deliberately excludes optional skills and agent-provided commands.
It is plain data so tools can read it with ast.literal_eval without starting a TUI.
"""

import unittest

from omh.tui import slash
from omh.tui.antigravity_shell import ALIASES, split, while_working
from omh.tui.antigravity_view import COMMANDS


MATRIX = {
    "common_editor": "copy defaults details diff exit help history keys q queue quit rewind theme timestamps ts wallpaper",
    "same_name_native_owner": "cost effort image model new paste permissions reasoning resume s session sessions steer",
    "paired_workspace": "sync todos workspace",
    "paired_records": "agents artifacts bots dag inbox kanban persistent places signals watches",
    "antigravity_editor": "activity capabilities file hermes hud mouse pairs reconnect recover request status timeline transfer",
    "antigravity_native": "branch btw fork plan roots usage",
    "antigravity_workspace": "conventions goal hooks memory omh skills subgoal",
    "hermes_only": "antigravity clear compact detail export gateway logs omh-model redraw reload-skills reload_skills reset switch topup ulw-loop whats-new whatsnew yolo",
}


class ParityTests(unittest.TestCase):
    def test_each_static_name_has_one_route_on_each_side(self):
        groups = {key: names.split() for key, names in MATRIX.items()}
        names = [name for items in groups.values() for name in items]
        self.assertEqual(len(names), len(set(names)))
        agy = {item.split()[0].removeprefix("/") for item in (*COMMANDS, *ALIASES, "/quit")}
        hermes = slash.known_names()
        shared = {name for key, items in groups.items() if not key.startswith(("antigravity_", "hermes_")) for name in items}
        self.assertSetEqual(agy & set(hermes), shared)
        self.assertSetEqual(set(hermes) - agy, set(groups["hermes_only"]))
        self.assertSetEqual(agy | set(hermes), set(names))

    def test_busy_shortcuts_do_not_route_to_native_writes(self):
        for text in ("/s move", "/cost quota", "/q resume", "/reasoning high", "/ts on",
                     "/sync resolve code apply", "/request /agents", "/todos done 2 a"):
            with self.subTest(text=text):
                self.assertFalse(while_working(*split(text)))
        self.assertEqual(split("/cost local"), ("/usage", "local"))
        self.assertTrue(while_working(*split("/cost local")))
