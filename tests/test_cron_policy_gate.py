"""Tests for OMH cron policy gate, open_goals opt-in, and cron audit fixtures (Proposal 6 / T7a)."""

from __future__ import annotations

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest import mock

from omh.maintenance.cron_audit import cron_audit_payload
from omh.plugin_bundle.omh import cron_policy_gate, open_goals, runtime_paths, turn_truth
from omh.plugin_bundle.omh.hooks import session_attendance


def _parse_denial_tail(directive: dict[str, str] | None) -> dict[str, object]:
    assert directive is not None, "expected a block directive"
    assert directive.get("action") == "block"
    msg = directive.get("message", "")
    marker = "[omh_denial/v1] "
    assert marker in msg, f"missing denial tail in: {msg!r}"
    tail = msg.split(marker, 1)[1].strip()
    return json.loads(tail)


def _write_jobs(hermes_home: Path, jobs: list[dict[str, object]]) -> Path:
    cron_dir = hermes_home / "cron"
    cron_dir.mkdir(parents=True, exist_ok=True)
    path = cron_dir / "jobs.json"
    path.write_text(json.dumps({"jobs": jobs}, indent=2), encoding="utf-8")
    return path


def _write_allowlist(omh_home: Path, payload: object) -> Path:
    omh_home.mkdir(parents=True, exist_ok=True)
    path = omh_home / cron_policy_gate.ALLOWLIST_FILENAME
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


class CronPolicyGateTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.omh_home = root / "omh"
        self.hermes_home = root / "hermes"
        self.omh_home.mkdir(parents=True, exist_ok=True)
        self.hermes_home.mkdir(parents=True, exist_ok=True)
        session_attendance.reset_session_attendance()
        self.addCleanup(session_attendance.reset_session_attendance)
        turn_truth.clear_turn("sess-1", "turn-1")
        self.addCleanup(turn_truth.clear_turn, "sess-1", "turn-1")
        # Ensure tests never see ambient host/live env vars.
        self._env = mock.patch.dict(
            os.environ,
            {
                "HERMES_HOME": str(self.hermes_home),
                "OMH_HOME": str(self.omh_home),
                "HERMES_KANBAN_TASK": "",
                "HERMES_SINGLE_QUERY_SESSION": "",
            },
            clear=False,
        )
        self._env.start()
        self.addCleanup(self._env.stop)
        self._no_host = mock.patch.object(runtime_paths, "_host", return_value=None)
        self._no_host.start()
        self.addCleanup(self._no_host.stop)

    def _agent(
        self,
        request: object = "Create a cron job every hour, 5 times",
        *,
        session_id: str = "sess-1",
        turn_id: str = "turn-1",
        steered: bool = False,
        steer_text: str | None = None,
    ) -> SimpleNamespace:
        agent = SimpleNamespace(
            session_id=session_id,
            _current_turn_id=turn_id,
            _turn_user_request=request,
            _turn_user_steered=steered,
        )
        if steer_text is not None:
            agent._steer_last_drain = (steer_text, [])
        return agent

    def _call(
        self,
        arguments: dict[str, object],
        *,
        tool_name: str = "cronjob_manage",
        platform: str = "cli",
        session_id: str = "sess-1",
        turn_id: str = "turn-1",
        agent: object = None,
        extra_kwargs: dict[str, object] | None = None,
    ) -> dict[str, str] | None:
        kwargs: dict[str, object] = {
            "tool_name": tool_name,
            "session_id": session_id,
            "turn_id": turn_id,
            "platform": platform,
            "omh_home": str(self.omh_home),
            "hermes_home": str(self.hermes_home),
        }
        if extra_kwargs:
            kwargs.update(extra_kwargs)
        with mock.patch.object(cron_policy_gate, "_active_agent", return_value=agent):
            return cron_policy_gate.directive(kwargs, arguments)

    # --- Action filtering and non-target tools ---

    def test_non_gated_actions_and_other_tools_pass_through(self) -> None:
        for action in ("list", "pause", "remove", "run", "cancel"):
            res = self._call({"action": action, "job_id": "job-1"}, platform="cron", agent=None)
            self.assertIsNone(res, f"action={action} should not be gated")
        self.assertIsNone(self._call({"path": "README.md"}, tool_name="read_file", platform="cron", agent=None))
        self.assertIsNone(
            self._call({"calls": [{"name": "web_search", "arguments": {"query": "cron"}}]}, tool_name="tool_call", agent=None)
        )

    # --- Direct and tool_call bridge paths ---

    def test_direct_and_bridge_create_enforced(self) -> None:
        agent = self._agent("Schedule a cron job every hour, 5 times")
        valid_args = {"action": "create", "name": "hourly-check", "schedule": "every 60m", "repeat": 5, "prompt": "check"}
        self.assertIsNone(self._call(valid_args, agent=agent))

        # Batch tool_call bridge with valid args passes (preserves Hermes consent card).
        batch_valid = {"calls": [{"name": "cronjob_manage", "arguments": valid_args}]}
        self.assertIsNone(self._call(batch_valid, tool_name="tool_call", agent=agent))

        # Batch tool_call bridge with unbounded repeat is blocked.
        unbounded = {"action": "create", "name": "hourly-check", "schedule": "every 60m", "prompt": "check"}
        blocked = self._call({"calls": [{"name": "cronjob_manage", "arguments": unbounded}]}, tool_name="tool_call", agent=agent)
        denial = _parse_denial_tail(blocked)
        self.assertEqual(denial["gate"], "cron_policy_gate.repeat_cap")

        # Legacy single-call bridge with JSON-string arguments and legacy tool alias is blocked.
        legacy_blocked = self._call(
            {"name": "cronjob", "arguments": json.dumps(unbounded)},
            tool_name="tool_call",
            agent=agent,
        )
        self.assertEqual(_parse_denial_tail(legacy_blocked)["gate"], "cron_policy_gate.repeat_cap")

    # --- Unattended / worker refusal ---

    def test_unattended_and_worker_sessions_refused_with_denial_schema(self) -> None:
        agent = self._agent("Create a cron job every hour, 5 times")
        args = {"action": "create", "schedule": "every 60m", "repeat": 5, "prompt": "check"}

        for platform in ("cron", "subagent", "webhook", "api_server", ""):
            res = self._call(args, platform=platform, agent=agent)
            denial = _parse_denial_tail(res)
            self.assertEqual(denial["gate"], "cron_policy_gate.unattended_create")
            self.assertEqual(denial["applies_to"], "unattended")
            self.assertEqual(denial["session_mode"], "unattended")
            self.assertEqual(denial["unlock_command"], "none")
            self.assertNotIn("pr-delivery on", res["message"])

        # Delegated child session refused even on cli platform.
        delegated = self._call(args, platform="cli", agent=agent, extra_kwargs={"parent_session_id": "parent-1"})
        self.assertEqual(_parse_denial_tail(delegated)["gate"], "cron_policy_gate.unattended_create")

        # Kanban worker env refused.
        with mock.patch.dict(os.environ, {"HERMES_KANBAN_TASK": "t_sample"}):
            worker = self._call(args, platform="cli", agent=agent)
        self.assertEqual(_parse_denial_tail(worker)["gate"], "cron_policy_gate.unattended_create")

        # Denial recorded into TurnTruth.
        snap = turn_truth.get("sess-1", "turn-1")
        self.assertTrue(any(d.gate == "cron_policy_gate.unattended_create" for d in snap.fired_gates))

    def test_a_scheduling_word_alone_is_not_a_request(self) -> None:
        for text in (
            "What's on my schedule today?",
            "My schedule is packed this week.",
            "Can you explain how cron jobs work?",
            "The scheduled run failed again, why?",
            "Fix the scheduler bug in jobs.py",
            "I hate reminders.",
        ):
            self.assertFalse(cron_policy_gate.request_authorizes_action(text, "create"), text)
        for text in (
            "Please schedule a check every hour",
            "Set up a daily reminder, 5 times",
            "Can you check the build every 30 minutes, 5 times?",
            "Every morning, send me the report",
            "Remind me tomorrow at 9 to call",
            "agende um lembrete todo dia",
        ):
            self.assertTrue(cron_policy_gate.request_authorizes_action(text, "create"), text)

    def test_bridge_calls_as_json_string_or_single_object_are_gated(self) -> None:
        unbounded = {"name": "cronjob_manage", "arguments": {"action": "create", "schedule": "every 60m"}}
        for calls in (json.dumps([unbounded]), unbounded):
            res = self._call({"calls": calls}, tool_name="tool_call", agent=self._agent())
            self.assertEqual(_parse_denial_tail(res)["gate"], "cron_policy_gate.repeat_cap")

    # --- Context-bound provenance & steering ---

    def test_missing_or_mismatched_provenance_fails_closed(self) -> None:
        args = {"action": "create", "schedule": "every 60m", "repeat": 5, "prompt": "check"}

        # Missing active agent.
        self.assertEqual(_parse_denial_tail(self._call(args, agent=None))["gate"], "cron_policy_gate.provenance_missing")

        # Mismatched session_id.
        wrong_sid = self._agent(session_id="other-session", turn_id="turn-1")
        self.assertEqual(_parse_denial_tail(self._call(args, agent=wrong_sid))["gate"], "cron_policy_gate.provenance_missing")

        # Mismatched turn_id.
        wrong_tid = self._agent(session_id="sess-1", turn_id="other-turn")
        self.assertEqual(_parse_denial_tail(self._call(args, agent=wrong_tid))["gate"], "cron_policy_gate.provenance_missing")

    def test_steered_turn_requires_fresh_affirmative_scheduling_ask(self) -> None:
        args = {"action": "create", "schedule": "every 60m", "repeat": 5, "prompt": "check"}

        # Steered with no fresh steer text -> blocked.
        steered_no_text = self._agent("Create a cron job every hour, 5 times", steered=True)
        self.assertEqual(_parse_denial_tail(self._call(args, agent=steered_no_text))["gate"], "cron_policy_gate.steered_turn")

        # Steered with unrelated or negative text -> blocked.
        steered_neg = self._agent("Create a cron job every hour, 5 times", steered=True, steer_text="Actually never mind, don't schedule it")
        self.assertEqual(_parse_denial_tail(self._call(args, agent=steered_neg))["gate"], "cron_policy_gate.steered_turn")

        steered_other = self._agent("Create a cron job every hour, 5 times", steered=True, steer_text="Just run the tests now instead")
        self.assertEqual(_parse_denial_tail(self._call(args, agent=steered_other))["gate"], "cron_policy_gate.steered_turn")

        # Steered with a fresh affirmative scheduling request -> allowed.
        steered_ok = self._agent("Check tests", steered=True, steer_text="Please schedule a cron every hour for 5 runs")
        self.assertIsNone(self._call(args, agent=steered_ok))

    # --- Consent-aware request checks (negative, quoted, relayed, withdrawn) ---

    def test_negative_quoted_relayed_withdrawn_and_synthesized_requests_rejected(self) -> None:
        args = {"action": "create", "schedule": "every 60m", "repeat": 5, "prompt": "check"}
        bad_prompts = [
            None,
            "",
            "Check if the unit tests pass",
            "Don't create a cron job for this",
            "Please do not schedule a recurring check",
            "No cron jobs please",
            "Não crie nenhum cron nem agendamento",
            'The error message says "create a cron job every hour"',
            "> create a cron job every hour\nWhat does this mean?",
            "Here is the snippet:\n```\ncreate a cron job every hour\n```",
            "Forwarded message:\nPlease schedule a cron job every hour",
            "[Quoted message]\nCreate a cron job every hour",
            "Someone asked me to schedule a daily check",
            "Create a cron job every hour — actually never mind",
            "Schedule a check every hour. Wait, scratch that.",
            "Why did it create a cron job?",
        ]
        for prompt in bad_prompts:
            res = self._call(args, agent=self._agent(prompt))
            denial = _parse_denial_tail(res)
            self.assertEqual(denial["gate"], "cron_policy_gate.no_user_request", f"prompt should be rejected: {prompt!r}")

    def test_benign_no_inside_task_description_still_passes(self) -> None:
        args = {"action": "create", "schedule": "every 60m", "repeat": 5, "prompt": "check errors"}
        agent = self._agent("Can you schedule a cron every hour for 5 runs to check there are no errors?")
        self.assertIsNone(self._call(args, agent=agent))

    # --- Effective schedule caps, cooldowns, and cron expression parsing ---

    def test_create_repeat_caps_cooldowns_and_cron_expressions(self) -> None:
        agent = self._agent("Create a cron job to check status")

        # Unbounded recurring rejected.
        for bad_repeat in (None, "forever", 0, -1):
            a = {"action": "create", "schedule": "every 60m", "prompt": "check"}
            if bad_repeat is not None:
                a["repeat"] = bad_repeat
            self.assertEqual(_parse_denial_tail(self._call(a, agent=agent))["gate"], "cron_policy_gate.repeat_cap")

        # Agent cap is 20, script cap is 200.
        self.assertEqual(
            _parse_denial_tail(self._call({"action": "create", "schedule": "every 60m", "repeat": 21, "prompt": "x"}, agent=agent))["gate"],
            "cron_policy_gate.repeat_cap",
        )
        self.assertIsNone(self._call({"action": "create", "schedule": "every 60m", "repeat": 20, "prompt": "x"}, agent=agent))

        script_base = {"action": "create", "schedule": "every 10m", "no_agent": True, "script": "check.py"}
        self.assertEqual(_parse_denial_tail(self._call({**script_base, "repeat": 201}, agent=agent))["gate"], "cron_policy_gate.repeat_cap")
        self.assertIsNone(self._call({**script_base, "repeat": 200}, agent=agent))

        # Cooldown: agent >= 30m, script >= 10m (both interval and cron expressions).
        for fast_sched in ("every 15m", "*/5 * * * *", "*/15 * * * *", "0,15,30,45 * * * *", "5,55 0,23 * * *", "*/30 * * * * *"):
            res = self._call({"action": "create", "schedule": fast_sched, "repeat": 5, "prompt": "x"}, agent=agent)
            self.assertEqual(_parse_denial_tail(res)["gate"], "cron_policy_gate.cooldown", f"expected cooldown block for {fast_sched}")

        # Script faster than 10m rejected; 10m cron expression accepted.
        self.assertEqual(
            _parse_denial_tail(self._call({**script_base, "schedule": "*/5 * * * *", "repeat": 10}, agent=agent))["gate"],
            "cron_policy_gate.cooldown",
        )
        self.assertIsNone(self._call({**script_base, "schedule": "*/10 * * * *", "repeat": 10}, agent=agent))
        self.assertIsNone(self._call({"action": "create", "schedule": "*/30 9-21 * * 1-5", "repeat": 10, "prompt": "x"}, agent=agent))

        # One-shot schedule passes without explicit repeat.
        self.assertIsNone(self._call({"action": "create", "schedule": "in 2h", "prompt": "remind"}, agent=agent))
        self.assertIsNone(self._call({"action": "create", "schedule": "2027-01-06T10:00:00Z", "prompt": "remind"}, agent=agent))

    def test_the_repeat_cap_counts_runs_left_not_runs_already_done(self) -> None:
        _write_jobs(
            self.hermes_home,
            [
                {
                    "id": "job-old",
                    "name": "old-poll",
                    "enabled": True,
                    "no_agent": False,
                    "schedule": {"kind": "interval", "minutes": 60},
                    "repeat": {"times": None, "completed": 857},
                }
            ],
        )
        agent = self._agent("Cap the cron job at 20 more runs")
        update = {"action": "update", "job_id": "job-old"}
        self.assertIsNone(self._call({**update, "repeat": 877}, agent=agent))
        self.assertEqual(
            _parse_denial_tail(self._call({**update, "repeat": 878}, agent=agent))["gate"],
            "cron_policy_gate.repeat_cap",
        )

    def test_update_and_resume_evaluate_effective_merged_stored_job(self) -> None:
        _write_jobs(
            self.hermes_home,
            [
                {
                    "id": "job-unbounded",
                    "name": "nightly-sync",
                    "enabled": True,
                    "no_agent": False,
                    "schedule": {"kind": "interval", "minutes": 60},
                    "repeat": {"times": None, "completed": 4},
                },
                {
                    "id": "job-fast-cron",
                    "name": "fast-poll",
                    "enabled": False,
                    "paused": True,
                    "no_agent": False,
                    "schedule": {"kind": "cron", "expr": "*/5 * * * *"},
                    "repeat": {"times": 5, "completed": 0},
                },
                {
                    "id": "job-oneshot",
                    "name": "one-time",
                    "enabled": True,
                    "no_agent": False,
                    "schedule": {"kind": "once", "run_at": "2027-01-06T10:00:00Z"},
                    "repeat": {"times": 1, "completed": 0},
                },
                {
                    "id": "job-good-paused",
                    "name": "good-paused",
                    "enabled": False,
                    "paused": True,
                    "no_agent": False,
                    "schedule": {"kind": "interval", "minutes": 60},
                    "repeat": {"times": 5, "completed": 1},
                },
            ],
        )
        upd_agent = self._agent("Please update the cron job schedule and settings")
        res_agent = self._agent("Please resume the paused cron job")

        # Update prompt-only on inherited unbounded job -> blocked.
        self.assertEqual(
            _parse_denial_tail(self._call({"action": "update", "job_id": "job-unbounded", "prompt": "new"}, agent=upd_agent))["gate"],
            "cron_policy_gate.repeat_cap",
        )
        # Update adding finite repeat=10 on inherited 60m job -> allowed.
        self.assertIsNone(self._call({"action": "update", "job_id": "job-unbounded", "repeat": 10}, agent=upd_agent))

        # Update repeat-only on inherited */5 * * * * cron -> still blocked by cooldown.
        self.assertEqual(
            _parse_denial_tail(self._call({"action": "update", "job_id": "job-fast-cron", "repeat": 3}, agent=upd_agent))["gate"],
            "cron_policy_gate.cooldown",
        )

        # Update flipping one-shot to recurring without explicit repeat -> re-derives unbounded -> blocked.
        self.assertEqual(
            _parse_denial_tail(self._call({"action": "update", "job_id": "job-oneshot", "schedule": "every 60m"}, agent=upd_agent))["gate"],
            "cron_policy_gate.repeat_cap",
        )

        # Resume inherited unbounded job -> blocked.
        self.assertEqual(
            _parse_denial_tail(self._call({"action": "resume", "job_id": "job-unbounded"}, agent=res_agent))["gate"],
            "cron_policy_gate.repeat_cap",
        )
        # Resume inherited */5 * * * * job -> blocked.
        self.assertEqual(
            _parse_denial_tail(self._call({"action": "resume", "job_id": "job-fast-cron"}, agent=res_agent))["gate"],
            "cron_policy_gate.cooldown",
        )
        # Resume bounded, cooldown-compliant job -> allowed.
        self.assertIsNone(self._call({"action": "resume", "job_id": "job-good-paused"}, agent=res_agent))

        # Allowlisting job-unbounded permits resume.
        _write_allowlist(self.omh_home, {"jobs": [{"id": "job-unbounded", "allow_unbounded": True}]})
        self.assertIsNone(self._call({"action": "resume", "job_id": "job-unbounded"}, agent=res_agent))

        # Missing target job fails closed.
        self.assertEqual(
            _parse_denial_tail(self._call({"action": "resume", "job_id": "does-not-exist"}, agent=res_agent))["gate"],
            "cron_policy_gate.job_not_found",
        )

    # --- open_goals opt-in ---

    def test_open_goals_opt_in_gating(self) -> None:
        # Default: main_session free alone does NOT opt into automatic omh-goals cron creation.
        (self.hermes_home / "config.yaml").write_text(
            "plugins:\n  entries:\n    omh:\n      settings:\n        main_session: free\n",
            encoding="utf-8",
        )
        self.assertFalse(open_goals.loop_opt_in(self.hermes_home, self.omh_home))

        # Explicit config setting enables opt-in.
        (self.hermes_home / "config.yaml").write_text(
            "plugins:\n  entries:\n    omh:\n      settings:\n        main_session: free\n        open_goals_cron: on\n",
            encoding="utf-8",
        )
        self.assertTrue(open_goals.loop_opt_in(self.hermes_home, self.omh_home))

        # Explicit opt-out overrides allowlist.
        _write_allowlist(self.omh_home, {"jobs": [{"name": open_goals.LOOP, "allow_unbounded": True}]})
        (self.hermes_home / "config.yaml").write_text(
            "plugins:\n  entries:\n    omh:\n      settings:\n        main_session: free\n        open_goals_cron: off\n",
            encoding="utf-8",
        )
        self.assertFalse(open_goals.loop_opt_in(self.hermes_home, self.omh_home))

        # Unset config + allowlist entry enables opt-in.
        (self.hermes_home / "config.yaml").write_text(
            "plugins:\n  entries:\n    omh:\n      settings:\n        main_session: free\n",
            encoding="utf-8",
        )
        self.assertTrue(open_goals.loop_opt_in(self.hermes_home, self.omh_home))

    # --- Fixture audit verification including cron.proactive: off ---

    def test_cron_audit_fixture_proactive_off_and_findings(self) -> None:
        # Unset cron.proactive -> proactive_off is False.
        (self.hermes_home / "config.yaml").write_text("model:\n  default: demo\n", encoding="utf-8")
        first = cron_audit_payload(self.omh_home, self.hermes_home)
        self.assertFalse(first["proactive_off"])
        self.assertEqual(first["proactive_policy"], "on")
        self.assertFalse(first["ok"])

        # Set cron.proactive: off with clean jobs -> proactive_off is True and ok is True.
        (self.hermes_home / "config.yaml").write_text("cron:\n  proactive: off\n", encoding="utf-8")
        _write_jobs(
            self.hermes_home,
            [
                {
                    "id": "job-bounded",
                    "name": "daily-summary",
                    "enabled": True,
                    "no_agent": False,
                    "schedule": {"kind": "cron", "expr": "0 9 * * 1-5"},
                    "repeat": {"times": 10, "completed": 0},
                }
            ],
        )
        clean = cron_audit_payload(self.omh_home, self.hermes_home)
        self.assertTrue(clean["proactive_off"])
        self.assertEqual(clean["pending_suggestions"], 0)
        self.assertEqual(clean["unallowlisted_unbounded"], 0)
        self.assertEqual(clean["failing_streaks"], 0)
        self.assertEqual(clean["over_budget_frequency"], 0)
        self.assertTrue(clean["ok"])
        # Read-only guarantee: no new files created in cron/.
        self.assertFalse((self.hermes_home / "cron" / "suggestions.json").exists())
        self.assertFalse((self.hermes_home / "cron" / "executions.db").exists())

        # Add failing executions DB and verify detection.
        db_path = self.hermes_home / "cron" / "executions.db"
        with closing(sqlite3.connect(db_path)) as conn, conn:
            conn.execute("CREATE TABLE executions (id TEXT, job_id TEXT, status TEXT, claimed_at TEXT)")
            conn.execute("INSERT INTO executions VALUES ('e1', 'job-bounded', 'failed', '2026-12-30T09:00:00Z')")
            conn.execute("INSERT INTO executions VALUES ('e2', 'job-bounded', 'failed', '2026-12-30T10:00:00Z')")
        failing = cron_audit_payload(self.omh_home, self.hermes_home)
        self.assertEqual(failing["failing_streaks"], 1)
        self.assertFalse(failing["ok"])


if __name__ == "__main__":
    unittest.main()