"""The session picker's project column and Ctrl+E (`omh.tui.session_projects`, `session.project`)."""

from __future__ import annotations

from pathlib import Path
import sqlite3
import tempfile
import unittest

from _tui_lines import line_text
from omh.tui.app import App
from omh.tui.keys import CHAR, ENTER, TAB, Key
from omh.tui.session_picker import CHOOSE_KEYS, SessionPicker, session_rows
from omh.tui.session_projects import Project, Projects, project_of
from omh.tui.theme import DEFAULT_THEME
from omh.tui.width import line_width
from test_tui_gateway_attach import AdapterCase, TO_CLIENT, _answer, _call

NOW = 1_800_000_000.0
ALPHA = Project("p_a", "Alpha", "/w/alpha", ("/w/alpha",))
INNER = Project("p_b", "Inner", "", ("/w/alpha/inner",))


class ResolveTests(unittest.TestCase):
    def test_explicit_wins_then_the_deepest_folder_and_removed_stays_out(self) -> None:
        both = [ALPHA, INNER]
        self.assertEqual(project_of(both, "p_b", "/w/alpha", None), INNER)
        self.assertEqual(project_of(both, None, "/w/alpha/inner/x", None), INNER)
        self.assertEqual(project_of(both, "p_gone", "/w/alpha/y", None), ALPHA)  # archived or deleted id
        self.assertEqual(project_of(both, None, "/elsewhere", "/w/alpha"), ALPHA)  # repo root
        self.assertIsNone(project_of(both, "", "/w/alpha", "/w/alpha"))
        self.assertIsNone(project_of(both, None, "/w/alphabet", None))


def store(root: Path) -> dict[str, str]:
    db = sqlite3.connect(root / "projects.db")
    db.executescript("""
        CREATE TABLE projects (id TEXT, name TEXT, primary_path TEXT, archived INTEGER);
        CREATE TABLE project_folders (project_id TEXT, path TEXT, is_primary INTEGER, added_at INTEGER);
        INSERT INTO projects VALUES ('p_a', 'Alpha', '/w/alpha', 0), ('p_e', 'Empty', NULL, 0), ('p_x', 'Old', '/w', 1);
    """)
    db.commit()
    db.close()
    (root / "work").mkdir(exist_ok=True)
    db = sqlite3.connect(root / "state.db")
    db.executescript("""
        CREATE TABLE sessions (id TEXT, project_id TEXT, cwd TEXT, git_repo_root TEXT);
    """)
    db.executemany("INSERT INTO sessions VALUES (?, ?, ?, ?)",
                   [("s1", None, str(root / "work"), "/w/alpha"), ("s2", "", str(root / "work"), "/w/alpha")])
    db.commit()
    db.close()
    return {"HERMES_HOME": str(root), "HOME": str(root)}


LISTED = {"sessions": [{"id": sid, "title": f"Session {sid} with a long title", "message_count": 3,
                        "started_at": NOW - 60} for sid in ("s1", "s2")]}


class PickerTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.picker = SessionPicker(session_rows(LISTED), current="", projects=Projects(store(Path(folder.name))))

    def text(self, width: int) -> list[str]:
        lines = self.picker.lines(width, DEFAULT_THEME, 20, NOW)
        self.assertTrue(all(line_width(line) <= width for line in lines))
        return [line_text(line) for line in lines]

    def test_both_views_name_the_project_at_every_width(self) -> None:
        for profiles in (None, ()):
            self.picker.profiles = profiles
            for width in (40, 80, 140):
                with self.subTest(profiles=profiles, width=width):
                    rows = {sid: next(t for t in self.text(width) if f"Session {sid}" in t) for sid in ("s1", "s2")}
                    self.assertIn("Alpha", rows["s1"])
                    self.assertNotIn("Alpha", rows["s2"])

    def choose(self, *keys: Key):
        self.picker.handle_key(Key(CHAR, "e", ctrl=True))
        return [self.picker.handle_key(key) for key in keys][-1]

    def test_the_app_leaves_the_key_to_the_picker(self) -> None:
        self.assertFalse(App._display_key(None, Key(CHAR, "e", ctrl=True)))

    def test_the_pick_keeps_the_folder_unless_tab_says_to_move_it(self) -> None:
        kept = self.choose(Key(ENTER))
        self.assertEqual((kept.project_id, kept.folder), ("p_a", ""))
        moved = self.choose(Key(TAB), Key(ENTER))
        self.assertEqual((moved.project_id, moved.folder), ("p_a", "/w/alpha"))

    def test_remove_and_a_folderless_project_never_move(self) -> None:
        self.picker.handle_key(Key(CHAR, "e", ctrl=True))
        self.assertEqual([p.name if p else None for p in self.picker.choices()], ["Alpha", "Empty", None])
        self.assertEqual(self.picker.keys(), CHOOSE_KEYS)
        for char in "remove":
            self.picker.handle_key(Key(CHAR, char))
        self.picker.handle_key(Key(TAB))
        removed = self.picker.handle_key(Key(ENTER))
        self.assertEqual((removed.project_id, removed.folder), ("", ""))
        empty = self.choose(Key(CHAR, "E"), Key(CHAR, "m"), Key(TAB), Key(ENTER))
        self.assertEqual((empty.project_id, empty.folder), ("p_e", ""))


class StoreTests(unittest.TestCase):
    def test_the_tui_runtime_profile_reads_the_hosts_projects_and_its_own_sessions(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / ".hermes"
            own = root / "profiles" / "omh-tui"
            own.mkdir(parents=True)
            store(root)
            (root / "state.db").rename(own / "state.db")
            db = sqlite3.connect(root / "projects.db")
            db.executescript("""CREATE TABLE project_agents (project_id TEXT, profile TEXT);
                                INSERT INTO project_agents VALUES ('p_a', 'omh-tui');""")
            db.commit()
            db.close()
            self.assertEqual(Projects({"HERMES_HOME": str(own), "HOME": folder}).name(["s1"]), "Alpha")


    def test_scope_linked_worktree_and_a_folder_that_is_gone(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            environ = store(root)
            main, tree = root / "repo", root / "tree"
            (main / ".git" / "worktrees" / "tree").mkdir(parents=True)
            tree.mkdir()
            (tree / ".git").write_text(f"gitdir: {main}/.git/worktrees/tree\n")
            db = sqlite3.connect(root / "projects.db")
            db.executescript(f"""
                CREATE TABLE project_agents (project_id TEXT, profile TEXT);
                INSERT INTO project_agents VALUES ('p_a', 'default'), ('p_e', 'other');
                UPDATE projects SET primary_path = '{main}' WHERE id = 'p_a';
            """)
            db.commit()
            db.close()
            db = sqlite3.connect(root / "state.db")
            db.executemany("INSERT INTO sessions VALUES (?, NULL, ?, NULL)",
                           [("linked", str(tree)), ("lost", str(root / "nowhere"))])
            db.commit()
            db.close()
            projects = Projects(environ)
            self.assertEqual(projects.name(["linked"]), "Alpha")
            self.assertEqual([p.name for p in projects.offered(["s1"])], ["Alpha"])
            self.assertTrue(projects.folder_gone(["lost"], str(main)))
            self.assertFalse(projects.folder_gone(["linked"], str(main)))


class AdapterTests(AdapterCase):
    def sent(self, adapter, params: dict, **read: object) -> list:
        frame = self.own_call(adapter.from_client(_call(9, "session.project", params)), "session.resume")
        return adapter.from_owner(_answer(frame["id"], {"session_id": "s1", "revision": 4,
                                                        "execution_generation": 2, "running": False, **read}))

    def test_membership_alone_is_one_sidebar_mutation(self) -> None:
        for project_id, membership in (("p_a", {"state": "assigned", "project_id": "p_a"}), ("", {"state": "detached"})):
            with self.subTest(project_id=project_id):
                adapter = self.adapter()
                mutate = self.own_call(self.sent(adapter, {"session_id": "s1", "project_id": project_id}),
                                       "session.mutate")
                self.assertEqual(mutate["params"]["operation"], "sidebar")
                self.assertEqual(mutate["params"]["payload"], {"project_membership": membership})
                actions = adapter.from_owner(_answer(mutate["id"], {"revision": 5}))
                self.assertEqual(actions[-1], (TO_CLIENT, _answer(9, {"project_id": project_id})))

    def test_move_folder_rereads_then_moves_the_workspace(self) -> None:
        adapter = self.adapter()
        params = {"session_id": "s1", "project_id": "p_a", "cwd": "/w/alpha"}
        mutate = self.own_call(self.sent(adapter, params), "session.mutate")
        read = self.own_call(adapter.from_owner(_answer(mutate["id"], {"revision": 5})), "session.resume")
        move = self.own_call(adapter.from_owner(_answer(read["id"], {
            "session_id": "s1", "revision": 5, "execution_generation": 2, "running": False})), "session.mutate")
        self.assertEqual((move["params"]["operation"], move["params"]["payload"], move["params"]["expected_revision"]),
                         ("workspace", {"cwd": "/w/alpha"}, 5))
        self.assertEqual(adapter.from_owner(_answer(move["id"], {}))[-1],
                         (TO_CLIENT, _answer(9, {"project_id": "p_a"})))

    def test_move_folder_mid_turn_changes_nothing(self) -> None:
        adapter = self.adapter()
        actions = self.sent(adapter, {"session_id": "s1", "project_id": "p_a", "cwd": "/w/alpha"}, running=True)
        self.assertIn("nothing changed", actions[-1][1]["error"]["message"])
        self.assertNotIn("session.mutate", [frame.get("method") for _, frame in actions])


if __name__ == "__main__":
    unittest.main()
