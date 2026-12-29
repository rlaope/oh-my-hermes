"""The session picker's project column and Ctrl+E (`omh.tui.session_projects`, `session.project`)."""

from __future__ import annotations

from contextlib import closing
from dataclasses import replace
from pathlib import Path
import sqlite3
import tempfile
import unittest

from _tui_lines import line_text
from omh.tui.app import App
from omh.tui.gateway_contract import call_problem
from omh.tui.keys import CHAR, DOWN, ENTER, ESCAPE, LEFT, TAB, Key
from omh.tui.session_picker import CHOOSE_KEYS, SessionPicker, session_rows
from omh.tui.session_projects import Project, Projects, project_of
from omh.tui.theme import DEFAULT_THEME
from omh.tui.width import line_width
from test_tui_gateway_attach import AdapterCase, TO_CLIENT, _answer, _call

from test_tui_modes import answer, make_app

EDIT = Key(CHAR, "e", ctrl=True)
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
                   [("s1", "p_a", str(root / "work"), "/w/alpha"), ("s2", "", str(root / "work"), "/w/alpha")])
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


class ProjectRoutingTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.app, self.client = make_app(environ=store(self.root), cols=110, rows=36)
        self.app.stored_id = "s1"
        self.app.launch_profile = "default"
        self.app.shared_gateway = True

    def open(self):
        self.app._open_session_picker(LISTED)
        return self.app.picker

    def keys(self, *keys):
        for key in keys:
            self.app._on_input(key)

    def test_current_folder_targets_live_id_and_refreshes_without_switching(self) -> None:
        picker = self.open()
        self.keys(EDIT, Key(TAB), Key(ENTER))
        self.assertEqual(self.client.calls, [("session.project", {"session_id": self.app.sid,
                                                               "project_id": "p_a", "cwd": "/w/alpha"})])
        with closing(sqlite3.connect(self.root / "state.db")) as db:
            db.execute("UPDATE sessions SET project_id='p_e' WHERE id='s1'")
            db.commit()
        answer(self.app, self.client, {"project_id": "p_a"})
        self.assertIs(self.app.picker, picker)
        self.assertEqual(picker.project_name(picker.selected()), "Empty")
        self.assertFalse(picker.out)

    def test_busy_current_allows_membership_and_an_idle_other_row_can_move(self) -> None:
        self.app.turn_pending = True
        picker = self.open()
        self.keys(EDIT, Key(TAB), Key(ENTER))
        self.assertFalse(self.client.calls)
        self.assertIn("nothing changed", picker.notes["s1"])
        self.keys(EDIT, Key(ENTER), Key(DOWN), EDIT, Key(TAB), Key(ENTER))
        self.assertEqual(self.client.calls, [
            ("session.project", {"session_id": self.app.sid, "project_id": "p_a"}),
            ("session.project", {"session_id": "s2", "project_id": "p_a", "cwd": "/w/alpha"}),
        ])

    def test_another_running_session_only_blocks_its_own_move(self) -> None:
        picker = self.open()
        picker.rows[1] = replace(picker.rows[1], running=True)
        self.keys(Key(DOWN), EDIT, Key(TAB), Key(ENTER))
        self.assertIn("nothing changed", picker.notes["s2"])
        self.assertFalse(self.client.calls)
        self.keys(EDIT, Key(ENTER))
        self.assertEqual(self.client.calls, [("session.project", {"session_id": "s2", "project_id": "p_a"})])

    def test_stdio_and_read_only_never_offer_the_edit(self) -> None:
        self.app.shared_gateway = False
        picker = self.open()
        self.keys(EDIT)
        self.assertFalse(picker.choosing)
        self.assertNotIn("Ctrl+E", picker.keys()[0])
        self.assertIn("shared", picker.notes["s1"])
        self.app.picker = None
        self.app.shared_gateway = True
        picker = self.open()
        picker.rows[0] = replace(picker.rows[0], resumable=False)
        self.keys(EDIT)
        self.assertFalse(picker.choosing)
        self.assertFalse(self.client.calls)

    def test_chooser_preserves_session_cursor_filter_and_paging_token(self) -> None:
        picker = self.open()
        picker.next_page = "page-2"
        self.keys(Key(CHAR, "s"), Key(DOWN), EDIT, Key(CHAR, "a"))
        self.assertFalse(self.app._picker_cards())
        for cap in (0, 1, 2, 3, 12):
            lines = picker.lines(80, DEFAULT_THEME, cap, NOW)
            self.assertLessEqual(len(lines), cap)
            if cap:
                self.assertIn("Alpha", "\n".join(map(line_text, lines)))
            if cap >= 3:
                self.assertIn("a", line_text(lines[picker.caret[0]]))
        self.keys(Key(ESCAPE))
        self.assertEqual((picker.selected().id, picker.query, picker.next_page), ("s2", "s", "page-2"))
        self.keys(Key(CHAR, "g", ctrl=True))
        self.assertEqual(self.client.calls, [("session.list", {"page": "page-2"})])

    def test_waiting_picker_leaves_ctrl_e_to_the_composer(self) -> None:
        self.app.list_asked_draft = ""
        self.keys(Key(CHAR, "x"), Key(LEFT))
        picker = self.open()
        self.keys(EDIT, Key(CHAR, "y"))
        self.assertEqual(self.app.composer.text, "xy")
        self.assertFalse(picker.choosing)
        self.assertFalse(self.client.calls)

    def test_duplicate_ids_are_profile_scoped_even_for_local_history(self) -> None:
        other = self.root / "profiles" / "other"
        other.mkdir(parents=True)
        (other / "config.yaml").touch()
        store(other)
        with closing(sqlite3.connect(other / "state.db")) as db:
            db.execute("UPDATE sessions SET project_id='p_e'")
            db.commit()
        with closing(sqlite3.connect(self.root / "projects.db")) as db:
            db.executescript("""CREATE TABLE project_agents (project_id TEXT, profile TEXT);
                              INSERT INTO project_agents VALUES ('p_a','default'), ('p_e','other');""")
        rows = session_rows(LISTED, profile="default")
        local = replace(rows[0], id="", local=object(), profile="other")
        picker = SessionPicker([*rows, local], current="s1", profiles=("default", "other"),
                               gateway_profile="default", projects=Projects(self.app.environ))
        self.assertEqual([picker.project_name(row) for row in (rows[0], local)], ["Alpha", "Empty"])
        picker.handle_key(EDIT)
        self.assertEqual([p.id for p in picker.choices() if p], ["p_a"])
        picker.handle_key(Key(ESCAPE))
        picker.handle_key(Key(TAB, shift=True))
        picker.handle_key(EDIT)
        self.assertFalse(picker.choosing)

    def test_windows_folder_identity_and_profile_without_session(self) -> None:
        project = replace(ALPHA, folders=(r"C:\Work\Café",))
        self.assertIs(project_of([project], None, "c:/WORK/Cafe\u0301/src", None), project)
        self.assertEqual(Projects(self.app.environ).offered(["absent"]), [])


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
                actions = adapter.from_owner(_answer(mutate["id"], {"session_id": "s1", "operation": "sidebar",
                                                                      "revision": 5, "project_id": project_id}))
                self.assertEqual(actions[-1], (TO_CLIENT, _answer(9, {"project_id": project_id})))

    def test_move_folder_rereads_then_moves_the_workspace(self) -> None:
        adapter = self.adapter()
        params = {"session_id": "s1", "project_id": "p_a", "cwd": "/w/alpha"}
        mutate = self.own_call(self.sent(adapter, params), "session.mutate")
        read = self.own_call(adapter.from_owner(_answer(mutate["id"], {
            "session_id": "s1", "operation": "sidebar", "revision": 5, "project_id": "p_a", "execution_generation": 2})),
            "session.resume")
        move = self.own_call(adapter.from_owner(_answer(read["id"], {
            "session_id": "s1", "revision": 5, "execution_generation": 2, "running": False})), "session.mutate")
        self.assertEqual((move["params"]["operation"], move["params"]["payload"], move["params"]["expected_revision"]),
                         ("workspace", {"cwd": "/w/alpha"}, 5))
        self.assertEqual(adapter.from_owner(_answer(move["id"], {
            "session_id": "s1", "operation": "workspace", "revision": 6, "execution_generation": 3, "cwd": "/w/alpha"}))[-1],
                         (TO_CLIENT, _answer(9, {"project_id": "p_a"})))

    def test_resolved_owner_is_fenced_and_a_later_edit_stops_the_move(self) -> None:
        for change in ({"revision": 6}, {"session_id": "different"}, {"execution_generation": 3},
                       {"running": True}, {"pending": [{"status": "queued"}]}):
            with self.subTest(change=change):
                adapter = self.adapter()
                params = {"session_id": "tip", "project_id": "p_a", "cwd": "/w/alpha"}
                mutate = self.own_call(self.sent(adapter, params, subscription_id="temp"), "session.mutate")
                self.assertEqual(mutate["params"]["session_id"], "s1")
                read = self.own_call(adapter.from_owner(_answer(mutate["id"], {
                    "session_id": "s1", "operation": "sidebar", "revision": 5, "execution_generation": 2,
                    "project_id": "p_a"})), "session.resume")
                self.assertEqual(read["params"], {"session_id": "s1", "omit_messages": True})
                actions = adapter.from_owner(_answer(read["id"], {
                    "session_id": "s1", "revision": 5, "execution_generation": 2, "running": False, **change}))
                self.assertEqual(actions[0][1]["method"], "session.detach")
                self.assertEqual(len(actions), 2)
                self.assertIn("Project set; folder not moved", actions[-1][1]["error"]["message"])

    def test_incomplete_read_or_busy_queue_never_writes(self) -> None:
        for change in ({"revision": None}, {"pending": [{"status": "unknown"}]}, {"execution_generation": None}):
            with self.subTest(change=change):
                actions = self.sent(self.adapter(), {"session_id": "s1", "project_id": "p_a", "cwd": "/x"}, **change)
                self.assertIn("error", actions[-1][1])
                self.assertNotIn("session.mutate", [frame.get("method") for _, frame in actions])

    def test_invalid_membership_never_falls_back_to_a_partial_edit(self) -> None:
        for params in ({"session_id": "s1"}, {"session_id": "", "project_id": "p_a"},
                       {"session_id": "s1", "project_id": " ", "cwd": "/x"},
                       {"session_id": "s1", "project_id": "", "cwd": "/x"},
                       {"session_id": "s1", "project_id": "p_a", "cwd": 5}):
            with self.subTest(params=params):
                self.assertTrue(call_problem("session.project", params))
                actions = self.adapter().from_client(_call(9, "session.project", params))
                self.assertIn("error", actions[-1][1])

    def test_no_workspace_after_an_unconfirmed_membership(self) -> None:
        adapter = self.adapter()
        mutate = self.own_call(self.sent(adapter, {"session_id": "s1", "project_id": "p_a", "cwd": "/x"}),
                               "session.mutate")
        actions = adapter.from_owner(_answer(mutate["id"], {}))
        self.assertIn("error", actions[-1][1])

    def test_move_folder_mid_turn_changes_nothing(self) -> None:
        adapter = self.adapter()
        actions = self.sent(adapter, {"session_id": "s1", "project_id": "p_a", "cwd": "/w/alpha"}, running=True)
        self.assertIn("nothing changed", actions[-1][1]["error"]["message"])
        self.assertNotIn("session.mutate", [frame.get("method") for _, frame in actions])


if __name__ == "__main__":
    unittest.main()
