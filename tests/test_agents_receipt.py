"""Agents spike: receipt-backed one-message result via Kanban."""

from __future__ import annotations

import json
import unittest

from _local_package import load_local_package

load_local_package()

from omh.maintenance import kanban_board  # noqa: E402
from omh.plugin_bundle.omh.kanban_readback import KANBAN_READBACK_KEY, transform_kanban_readback  # noqa: E402

SHA = "0123456789abcdef0123456789abcdef01234567"


def _receipt(check_ids=("unit_tests", "lint"), **extra):
    payload = {
        "schema_version": "kanban_verification_receipt/v1", "task_id": "t_1a2b3c4d", "run_id": 42,
        "commit_sha": SHA, "snapshot_mode": "detached_commit", "dirty": False, "checks_digest": "a" * 64,
        "checks": [{"check_id": c, "tier": "unit", "exit_code": 0, "status": "passed", "artifact_refs": []}
                   for c in check_ids],
        "ok": True, "verified_at": "2026-12-10T12:00:00Z",
    }
    payload.update(extra)
    return payload


def _card(receipt=None, status="done", **extra):
    metadata = {"contract_checks": ["unit_tests", "lint"], "checks_digest": "a" * 64}
    if receipt is not None:
        metadata["verification_receipt"] = receipt
    # `verification_run_id` is the run the reader resolved the receipt against (as `read_kanban_board` sets it).
    task = {"id": "t_1a2b3c4d", "title": "Build", "status": status, "run_count": 1, "run_id": 42,
            "verification_run_id": 42, "metadata": metadata}
    task.update(extra)
    return task


def _readback(receipt, digest="a" * 64):
    raw = json.dumps({
        "ok": True,
        "task": {"id": "t_1a2b3c4d", "title": "Build", "status": "done",
                 "metadata": {"contract_checks": ["unit_tests", "lint"], "checks_digest": digest}},
        "runs": [{"id": 42, "task_id": "t_1a2b3c4d", "status": "completed", "outcome": "completed",
                  "head_sha": SHA, "summary": "done"}],
        "comments": [],
        "events": [{"id": 1, "task_id": "t_1a2b3c4d", "run_id": 42, "kind": "verification_receipt",
                    "payload": receipt}],
    })
    out = transform_kanban_readback("kanban_show", raw)
    return json.loads(out[out.index("{"):])[KANBAN_READBACK_KEY]["confidence"]


class AgentsReceiptTest(unittest.TestCase):
    def test_1_done_summary_first_line_is_verified_sha12_checks(self) -> None:
        row = kanban_board.board_task(_card(_receipt(), verification_event=_receipt()))
        self.assertEqual(row["summary"].splitlines()[0], f"verified {SHA[:12]} 2/2 checks")

    def test_2_readback_rejects_receipt_off_contract_or_worker_claimed(self) -> None:
        self.assertEqual(_readback(_receipt()), "verified")
        self.assertNotEqual(_readback(_receipt(check_ids=("unit_tests",))), "verified")
        self.assertNotEqual(_readback(_receipt(sha_source="worker")), "verified")

    def test_3_cli_complete_without_receipt_reads_reported_done(self) -> None:
        # The reader projects `verification_status` from receipt events; a bare CLI complete has none.
        row = kanban_board.board_task(_card(None, verification_status="none"))
        self.assertEqual(row["evidence"], "reported done")
        self.assertEqual(row["summary"].splitlines()[0], "reported done")

    def test_4_blocked_question_is_one_outer_user_message(self) -> None:
        task = _card(None, status="blocked", blocked_event={"event": "blocked", "reason": "needs input",
                                                            "question": "Which DB, pg or sqlite?"})
        messages = kanban_board.board_task(task)["outer_messages"]
        self.assertEqual(messages, [{"role": "user", "text": "Which DB, pg or sqlite?"}])

    def test_5_host_event_readback_verifies_reads_verified(self) -> None:
        # The reader loaded a host receipt event for this run; readback's verdict, not the status word, decides.
        task = _card(None, verification_event=_receipt())
        self.assertEqual(kanban_board.board_task(task)["evidence"], "verified")
        bare = _card(None, verification_status="verified", verified_commit_sha=SHA)
        self.assertEqual(kanban_board.board_task(bare)["evidence"], "reported done")

    def test_6_stale_checks_digest_is_not_verified(self) -> None:
        stale = _card(_receipt())
        stale["metadata"]["checks_digest"] = "b" * 64
        self.assertNotEqual(kanban_board.board_task(stale)["evidence"], "verified")
        self.assertNotEqual(_readback(_receipt(), digest="b" * 64), "verified")
        undeclared = _card(_receipt())
        del undeclared["metadata"]["checks_digest"]
        self.assertNotEqual(kanban_board.board_task(undeclared)["evidence"], "verified")

    def test_7_card_receipt_not_matching_card_is_not_verified(self) -> None:
        other_task = _card(_receipt(task_id="t_99999999"))
        bad_exit = _receipt()
        bad_exit["checks"][0]["exit_code"] = 1
        no_id = _receipt()
        no_id["checks"].append({"tier": "unit", "exit_code": 0, "status": "passed", "artifact_refs": []})
        no_contract = _card(_receipt())
        del no_contract["metadata"]["contract_checks"]
        for card in (other_task, _card(bad_exit), _card(no_id), no_contract):
            row = kanban_board.board_task(card)
            self.assertNotEqual(row["evidence"], "verified")
            self.assertFalse(row["summary"].startswith("verified"))
        self.assertNotEqual(_readback(no_id), "verified")

    def test_8_metadata_receipt_without_host_event_is_reported_done(self) -> None:
        # A worker can write card metadata; only a host-recorded event for the same task, run and digest counts.
        forged = kanban_board.board_task(_card(_receipt()))
        self.assertEqual(forged["evidence"], "reported done")
        self.assertEqual(forged["summary"].splitlines()[0], "reported done")
        for event in (_receipt(run_id=43), _receipt(task_id="t_99999999"), _receipt(checks_digest="b" * 64)):
            self.assertEqual(kanban_board.board_task(_card(_receipt(), verification_event=event))["evidence"],
                             "reported done")
        self.assertEqual(_readback(_receipt()), "verified")

    def test_9_only_a_question_becomes_an_outer_user_message(self) -> None:
        for reason in ("Waiting for CI", "build timed out"):
            task = _card(None, status="blocked", blocked_event={"event": "blocked", "reason": reason})
            self.assertEqual(kanban_board.board_task(task)["outer_messages"], [])
        asked = _card(None, status="blocked", blocked_event={"event": "blocked", "reason": "needs input",
                                                             "question": "Ship to prod now?"})
        self.assertEqual(kanban_board.board_task(asked)["outer_messages"],
                         [{"role": "user", "text": "Ship to prod now?"}])


    def test_10_board_verified_only_from_readback_verdict(self) -> None:
        # Reviewer probe (review3 P1): worker-sourced and one-check host events read `reported done` in readback.
        for event in (_receipt(sha_source="worker"), _receipt(check_ids=("unit_tests",))):
            self.assertEqual(_readback(event), "reported done")
            row = kanban_board.board_task(_card(_receipt(), verification_event=event))
            self.assertEqual(row["evidence"], "reported done")
            self.assertEqual(row["summary"].splitlines()[0], "reported done")
            stamped = kanban_board.board_task(_card(_receipt(), verification_event=event, verification_status="verified"))
            self.assertEqual(stamped["evidence"], "reported done")

    def test_11_only_an_explicit_question_field_reaches_the_user(self) -> None:
        # Reviewer probe (review3 P2): a trailing '?' does not say who is asked.
        for reason in ("Worker to scheduler: is a retry pending?", "GET /health?"):
            task = _card(None, status="blocked", blocked_event={"event": "blocked", "reason": reason})
            self.assertEqual(kanban_board.board_task(task)["outer_messages"], [])

    # Round 5: no real producer writes `question`/`ask`. Every block reaches the board through Hermes `block_task`,
    # whose event payload is `{reason, kind, recurrences, source_status}` (`hermes_cli/kanban_db.py` `_route_block`).
    # Its typed `kind` is the human marker: `needs_input` / `capability` go to a human, the rest stay internal.

    def test_12_reviewer_reason_only_question_with_a_human_kind_reaches_the_user(self) -> None:
        # `hermes kanban block --kind needs_input t_1a2b3c4d "<q>"` (hermes_cli/kanban.py `_cmd_block`).
        for q in ("Which DB, pg or sqlite?", "Question for the user: should I use PostgreSQL or SQLite?"):
            task = _card(None, status="blocked", block_kind="needs_input", blocked_event=_hermes_block(q, "needs_input"))
            self.assertEqual(kanban_board.board_task(task)["outer_messages"], [{"role": "user", "text": q}])
            # The same text with no kind (goal loop, `initial_status`) or a retry kind stays internal.
            for kind in (None, "transient"):
                quiet = _card(None, status="blocked", block_kind=kind, blocked_event=_hermes_block(q, kind))
                self.assertEqual(kanban_board.board_task(quiet)["outer_messages"], [])

    def test_13_worker_kanban_block_capability_reaches_the_user_dependency_does_not(self) -> None:
        # The worker tool `kanban_block(reason, kind)` (tools/kanban_tools.py `_handle_block`), as the persistent
        # worker's approval hold tells it to call, writes the same payload.
        need = "Need a GitHub token with repo scope to push the branch"
        task = _card(None, status="blocked", block_kind="capability", blocked_event=_hermes_block(need, "capability"))
        self.assertEqual(kanban_board.board_task(task)["outer_messages"], [{"role": "user", "text": need}])
        wait = _card(None, status="todo", block_kind="dependency", blocked_event=_hermes_block(need, "dependency"))
        self.assertEqual(kanban_board.board_task(wait)["outer_messages"], [])

    def test_14_agent_board_block_forwards_kind_and_reaches_the_user(self) -> None:
        # OMH's `omh_agent_board` block prepares the native `kanban_block`; Hermes writes `{reason, kind}` from it.
        from omh.workflows.agent_board import AgentBoard, HostIdentity, board_reference
        from five_issue_cases.kanban import request, supplied_schemas

        q = "Which DB, pg or sqlite?"
        board = AgentBoard("qa-board", board_reference("root", "qa-board"))
        prepared = board.prepare(request("block", "qa-block-1", arguments={"reason": q, "kind": "needs_input"},
                                         task_id="t_1a2b3c4d"),
                                 host=HostIdentity("s", "t", "c"), schemas=supplied_schemas(),
                                 hooks=frozenset({"pre_tool_call", "post_tool_call"}), board_is_safe=True)
        args = prepared["native_action"]["arguments"]
        self.assertEqual((prepared["native_action"]["tool_name"], args["reason"], args["kind"]),
                         ("kanban_block", q, "needs_input"))
        task = _card(None, status="blocked", block_kind=args["kind"],
                     blocked_event=_hermes_block(args["reason"], args["kind"]))
        self.assertEqual(kanban_board.board_task(task)["outer_messages"], [{"role": "user", "text": q}])

    def test_15_loop_breaker_and_classify_in_place_keep_the_kind_rule(self) -> None:
        q = "Which DB, pg or sqlite?"
        loop = _card(None, status="triage", block_kind="needs_input",
                     blocked_event=_hermes_block(q, "needs_input", event="block_loop_detected", limit=2))
        self.assertEqual(kanban_board.board_task(loop)["outer_messages"], [{"role": "user", "text": q}])
        flaky = _card(None, status="triage", block_kind="transient",
                      blocked_event=_hermes_block("build timed out", "transient", event="block_loop_detected"))
        self.assertEqual(kanban_board.board_task(flaky)["outer_messages"], [])
        # `block_task` on a breaker-parked card appends {kind, reason, classified_in_place}.
        parked = _card(None, status="blocked", block_kind="needs_input", last_failure_error="usage limit",
                       blocked_event={"event": "blocked", "kind": "needs_input", "reason": q,
                                      "classified_in_place": True})
        self.assertEqual(kanban_board.board_task(parked)["outer_messages"], [{"role": "user", "text": q}])
        # The failure breaker itself appends no blocked event: its error is a status, never a user message.
        gave_up = _card(None, status="blocked", last_failure_error="usage limit; resets 18:00")
        self.assertEqual(kanban_board.board_task(gave_up)["outer_messages"], [])

    def test_16_reader_path_delivers_the_hermes_needs_input_reason_once(self) -> None:
        # Through `read_kanban_board` with event rows shaped as Hermes writes them.
        import tempfile
        from pathlib import Path
        from test_kanban_board_cli import NOW, build, run, task

        q = "Which DB, pg or sqlite?"
        with tempfile.TemporaryDirectory() as tmp:
            hermes = Path(tmp)
            build(hermes / "kanban.db",
                  tasks=[task("t_dddd0001", "blocked", block_kind="needs_input"),
                         task("t_dddd0002", "blocked", block_kind="transient"),
                         task("t_dddd0003", "blocked")],
                  runs=[run("t_dddd0001", "blocked"), run("t_dddd0002", "blocked"), run("t_dddd0003", "blocked")],
                  events=[("t_dddd0001", "blocked", _hermes_block(q, "needs_input", event=None)),
                          ("t_dddd0002", "blocked", _hermes_block("GET /health?", "transient", event=None)),
                          ("t_dddd0003", "blocked", {"reason": "initial_status", "status": "blocked",
                                                     "actor": "user"})])
            rows = {r["id"]: r for r in kanban_board.kanban_board_payload(hermes, now=NOW)["tasks"]}
        self.assertEqual(rows["t_dddd0001"]["outer_messages"], [{"role": "user", "text": q}])
        self.assertEqual(rows["t_dddd0002"]["outer_messages"], [])
        self.assertEqual(rows["t_dddd0003"]["outer_messages"], [])


def _hermes_block(reason, kind, *, event="blocked", **extra):
    """A `blocked` event payload exactly as Hermes `_route_block` writes it (plus the reader's `event` key)."""
    payload = {"reason": reason, "kind": kind, "recurrences": 1, "source_status": "running", **extra}
    if event:
        payload["event"] = event
    return payload


if __name__ == "__main__":
    unittest.main()
