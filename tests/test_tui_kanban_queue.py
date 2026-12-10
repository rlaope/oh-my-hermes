"""Tests for native OMH TUI Queue for Hermes preview, confirmation, and guarded apply."""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from omh.tui.kanban_actions import KanbanClient, Ticket, TicketRef
from omh.tui.kanban_guards import (
    CONTRACT_VERSION,
    EXPECTED_SCHEMA_VERSION,
    CapabilityProbe,
    GuardedHermesClient,
    OperationCapability,
)
from omh.tui.kanban_query import BoardInfo
from omh.tui.kanban_ticket import (
    QueueAdmissionPreview,
    TicketEvidenceReader,
    TicketIntegration,
    TicketMutator,
    TriageCaptureSubpage,
)
from omh.tui.kanban_view import KanbanView
from omh.tui.keys import CHAR, ENTER, ESCAPE, Key


_CANDIDATE_SOURCE = os.environ.get("OMH_TEST_HERMES_CANDIDATE")
CANDIDATE_REPO = Path(_CANDIDATE_SOURCE) if _CANDIDATE_SOURCE else None
CANDIDATE_PYTHON = CANDIDATE_REPO / ".venv" / "bin" / "python" if CANDIDATE_REPO else None


def _caps_payload(*, include_queue: bool = True) -> dict[str, object]:
    ops: dict[str, dict[str, object]] = {
        op: {"supported": True, "guarded": True}
        for op in (
            "comment",
            "show",
            "create",
            "edit",
            "move",
            "assign",
            "link",
            "unlink",
            "attach",
            "unblock",
            "send-back",
            "triage-capture",
        )
    }
    if include_queue:
        ops["queue-admission"] = {
            "supported": True,
            "guarded": True,
            "expected_status_flag": "--expected-status",
        }
    return {
        "contract": CONTRACT_VERSION,
        "schema_version": EXPECTED_SCHEMA_VERSION,
        "operations": ops,
    }


def _queue_receipt(
    *,
    board: str = "demo",
    action: str = "create",
    ok: bool = True,
    outcome: str = "dry_run",
    admission: str = "queue",
    dry_run: bool = True,
    idempotency_key: str = "k1",
    predicted_status: str = "ready",
    task_id: str | None = None,
    conflict_code: str | None = None,
    policy_digest: str = "v1:abcdef0123456789abcdef01",
    effective_owner: str = "worker1",
    owner_source: str = "board_default",
    dispatch_in_gateway: bool = True,
    gateway_running: bool | None = True,
    admission_allowed: bool = True,
    db_committed: bool = False,
    message: str = "Preview ok",
) -> dict[str, object]:
    return {
        "contract": CONTRACT_VERSION,
        "schema_version": EXPECTED_SCHEMA_VERSION,
        "ok": ok,
        "outcome": outcome,
        "action": action,
        "board": board,
        "task_id": task_id,
        "conflict_code": conflict_code,
        "message": message,
        "after": {"task_id": task_id, "status": predicted_status, "assignee": effective_owner} if ok and not dry_run else None,
        "side_effects": {"db_committed": db_committed},
        "extra": {
            "admission": admission,
            "dry_run": dry_run,
            "idempotency_key": idempotency_key,
            "idempotent_replay": outcome == "idempotent_replay",
            "predicted_status": predicted_status,
            "expected_status": predicted_status if not dry_run else None,
            "guard_scope": "board_policy_and_parents",
            "parent_states": [],
            "policy": {
                "admission_allowed": admission_allowed,
                "policy_status": "dispatchable" if admission_allowed else "blocked",
                "policy_digest": policy_digest,
                "effective_owner": effective_owner,
                "owner_source": owner_source,
                "owner_claimable": True,
                "dispatch_in_gateway": dispatch_in_gateway,
                "gateway_running": gateway_running,
                "gateway_message": "gateway running" if gateway_running else "no gateway",
            },
        },
    }


class _StubClient(KanbanClient):
    def __init__(self, board: str = "demo") -> None:
        super().__init__({})
        self._board = board

    def board(self) -> str:
        return self._board

    def list(self, board: str | None = None) -> list[Ticket]:
        return []


class QueueForHermesFlowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.env = {"HERMES_KANBAN_HOME": str(self.root)}
        self.guarded = GuardedHermesClient(self.env, kanban_home=str(self.root), hermes_cmd=["hermes-fake"])
        self.mutator = TicketMutator(self.guarded, environ=self.env, root=self.root)
        self.board_info = BoardInfo(
            slug="demo",
            path=self.root / "kanban" / "boards" / "demo",
            is_current=True,
            is_archived=False,
            dispatch_enabled=True,
            default_assignee="worker1",
        )

    def test_preview_and_apply_cli_flags_and_dispatch_wording(self) -> None:
        calls: list[tuple[str, ...]] = []

        def fake_raw(*args: str) -> subprocess.CompletedProcess[str]:
            calls.append(args)
            if args == ("capabilities", "--json"):
                return subprocess.CompletedProcess(["hermes", *args], 0, stdout=json.dumps(_caps_payload()), stderr="")
            idem = args[args.index("--idempotency-key") + 1]
            if "--dry-run" in args:
                payload = _queue_receipt(idempotency_key=idem, dry_run=True, outcome="dry_run")
                return subprocess.CompletedProcess(["hermes", *args], 0, stdout=json.dumps(payload), stderr="")
            payload = _queue_receipt(
                idempotency_key=idem,
                dry_run=False,
                outcome="applied",
                task_id="t_1111aaaa",
                db_committed=True,
                message="Created t_1111aaaa",
            )
            return subprocess.CompletedProcess(["hermes", *args], 0, stdout=json.dumps(payload), stderr="")

        with patch.object(self.guarded, "_run_raw", side_effect=fake_raw):
            preview = self.mutator.preview_queue_for_hermes(
                "demo", "Ship feature", body="details", priority=2, idempotency_key="req-123"
            )
            self.assertTrue(preview.ok)
            self.assertEqual(preview.outcome, "dry_run")
            self.assertEqual(preview.would_status, "ready")
            self.assertEqual(preview.effective_assignee, "worker1")
            self.assertEqual(preview.policy_digest, "v1:abcdef0123456789abcdef01")
            self.assertIn("does not guarantee a worker launches", preview.dispatch_eligibility_note)

            res = self.mutator.queue_for_hermes(
                "demo", "Ship feature", body="details", priority=2, preview=preview
            )
            self.assertTrue(res.ok)
            self.assertEqual(res.outcome, "applied")
            self.assertEqual(res.task_id, "t_1111aaaa")
            self.assertTrue(res.db_committed)
            self.assertIn("no worker launched by OMH", res.message)

        dry_cmd = calls[1]
        self.assertIn("--admission", dry_cmd)
        self.assertIn("queue", dry_cmd)
        self.assertIn("--dry-run", dry_cmd)
        self.assertIn("--idempotency-key", dry_cmd)
        self.assertIn("req-123", dry_cmd)

        live_cmd = calls[2]
        self.assertNotIn("--dry-run", live_cmd)
        self.assertIn("--expected-policy-digest", live_cmd)
        self.assertIn("v1:abcdef0123456789abcdef01", live_cmd)
        self.assertIn("--expected-status", live_cmd)
        self.assertIn("ready", live_cmd)
        self.assertEqual(live_cmd[-2:], ("--", "Ship feature"))

    def test_fail_closed_rejections_and_no_silent_retry(self) -> None:
        # Fenced worker host
        fenced_mutator = TicketMutator(
            self.guarded, environ={**self.env, "HERMES_KANBAN_TASK": "t_active"}, root=self.root
        )
        fenced_prev = fenced_mutator.preview_queue_for_hermes("demo", "Blocked")
        self.assertFalse(fenced_prev.ok)
        self.assertEqual(fenced_prev.outcome, "unsupported")
        self.assertEqual(fenced_prev.conflict_code, "fenced_worker")

        # Unsupported host (no queue-admission capability)
        with patch.object(
            self.guarded,
            "probe_capabilities",
            return_value=CapabilityProbe(
                supported=True,
                operations={"create": OperationCapability(action="create", guarded=True)},
            ),
        ):
            unsup = self.mutator.preview_queue_for_hermes("demo", "Old host")
            self.assertFalse(unsup.ok)
            self.assertEqual(unsup.outcome, "unsupported")

        # Receipt mismatches (wrong board, wrong action, wrong mode, wrong request id, malformed)
        bad_cases = [
            ("wrong_board", json.dumps(_queue_receipt(board="other", idempotency_key="k1"))),
            ("wrong_action", json.dumps(_queue_receipt(action="move", idempotency_key="k1"))),
            ("wrong_mode", json.dumps(_queue_receipt(admission="triage", idempotency_key="k1"))),
            ("wrong_dry_run", json.dumps(_queue_receipt(dry_run=False, idempotency_key="k1"))),
            ("wrong_req_id", json.dumps(_queue_receipt(idempotency_key="other-key"))),
            ("malformed_json", "{not-json"),
        ]
        for label, stdout_text in bad_cases:
            with self.subTest(case=label):
                with (
                    patch.object(
                        self.guarded,
                        "probe_capabilities",
                        return_value=CapabilityProbe(
                            supported=True,
                            operations={"queue-admission": OperationCapability(action="queue-admission", guarded=True)},
                        ),
                    ),
                    patch.object(
                        self.guarded,
                        "_run_raw",
                        return_value=subprocess.CompletedProcess(["hermes"], 0, stdout=stdout_text, stderr=""),
                    ),
                ):
                    prev = self.mutator.preview_queue_for_hermes("demo", "Test", idempotency_key="k1")
                    self.assertFalse(prev.ok)
                    self.assertEqual(prev.outcome, "unknown")

        # Timeout on live apply -> outcome="unknown", no retry, UI locks submission
        good_prev = QueueAdmissionPreview(
            board="demo",
            mode="queue",
            would_status="ready",
            effective_assignee="worker1",
            dispatch_enabled=True,
            would_dispatch=True,
            summary="ok",
            ok=True,
            outcome="dry_run",
            policy_digest="v1:1234",
            idempotency_key="k-timeout",
        )
        call_count = 0

        def timeout_raw(*_args: str) -> subprocess.CompletedProcess[str]:
            nonlocal call_count
            call_count += 1
            raise subprocess.TimeoutExpired(["hermes"], 15)

        with (
            patch.object(
                self.guarded,
                "probe_capabilities",
                return_value=CapabilityProbe(
                    supported=True,
                    operations={"queue-admission": OperationCapability(action="queue-admission", guarded=True)},
                ),
            ),
            patch.object(self.guarded, "_run_raw", side_effect=timeout_raw),
        ):
            form = TriageCaptureSubpage("demo", self.board_info, self.mutator)
            for ch in "Timeout task":
                form.handle_key(Key(CHAR, ch), 20)
            form.queue_preview = good_prev
            form.queue_confirming = True
            form.handle_key(Key(CHAR, "y"), 20)
            self.assertEqual(call_count, 1)
            self.assertIsNotNone(form.last_result)
            assert form.last_result is not None
            self.assertEqual(form.last_result.outcome, "unknown")
            self.assertTrue(form._submit_locked)

    def test_tui_default_cancel_preserves_draft_and_ctrl_q_background_flow(self) -> None:
        view = KanbanView(
            _StubClient("demo"),
            tickets=[Ticket(TicketRef("demo", "t_00001111"), "Existing", "ready")],
            board="demo",
            wake=lambda: None,
        )
        reader = TicketEvidenceReader(self.env, root=self.root, guarded_client=self.guarded)
        integration = TicketIntegration(reader=reader, mutator=self.mutator)
        integration.on_create(view)
        self.assertEqual(view.page, "subpage")
        form = view._subpage
        self.assertIsInstance(form, TriageCaptureSubpage)
        assert isinstance(form, TriageCaptureSubpage)

        # Ctrl+P still works for triage preview, Ctrl+Q is advertised
        self.assertIn("Ctrl+P", " ".join(form.hints()))
        self.assertIn("Ctrl+Q", " ".join(form.hints()))
        for ch in "Queued draft":
            view.handle_key(Key(CHAR, ch), 24)

        preview_gate = threading.Event()

        def fake_raw(*args: str) -> subprocess.CompletedProcess[str]:
            if args == ("capabilities", "--json"):
                return subprocess.CompletedProcess(["hermes", *args], 0, stdout=json.dumps(_caps_payload()), stderr="")
            idem = args[args.index("--idempotency-key") + 1]
            if "--dry-run" in args:
                preview_gate.wait(timeout=2)
                return subprocess.CompletedProcess(
                    ["hermes", *args], 0, stdout=json.dumps(_queue_receipt(idempotency_key=idem, dry_run=True)), stderr=""
                )
            return subprocess.CompletedProcess(
                ["hermes", *args],
                0,
                stdout=json.dumps(
                    _queue_receipt(
                        idempotency_key=idem,
                        dry_run=False,
                        outcome="applied",
                        task_id="t_2222bbbb",
                        db_committed=True,
                    )
                ),
                stderr="",
            )

        with patch.object(self.guarded, "_run_raw", side_effect=fake_raw):
            # 1. Trigger Ctrl+Q and cancel via Esc while pending -> draft preserved
            view.handle_key(Key(CHAR, "q", ctrl=True), 24)
            self.assertEqual(view.pending, "queue_preview")
            self.assertTrue(form.queue_preview_loading)
            view.handle_key(Key(ESCAPE), 24)
            self.assertFalse(form.queue_preview_loading)
            preview_gate.set()
            deadline = time.monotonic() + 2.0
            while view.pending and time.monotonic() < deadline:
                view.take()
                time.sleep(0.01)
            view.take()
            self.assertFalse(form.queue_confirming)
            self.assertEqual(form.title_composer.text, "Queued draft")

            # 2. Trigger Ctrl+Q again, let preview complete -> Enter defaults to Cancel
            view.handle_key(Key(CHAR, "q", ctrl=True), 24)
            deadline = time.monotonic() + 2.0
            while not form.queue_confirming and time.monotonic() < deadline:
                view.take()
                time.sleep(0.01)
            self.assertTrue(form.queue_confirming)
            view.handle_key(Key(ENTER), 24)
            self.assertFalse(form.queue_confirming)
            self.assertEqual(form.title_composer.text, "Queued draft")

            # 3. Trigger Ctrl+Q, confirm with 'y' -> background apply, closes subpage
            view.handle_key(Key(CHAR, "q", ctrl=True), 24)
            deadline = time.monotonic() + 2.0
            while not form.queue_confirming and time.monotonic() < deadline:
                view.take()
                time.sleep(0.01)
            view.handle_key(Key(CHAR, "y"), 24)
            deadline = time.monotonic() + 2.0
            while form.queue_applying and time.monotonic() < deadline:
                view.take()
                time.sleep(0.01)
            self.assertIsNotNone(form.last_result)
            assert form.last_result is not None
            self.assertTrue(form.last_result.ok)
            self.assertEqual(form.last_result.task_id, "t_2222bbbb")
            self.assertEqual(view.page, "list")
            self.assertIn("t_2222bbbb", view.message)


class LiveCandidateQueueTests(unittest.TestCase):
    def setUp(self) -> None:
        if CANDIDATE_PYTHON is None or not CANDIDATE_PYTHON.is_file():
            self.skipTest("Hermes candidate venv not present")

    def test_live_candidate_preview_and_guarded_queue_apply(self) -> None:
        assert CANDIDATE_REPO is not None and CANDIDATE_PYTHON is not None
        from _kanban_candidate import candidate_env

        with tempfile.TemporaryDirectory() as tmp:
            env = candidate_env(CANDIDATE_REPO, Path(tmp))

            def cli(*args: str) -> str:
                proc = subprocess.run(
                    [str(CANDIDATE_PYTHON), "-m", "hermes_cli.main", "kanban", *args],
                    env=env,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
                return proc.stdout

            (Path(tmp) / "config.yaml").write_text(
                "kanban:\n  default_assignee: default\n  dispatch_in_gateway: true\n",
                encoding="utf-8",
            )
            cli("boards", "create", "demo")
            guarded = GuardedHermesClient(
                env,
                kanban_home=tmp,
                hermes_cmd=[str(CANDIDATE_PYTHON), "-m", "hermes_cli.main"],
            )
            mutator = TicketMutator(guarded, environ=env, root=Path(tmp))

            preview = mutator.preview_queue_for_hermes("demo", "Candidate queued task", priority=1)
            self.assertTrue(preview.ok, preview.summary)
            self.assertEqual(preview.outcome, "dry_run")
            self.assertEqual(preview.would_status, "ready")
            self.assertEqual(preview.effective_assignee, "default")
            self.assertTrue(preview.policy_digest.startswith("v1:"))

            res = mutator.queue_for_hermes("demo", "Candidate queued task", priority=1, preview=preview)
            self.assertTrue(res.ok, res.message)
            self.assertEqual(res.outcome, "applied")
            self.assertIsNotNone(res.task_id)
            self.assertEqual(res.status, "ready")
            self.assertEqual(res.assignee, "default")

            # Re-running with same idempotency key is idempotent_replay, not duplicate task
            replay = mutator.queue_for_hermes("demo", "Candidate queued task", priority=1, preview=preview)
            self.assertTrue(replay.ok, replay.message)
            self.assertEqual(replay.outcome, "idempotent_replay")
            self.assertEqual(replay.task_id, res.task_id)


if __name__ == "__main__":
    unittest.main()
