"""Tests for Lane D: bounded read-only ticket drilldown, triage capture without dispatch, guarded shaping, and cancellations."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shlex
import shutil
import sqlite3
import subprocess
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

from omh.tui.kanban_actions import KanbanClient, Ticket, TicketRef
from omh.tui.kanban_guards import (
    CapabilityProbe,
    GuardedHermesClient,
    PreconditionPin,
    build_stock_capability_probe,
    parse_json_stdout,
)
from omh.tui.kanban_query import BoardInfo
from omh.tui.kanban_ticket import (
    ATTACH_ACTION,
    DRILLDOWN_ACTION,
    EDIT_ACTION,
    LINK_ACTION,
    MAX_COMMENT_CHARS,
    MAX_CONTEXT_CHARS,
    REASONING_UNSUPPORTED,
    RESTORE_UNSUPPORTED,
    TicketAttachmentsSubpage,
    TicketDrilldownSubpage,
    TicketEditSubpage,
    TicketEvidenceReader,
    TicketLinksSubpage,
    TicketMutator,
    TriageCaptureSubpage,
    create_ticket_integration,
    ticket_action_options,
)
from omh.tui.kanban_view import KanbanView
from omh.tui.keys import CHAR, ENTER, ESCAPE, LEFT, RIGHT, TAB, Key
from fixtures.kanban_full.build_fixture import SCHEMA_SQL
from test_tui_kanban_actions import key, make_app, type_text
from _assertions import assert_attributes
from _kanban_stock import isolated_stock_command, isolated_stock_env

import _run_temp  # noqa: F401  (private temp directory for this run)


class TicketEvidenceAndShapingTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = Path(tempfile.mkdtemp(prefix="omh-kanban-ticket-"))
        self.root = self._tmp / "hermes_home"
        self.board_dir = self.root / "kanban" / "boards" / "demo"
        self.board_dir.mkdir(parents=True)
        (self.board_dir / "board.json").write_text(
            json.dumps(
                {
                    "slug": "demo",
                    "archived": False,
                    "dispatch_enabled": True,
                    "default_assignee": "worker1",
                }
            ),
            encoding="utf-8",
        )
        self.db_path = self.board_dir / "kanban.db"
        conn = sqlite3.connect(self.db_path)
        try:
            conn.executescript(SCHEMA_SQL)
            conn.execute(
                "INSERT INTO tasks (id, title, body, assignee, status, priority, created_at) "
                "VALUES ('t_1111aaaa', 'Parent task', 'Parent body', 'worker1', 'done', 2, 1000)"
            )
            conn.execute(
                "INSERT INTO tasks (id, title, body, assignee, status, priority, created_at, result) "
                "VALUES ('t_2222bbbb', 'Main ticket', 'Ticket body line 1\nTicket body line 2', 'worker1', 'ready', 5, 2000, NULL)"
            )
            conn.execute(
                "INSERT INTO tasks (id, title, body, assignee, status, priority, created_at) "
                "VALUES ('t_3333cccc', 'Child task', 'Child body', '', 'todo', 1, 3000)"
            )
            conn.execute("INSERT INTO task_links (parent_id, child_id) VALUES ('t_1111aaaa', 't_2222bbbb')")
            conn.execute("INSERT INTO task_links (parent_id, child_id) VALUES ('t_2222bbbb', 't_3333cccc')")
            for i in range(1, 7):
                body = ("x" * (MAX_COMMENT_CHARS + 50)) if i == 6 else f"Comment {i}"
                conn.execute(
                    "INSERT INTO task_comments (task_id, author, body, created_at) VALUES (?, ?, ?, ?)",
                    ("t_2222bbbb", f"user{i}", body, 2000 + i),
                )
            for i in range(1, 5):
                conn.execute(
                    "INSERT INTO task_runs (task_id, profile, status, outcome, started_at, ended_at, summary) "
                    "VALUES (?, 'worker1', 'completed', 'done', ?, ?, ?)",
                    ("t_2222bbbb", 2100 + i, 2110 + i, f"Run summary {i}"),
                )
            for i in range(1, 5):
                conn.execute(
                    "INSERT INTO task_attachments (task_id, filename, stored_path, content_type, size, uploaded_by, created_at) "
                    "VALUES (?, ?, ?, 'text/plain', ?, 'operator', ?)",
                    ("t_2222bbbb", f"file{i}.txt", f"/tmp/file{i}.txt", 100 * i, 2200 + i),
                )
            conn.commit()
        finally:
            conn.close()
        logs_dir = self.board_dir / "logs"
        logs_dir.mkdir(parents=True)
        log_lines = [f"log line {i}" for i in range(120)]
        (logs_dir / "t_2222bbbb.log").write_text("\n".join(log_lines) + "\n", encoding="utf-8")

    def tearDown(self) -> None:
        shutil.rmtree(self._tmp, ignore_errors=True)

    def test_plugin_log_preserves_json_with_unicode_line_separators(self) -> None:
        ticket = {"title": "first\u2028second\u2029third"}
        raw = "[plugin] ready\r\n" + json.dumps(ticket, ensure_ascii=False, indent=2)
        self.assertEqual(parse_json_stdout(raw), ticket)

    def test_bounded_read_only_drilldown_and_subpage_navigation(self) -> None:
        env = {"HERMES_KANBAN_HOME": str(self.root)}
        reader = TicketEvidenceReader(env, root=self.root)
        ref = TicketRef("demo", "t_2222bbbb")
        before_stat = self.db_path.stat().st_mtime_ns
        before_bytes = self.db_path.read_bytes()

        ev = reader.read_evidence(
            ref,
            comments_limit=3,
            links_limit=5,
            runs_limit=2,
            attachments_limit=2,
            log_tail_bytes=512,
            log_max_lines=10,
            include_diagnostics=False,
        )
        self.assertEqual(ev.comments.total, 6)
        self.assertEqual(len(ev.comments.items), 3)
        self.assertTrue(ev.comments.has_more)
        self.assertTrue(ev.comments.items[0].truncated)
        self.assertLessEqual(len(ev.comments.items[0].body), MAX_COMMENT_CHARS)

        self.assertEqual(ev.parents.total, 1)
        self.assertEqual(ev.parents.items[0].task_id, "t_1111aaaa")
        self.assertEqual(ev.children.total, 1)
        self.assertEqual(ev.children.items[0].task_id, "t_3333cccc")

        self.assertEqual(ev.runs.total, 4)
        self.assertEqual(len(ev.runs.items), 2)
        self.assertTrue(ev.runs.has_more)

        self.assertTrue(ev.log_tail.available)
        self.assertTrue(ev.log_tail.truncated)
        self.assertLessEqual(len(ev.log_tail.text.splitlines()), 10)

        self.assertEqual(ev.attachments.total, 4)
        self.assertEqual(len(ev.attachments.items), 2)
        self.assertTrue(ev.attachments.has_more)
        self.assertLessEqual(len(ev.context.text), MAX_CONTEXT_CHARS)

        app, _ = make_app()
        sub = TicketDrilldownSubpage(ev)
        self.assertEqual(sub.active_tab, "overview")
        for key_name, expected_tab in (
            (TAB, "comments"),
            (RIGHT, "links"),
            (RIGHT, "runs"),
            (RIGHT, "context"),
            (RIGHT, "diagnostics"),
            (RIGHT, "attachments"),
            (LEFT, "diagnostics"),
        ):
            self.assertTrue(sub.handle_key(Key(key_name), 20))
            self.assertEqual(sub.active_tab, expected_tab)
            rendered = sub.render_lines(80, 12, app.theme)
            self.assertTrue(rendered)
        self.assertTrue(sub.handle_key(Key(CHAR, "2"), 20))
        self.assertEqual(sub.active_tab, "comments")
        self.assertFalse(sub.handle_key(Key(ESCAPE), 20))
        self.assertEqual(self.db_path.read_bytes(), before_bytes)
        self.assertEqual(self.db_path.stat().st_mtime_ns, before_stat)

    def test_diagnostics_only_accept_the_pinned_ticket_and_never_fall_back(self) -> None:
        env = {"HERMES_KANBAN_HOME": str(self.root)}
        guarded = GuardedHermesClient(env, kanban_home=str(self.root), hermes_cmd=["hermes-fake"])
        reader = TicketEvidenceReader(env, root=self.root, guarded_client=guarded)
        ref = TicketRef("demo", "t_2222bbbb")
        with patch.object(guarded, "_run_raw") as run:
            result = reader._read_diagnostics(ref, limit=1)
        run.assert_not_called()
        assert_attributes(self, result, total=0, items=())
        self.assertIn("not invoked during read-only browsing", result.unavailable_reason)
        self.assertIn(f"hermes kanban --board demo diagnostics --task {ref.id}", result.unavailable_reason)

    def test_queue_preview_separated_from_triage_capture_and_cancel_writes_nothing(self) -> None:
        env = {"HERMES_KANBAN_HOME": str(self.root)}
        guarded = GuardedHermesClient(env, kanban_home=str(self.root), hermes_cmd=["hermes-fake"])
        mutator = TicketMutator(guarded, environ=env, root=self.root)
        board_info = BoardInfo(
            slug="demo",
            path=self.board_dir,
            is_current=True,
            is_archived=False,
            dispatch_enabled=True,
            default_assignee="worker1",
        )

        # Queue preview is read-only and separate from triage capture.
        with patch.object(guarded, "_run_raw") as run_mock:
            triage_prev = mutator.preview_queue_admission(
                "demo", title="Investigate", triage=True, board_info=board_info
            )
            queue_prev = mutator.preview_queue_admission(
                "demo", title="Investigate", triage=False, board_info=board_info
            )
        run_mock.assert_not_called()
        self.assertEqual(triage_prev.would_status, "triage")
        self.assertFalse(triage_prev.would_dispatch)
        self.assertEqual(triage_prev.effective_assignee, "")
        self.assertEqual(queue_prev.would_status, "ready")
        assert_attributes(self, queue_prev, effective_assignee="", owner_source="hermes_default")
        self.assertFalse(queue_prev.would_dispatch)
        self.assertIsNone(queue_prev.dispatch_enabled)
        self.assertIn("Hermes default", queue_prev.summary)

        # Triage capture form: Ctrl+P toggles queue preview from any field and hints mention it; Esc cancels without CLI.
        app, _ = make_app()
        form = TriageCaptureSubpage("demo", board_info, mutator)
        self.assertIn("Ctrl+P", " ".join(form.hints()))
        self.assertFalse(form.preview_open)
        form.handle_key(Key(CHAR, "p", ctrl=True), 20)
        self.assertTrue(form.preview_open)
        form.handle_key(Key(CHAR, "p", ctrl=True), 20)
        self.assertFalse(form.preview_open)
        for ch in "New triage item":
            form.handle_key(Key(CHAR, ch), 20)
        with patch.object(guarded, "_run_raw") as run_mock:
            self.assertTrue(form.handle_key(Key(ENTER), 20))
            self.assertTrue(form.confirming)
            self.assertTrue(form.handle_key(Key(ESCAPE), 20))
            self.assertFalse(form.confirming)
            self.assertFalse(form.handle_key(Key(ESCAPE), 20))
        run_mock.assert_not_called()
        self.assertIsNone(form.last_result)

        # Triage capture sends --triage and never --assignee even with default_assignee=worker1.
        captured_cmds: list[tuple[str, ...]] = []

        def fake_create(*args: str):
            captured_cmds.append(args)
            return subprocess.CompletedProcess(
                ["hermes", "kanban", *args],
                0,
                stdout=json.dumps({"id": "t_9999dddd", "status": "triage", "assignee": None}),
                stderr="",
            )

        with (
            patch.object(guarded, "probe_capabilities", return_value=CapabilityProbe(supported=True)),
            patch.object(guarded, "_run_raw", side_effect=fake_create),
        ):
            res = mutator.capture_triage("demo", "New triage item", priority=3, board_info=board_info)
        self.assertTrue(res.ok)
        assert_attributes(self, res, status="triage", assignee="")
        self.assertIn("--triage", captured_cmds[0])
        self.assertNotIn("--assignee", captured_cmds[0])

    def test_explicit_unsupported_host_and_form_cancellations(self) -> None:
        env = {"HERMES_KANBAN_HOME": str(self.root)}
        guarded = GuardedHermesClient(env, kanban_home=str(self.root), hermes_cmd=["hermes-old"])
        mutator = TicketMutator(guarded, environ=env, root=self.root)

        ev = TicketEvidenceReader(env, root=self.root).read_evidence(
            TicketRef("demo", "t_2222bbbb"), for_write=True, include_diagnostics=False
        )
        with patch(
            "omh.tui.kanban_guards.subprocess.run",
            side_effect=FileNotFoundError("hermes-old not found"),
        ):
            cap_refused = mutator.capture_triage("demo", "Blocked on missing host")
            receipt = mutator.edit_ticket(
                "demo", "t_2222bbbb", title="Updated", pin=ev.pin
            )
        self.assertFalse(cap_refused.ok)
        self.assertEqual(cap_refused.outcome, "unsupported")
        self.assertEqual(receipt.outcome, "unsupported")
        self.assertFalse(receipt.db_committed)

        unsupported_probe = CapabilityProbe(supported=False, reason="Hermes CLI unavailable")
        ticket = Ticket(TicketRef("demo", "t_2222bbbb"), "Main ticket", "ready")
        opts = {opt.action: opt for opt in ticket_action_options(ticket, probe=unsupported_probe)}
        self.assertTrue(opts[DRILLDOWN_ACTION].enabled)
        self.assertFalse(opts[EDIT_ACTION].enabled)
        self.assertFalse(opts[LINK_ACTION].enabled)
        self.assertFalse(opts[ATTACH_ACTION].enabled)

        # Supported host with explicit unsupported operations (reasoning effort, restore archived).
        supported_probe = build_stock_capability_probe()
        arch_ticket = Ticket(TicketRef("demo", "t_2222bbbb"), "Main ticket", "archived")
        arch_opts = {opt.action: opt for opt in ticket_action_options(arch_ticket, probe=supported_probe)}
        self.assertTrue(arch_opts[EDIT_ACTION].enabled)
        self.assertFalse(arch_opts[REASONING_UNSUPPORTED].enabled)
        self.assertIn("reasoning effort", arch_opts[REASONING_UNSUPPORTED].disabled_reason)
        self.assertFalse(arch_opts[RESTORE_UNSUPPORTED].enabled)
        self.assertIn("archived ticket", arch_opts[RESTORE_UNSUPPORTED].disabled_reason)

        # Edit, links, attachments subpages cancel on Esc without calling mutator.
        ev = TicketEvidenceReader(env, root=self.root).read_evidence(
            TicketRef("demo", "t_2222bbbb"), include_diagnostics=False
        )
        with patch.object(guarded, "execute_guarded") as exec_mock:
            edit_sub = TicketEditSubpage(ev, mutator)
            edit_sub.handle_key(Key(ENTER), 20)
            self.assertTrue(edit_sub.confirming)
            edit_sub.handle_key(Key(ESCAPE), 20)
            self.assertFalse(edit_sub.confirming)

            link_sub = TicketLinksSubpage(ev, mutator)
            link_sub.handle_key(Key(CHAR, "u"), 20)
            self.assertEqual(link_sub.confirming, "unlink")
            link_sub.handle_key(Key(ESCAPE), 20)
            self.assertIsNone(link_sub.confirming)

            att_sub = TicketAttachmentsSubpage(ev, mutator)
            att_sub.handle_key(Key(CHAR, "d"), 20)
            self.assertEqual(att_sub.confirming, "remove")
            att_sub.handle_key(Key(ESCAPE), 20)
            self.assertIsNone(att_sub.confirming)
        exec_mock.assert_not_called()

        # Attachment removal refuses if attachment does not belong to pinned ticket or is missing.
        with patch.object(guarded, "_run_raw") as run_mock:
            missing_att = mutator.remove_attachment(
                "demo", "t_2222bbbb", 999999, pin=PreconditionPin(expected_status="ready", expected_revision=1)
            )
            wrong_owner = mutator.remove_attachment(
                "demo", "t_3333cccc", 1, pin=PreconditionPin(expected_status="todo", expected_revision=1)
            )
        run_mock.assert_not_called()
        self.assertFalse(missing_att.ok)
        self.assertEqual(missing_att.conflict_code, "attachment_not_found")
        self.assertFalse(wrong_owner.ok)
        self.assertEqual(wrong_owner.conflict_code, "attachment_ownership_mismatch")

    def test_callable_integration_api_plugs_into_kanban_view(self) -> None:
        # Real diagnostics have their own native integration test. Keep this
        # cancellation seam independent of any installed Hermes CLI.
        env = {"HERMES_KANBAN_HOME": str(self.root), "PATH": ""}
        integration = create_ticket_integration(env, root=self.root)
        client = KanbanClient(env)
        wake = Event()
        view = KanbanView(
            client,
            wake.set,
            [Ticket(TicketRef("demo", "t_2222bbbb"), "Main ticket", "ready")],
            board="demo",
            action_provider=integration.action_provider,
            detail_loader=integration.load_detail,
            on_create=integration.on_create,
        )
        app, _ = make_app()
        detail_lines = integration.load_detail(view.tickets[0])(80, app.theme)
        self.assertTrue(any("t_2222bbbb" in "".join(s.text for s in ln) for ln in detail_lines))
        integration.on_create(view)
        self.assertEqual(view.page, "subpage")
        self.assertEqual(view._subpage.name, "triage_capture")
        view.close_subpage()
        ref = TicketRef("demo", "t_2222bbbb")
        view.selected = view.tickets[0]
        view.page = "actions"
        started, release = Event(), Event()
        read_evidence = integration.reader.read_evidence

        def read(*args, **kwargs):
            started.set()
            if not release.wait(2):
                raise AssertionError("Evidence read did not finish in the background")
            return read_evidence(*args, **kwargs)

        with patch.object(integration.reader, "read_evidence", side_effect=read):
            try:
                self.assertTrue(integration.open_action(view, ref, "drilldown"))
                self.assertTrue(started.wait(2))
                self.assertEqual(view.pending, "subpage")
                view.handle_key(Key(ESCAPE), 20)
                self.assertEqual(view.page, "actions")
            finally:
                release.set()
            self.assertTrue(wake.wait(2))
            self.assertFalse(view.take())
        wake.clear()
        self.assertTrue(integration.open_action(view, ref, "drilldown"))
        self.assertTrue(wake.wait(2))
        self.assertTrue(view.take())
        self.assertEqual(view._subpage.name, "ticket_drilldown")
        view.handle_key(Key(ESCAPE), 20)
        self.assertEqual(view.page, "actions")


class StockTicketIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        cmd_info = isolated_stock_command()
        if cmd_info is None:
            self.skipTest("Isolated stock Hermes checkout not present")
        self.stock_cmd, self.stock_overrides = cmd_info

    def _cli(self, kanban_home: str, *args: str) -> str:
        proc = subprocess.run(
            [*self.stock_cmd, "kanban", *args],
            env=isolated_stock_env(kanban_home, self.stock_overrides),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        return proc.stdout

    def test_diagnostics_hint_does_not_create_or_migrate_a_board(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self._cli(tmp, "boards", "create", "demo", "--switch")
            tid = parse_json_stdout(self._cli(tmp, "--board", "demo", "create", "Check date", "--json"))["id"]
            self._cli(tmp, "--board", "demo", "block", tid, "Need a date", "--kind", "needs_input")
            root = Path(tmp)
            board = root / "kanban" / "boards" / "demo"
            db = board / "kanban.db"
            current = root / "kanban" / "current"
            before = db.read_bytes(), db.stat().st_mtime_ns, current.read_bytes()
            env = isolated_stock_env(tmp, self.stock_overrides)
            guarded = GuardedHermesClient(env, kanban_home=tmp, hermes_cmd=list(self.stock_cmd))
            reader = TicketEvidenceReader(env, root=root, guarded_client=guarded)
            ev = reader.read_evidence(TicketRef("demo", tid))
            self.assertIn("not invoked during read-only browsing", ev.diagnostics.unavailable_reason)
            self.assertIn(f"hermes kanban --board demo diagnostics --task {tid}", ev.diagnostics.unavailable_reason)
            self.assertEqual((db.read_bytes(), db.stat().st_mtime_ns, current.read_bytes()), before)

            missing = root / "kanban.db"
            self.assertFalse(missing.exists())
            ev_missing = reader._read_diagnostics(TicketRef("default", tid))
            self.assertIn("not invoked during read-only browsing", ev_missing.unavailable_reason)
            self.assertFalse(missing.exists())

    def test_workspace_reply_unblocks_through_stock_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self._cli(tmp, "boards", "create", "demo", "--switch")
            tid = parse_json_stdout(self._cli(tmp, "--board", "demo", "create", "Confirm date", "--json"))["id"]
            self._cli(tmp, "--board", "demo", "block", tid, "Need a date", "--kind", "needs_input")
            wrapper = Path(tmp) / "hermes"
            cmd_line = shlex.join(self.stock_cmd)
            wrapper.write_text(f'#!/bin/sh\nexec {cmd_line} "$@"\n', encoding="utf-8")
            wrapper.chmod(0o700)
            env = isolated_stock_env(tmp, self.stock_overrides)
            env["PATH"] = os.pathsep.join((tmp, os.defpath))
            app, _ = make_app(environ=env)
            wake = Event()
            app._wake_loop = wake.set
            type_text(app, "Original chat draft")
            app._kanban("needs")
            view = app.kanban_focus
            assert view is not None

            def settle() -> None:
                self.assertTrue(wake.wait(30), "Kanban operation did not finish")
                wake.clear()
                self.assertTrue(view.take())

            settle()
            key(app, CHAR, "a")
            settle()
            self.assertEqual(view._action_options()[0].action.key, "unblock")
            key(app, ENTER)
            self.assertEqual(view.page, "form")
            type_text(app, "December 12")
            key(app, ENTER)
            self.assertTrue(view.confirming_action)
            key(app, CHAR, "y")
            settle()
            self.assertFalse(view.problem, view.problem)
            self.assertEqual(view.message, "Reply posted & unblocked · now ready")
            self.assertEqual(app.composer.text, "Original chat draft")
            after = parse_json_stdout(self._cli(tmp, "--board", "demo", "show", tid, "--json"))
            self.assertEqual(after["task"]["status"], "ready")
            self.assertIn("December 12", [c["body"].removeprefix("UNBLOCK: ") for c in after["comments"]])

    def test_triage_capture_edit_link_attach_against_stock_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self._cli(tmp, "boards", "create", "demo", "--switch")
            board_json = Path(tmp) / "kanban" / "boards" / "demo" / "board.json"
            data = json.loads(board_json.read_text(encoding="utf-8"))
            data["default_assignee"] = "worker1"
            data["dispatch_enabled"] = True
            board_json.write_text(json.dumps(data), encoding="utf-8")

            env = isolated_stock_env(tmp, self.stock_overrides)
            guarded = GuardedHermesClient(env, kanban_home=tmp, hermes_cmd=list(self.stock_cmd))
            integration = create_ticket_integration(env, root=Path(tmp), guarded_client=guarded)

            # Triage capture lands in triage with no assignee even though board has default_assignee=worker1.
            cap = integration.mutator.capture_triage("demo", "Stock triage task", body="Initial body", priority=2)
            self.assertTrue(cap.ok, cap.message)
            assert_attributes(self, cap, status="triage", assignee="")
            tid = cap.task_id
            assert tid is not None

            # Create a parent task, then inspect evidence & edit priority/title, link, attach, and verify attach-rm ownership.
            parent_id = parse_json_stdout(
                self._cli(tmp, "--board", "demo", "create", "Parent task", "--json")
            )["id"]
            ev = integration.reader.read_evidence(TicketRef("demo", tid), for_write=True)
            edit_rec = integration.mutator.edit_ticket(
                "demo", tid, title="Updated triage title", priority=7, pin=ev.pin
            )
            self.assertTrue(edit_rec.ok, edit_rec.message)

            ev2 = integration.reader.read_evidence(TicketRef("demo", tid), for_write=True)
            link_rec = integration.mutator.link_dependency("demo", parent_id, tid, pin=ev2.pin)
            self.assertTrue(link_rec.ok, link_rec.message)

            sample_file = Path(tmp) / "evidence.txt"
            sample_file.write_text("evidence payload\n", encoding="utf-8")
            ev3 = integration.reader.read_evidence(TicketRef("demo", tid), for_write=True)
            att_rec = integration.mutator.attach_file("demo", tid, sample_file, pin=ev3.pin)
            self.assertTrue(att_rec.ok, att_rec.message)

            ev4 = integration.reader.read_evidence(TicketRef("demo", tid), for_write=True)
            self.assertEqual(ev4.snapshot.title, "Updated triage title")
            self.assertEqual(ev4.snapshot.priority, 7)
            self.assertEqual([p.task_id for p in ev4.parents.items], [parent_id])
            self.assertEqual(len(ev4.attachments.items), 1)
            self.assertEqual(ev4.attachments.items[0].filename, "evidence.txt")
            att_id = ev4.attachments.items[0].id

            # Refuses removing tid's attachment when pinned to parent_id.
            parent_ev = integration.reader.read_evidence(TicketRef("demo", parent_id), for_write=True)
            wrong_rm = integration.mutator.remove_attachment("demo", parent_id, att_id, pin=parent_ev.pin)
            self.assertFalse(wrong_rm.ok)
            self.assertEqual(wrong_rm.conflict_code, "attachment_ownership_mismatch")

            # Removing tid's own attachment succeeds.
            ok_rm = integration.mutator.remove_attachment("demo", tid, att_id, pin=ev4.pin)
            self.assertTrue(ok_rm.ok, ok_rm.message)

            # Stale pin is rejected without mutating.
            stale_rec = integration.mutator.set_priority("demo", tid, 99, pin=ev.pin)
            self.assertFalse(stale_rec.ok)
            self.assertEqual(stale_rec.outcome, "conflict")


if __name__ == "__main__":
    unittest.main()
