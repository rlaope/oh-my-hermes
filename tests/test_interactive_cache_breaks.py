"""Tests for #4098: interactive prompt-cache model shares and observed cache-break causes."""

from __future__ import annotations

import hashlib
import io
import json
import sqlite3
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from _local_package import load_local_package

load_local_package()

from omh.commands.main import main as omh_main  # noqa: E402
from omh.maintenance import cache_report  # noqa: E402
from omh.maintenance.cache_report import build_cache_report, render_cache_report  # noqa: E402
from omh.plugin_bundle.omh import cache_breaks  # noqa: E402
from omh.plugin_bundle.omh.hooks import ecosystem_hooks, verify_hooks  # noqa: E402
from omh.plugin_bundle.omh.local_middleware import reset_local_session  # noqa: E402

NOW = 1_800_000_000.0
PROMPT_1 = "You are Kami.\nMEMORY [90% — 3,900/4,400 chars]\nToken sk-secret1234567890abcdef\n"
PROMPT_2 = "You are Kami.\nMEMORY [96% — 4,224/4,400 chars]\nToken sk-secret1234567890abcdef\n"


def _make_interactive_db(
    home: Path,
    *,
    sessions: list[tuple],
    model_usage: list[tuple] | None = None,
    prompts: list[tuple[str, str]] = (),
    with_provider_col: bool = False,
) -> Path:
    home.mkdir(parents=True, exist_ok=True)
    db_path = home / "state.db"
    db = sqlite3.connect(db_path)
    provider_ddl = ", billing_provider TEXT" if with_provider_col else ""
    db.executescript(
        f"""
        CREATE TABLE system_prompts (hash TEXT PRIMARY KEY, prompt TEXT NOT NULL);
        CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, timestamp REAL);
        CREATE TABLE sessions (
            id TEXT PRIMARY KEY, source TEXT, model TEXT{provider_ddl}, title TEXT,
            system_prompt_hash TEXT, parent_session_id TEXT, started_at REAL, last_activity_at REAL,
            message_count INTEGER, input_tokens INTEGER, cache_read_tokens INTEGER, cache_write_tokens INTEGER
        );
        """
    )
    if model_usage is not None:
        db.executescript(
            """
            CREATE TABLE session_model_usage (
                session_id TEXT NOT NULL, model TEXT NOT NULL, billing_provider TEXT NOT NULL DEFAULT '',
                task TEXT NOT NULL DEFAULT '', input_tokens INTEGER NOT NULL DEFAULT 0,
                cache_read_tokens INTEGER NOT NULL DEFAULT 0, cache_write_tokens INTEGER NOT NULL DEFAULT 0
            );
            """
        )
        db.executemany(
            "INSERT INTO session_model_usage VALUES (?, ?, ?, ?, ?, ?, ?)",
            model_usage,
        )
    if prompts:
        db.executemany("INSERT INTO system_prompts VALUES (?, ?)", prompts)
    placeholders = ",".join("?" * (13 if with_provider_col else 12))
    db.executemany(f"INSERT INTO sessions VALUES ({placeholders})", sessions)
    db.commit()
    db.close()
    return db_path


class InteractiveModelShareTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.hermes = self.root / ".hermes"
        self.omh = self.root / ".omh"

    def test_synthetic_no_cron_profile_lists_both_models_and_never_says_nothing_to_change(self) -> None:
        _make_interactive_db(
            self.hermes,
            sessions=[
                ("chat-a", "local", "model-a", "chat-a", "h1", None, NOW - 7200, NOW - 60, 40, 9_000_000, 14_000_000, 0),
                ("chat-b", "local", "model-b", "chat-b", "h1", None, NOW - 7200, NOW - 60, 40, 9_000, 11_900_000, 600_000),
                ("child-1", "subagent", "model-b", "child-1", "h1", "chat-a", NOW - 7200, NOW - 60, 40, 20_000, 5_000_000, 90_000),
            ],
        )
        report = build_cache_report(self.hermes, days=1, now=NOW, omh_home=self.omh)
        models = {row["model"]: row for row in report["interactive"]["models"]}
        self.assertEqual(set(models), {"model-a", "model-b"})
        self.assertAlmostEqual(models["model-a"]["read_share"], round(14_000_000 / 23_000_000, 4))
        self.assertAlmostEqual(models["model-b"]["read_share"], round(11_900_000 / 12_509_000, 4))
        self.assertTrue(models["model-a"]["cache_reported"])
        self.assertTrue(models["model-b"]["cache_reported"])
        # Existing top-level keys stay present with their meanings.
        for key in ("window", "sources", "idle_gaps", "cron", "suggestions", "interactive"):
            self.assertIn(key, report)
        # Suggestions must address interactive sessions and never say "nothing to change".
        joined_suggestions = " ".join(report["suggestions"]).lower()
        self.assertNotIn("nothing to change", joined_suggestions)
        self.assertIn("model-a", joined_suggestions)
        text = render_cache_report(report)
        self.assertIn("Read share by model (human-paced sessions)", text)
        self.assertIn("model-a", text)
        self.assertIn("model-b", text)
        self.assertIn("cron not in use", text.lower())
        self.assertNotIn("nothing to change", text.lower())

    def test_session_model_usage_splits_switched_sessions_and_excludes_auxiliary_tasks(self) -> None:
        _make_interactive_db(
            self.hermes,
            with_provider_col=True,
            sessions=[
                ("chat-1", "local", "claude-sonnet", "anthropic", "c1", "h1", None, NOW - 3600, NOW - 60, 20, 50_000, 200_000, 10_000),
                ("chat-legacy", "discord", "gpt-5", "openai", "c2", "h1", None, NOW - 3600, NOW - 60, 10, 10_000, 90_000, 0),
            ],
            model_usage=[
                ("chat-1", "claude-sonnet", "anthropic", "", 10_000, 180_000, 10_000),
                ("chat-1", "gpt-5", "openai", "", 40_000, 20_000, 0),
                # Auxiliary task must not be folded into main interactive prompt cache.
                ("chat-1", "haiku", "anthropic", "title_generation", 5_000, 0, 0),
            ],
        )
        report = build_cache_report(self.hermes, days=1, now=NOW, omh_home=self.omh)
        by_key = {(row["model"], row["provider"]): row for row in report["interactive"]["models"]}
        self.assertNotIn(("haiku", "anthropic"), by_key)
        self.assertEqual(by_key[("claude-sonnet", "anthropic")]["cache_read_tokens"], 180_000)
        # gpt-5 combines chat-1's switched usage and chat-legacy's fallback session row.
        self.assertEqual(by_key[("gpt-5", "openai")]["sessions"], 2)
        self.assertEqual(by_key[("gpt-5", "openai")]["cache_read_tokens"], 110_000)
        self.assertEqual(by_key[("gpt-5", "openai")]["input_tokens"], 50_000)

    def test_providers_without_cache_reporting_read_not_reported_never_zero_percent(self) -> None:
        _make_interactive_db(
            self.hermes,
            with_provider_col=True,
            sessions=[
                ("chat-u", "local", "ollama-qwen", "ollama", "u", "h1", None, NOW - 1800, NOW - 60, 10, 250_000, 0, 0),
            ],
        )
        report = build_cache_report(self.hermes, days=1, now=NOW, omh_home=self.omh)
        model_row = report["interactive"]["models"][0]
        self.assertFalse(model_row["cache_reported"])
        self.assertIsNone(model_row["read_share"])
        source_row = report["sources"][0]
        self.assertFalse(source_row["cache_reported"])
        self.assertIsNone(source_row["read_share"])
        text = render_cache_report(report)
        self.assertIn("not reported", text)
        self.assertNotIn("0.0%", text)


class PluginCacheBreakObserverTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.hermes = self.root / ".hermes"
        self.omh = self.root / ".omh"
        cache_breaks.reset_state()
        self.addCleanup(cache_breaks.reset_state)

    def _turn(
        self,
        *,
        session_id: str = "sess-1",
        platform: str = "local",
        model: str = "claude-sonnet-4-6",
        provider: str = "anthropic",
        system_prompt: str = PROMPT_1,
        tools: list | None = None,
        tool_count: int | None = None,
        started_at: float,
        ended_at: float | None = None,
        usage: dict,
        api_request_id: str = "",
    ) -> None:
        ended = started_at + 1.0 if ended_at is None else ended_at
        pre_kwargs: dict[str, object] = {
            "session_id": session_id,
            "platform": platform,
            "model": model,
            "provider": provider,
            "system_prompt": system_prompt,
            "started_at": started_at,
            "api_request_id": api_request_id,
            "omh_home": str(self.omh),
        }
        if tools is not None:
            pre_kwargs["request"] = {"method": "POST", "body": {"tools": tools}}
            pre_kwargs["tool_count"] = len(tools)
        elif tool_count is not None:
            pre_kwargs["tool_count"] = tool_count
        verify_hooks.pre_api_request(**pre_kwargs)
        verify_hooks.post_api_request(
            session_id=session_id,
            platform=platform,
            model=model,
            provider=provider,
            started_at=started_at,
            ended_at=ended,
            api_request_id=api_request_id,
            usage=usage,
            response={"assistant_message": {"tool_calls": []}},
            omh_home=str(self.omh),
        )

    def _read_rows(self) -> list[dict]:
        path = cache_breaks.events_path(self.omh)
        if not path.is_file():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def test_stable_prefix_yields_no_break_row_and_skips_rehash_for_identical_prompt(self) -> None:
        tools = [{"function": {"name": "read_file"}}, {"function": {"name": "patch"}}]
        self._turn(started_at=NOW - 100, tools=tools, usage={"input_tokens": 200, "cache_read_tokens": 12_000, "cache_write_tokens": 0})
        with mock.patch.object(cache_breaks.hashlib, "sha256", side_effect=AssertionError("should skip unchanged prompt+tools")):
            self._turn(started_at=NOW - 80, tools=tools, usage={"input_tokens": 250, "cache_read_tokens": 12_300, "cache_write_tokens": 0})
        self.assertEqual(self._read_rows(), [])

    def test_five_causes_plus_unknown_and_prompt_diff_in_omh_cache_report(self) -> None:
        tools_a = [{"function": {"name": "read_file"}}, {"function": {"name": "patch"}}]
        tools_b = [{"function": {"name": "read_file"}}, {"function": {"name": "patch"}}, {"function": {"name": "terminal"}}]
        t = NOW - 3000.0
        # 0. Warm baseline
        self._turn(started_at=t, model="model-a", provider="anthropic", system_prompt=PROMPT_1, tools=tools_a,
                   usage={"input_tokens": 200, "cache_read_tokens": 20_000, "cache_write_tokens": 0})
        # 1. Model switch
        t += 15.0
        self._turn(started_at=t, model="model-b", provider="openai", system_prompt=PROMPT_1, tools=tools_a,
                   usage={"input_tokens": 21_000, "cache_read_tokens": 0, "cache_write_tokens": 0})
        # Re-warm on model-b
        t += 15.0
        self._turn(started_at=t, model="model-b", provider="openai", system_prompt=PROMPT_1, tools=tools_a,
                   usage={"input_tokens": 300, "cache_read_tokens": 21_000, "cache_write_tokens": 0})
        # 2. System prompt rebuild
        t += 15.0
        self._turn(started_at=t, model="model-b", provider="openai", system_prompt=PROMPT_2, tools=tools_a,
                   usage={"input_tokens": 500, "cache_read_tokens": 0, "cache_write_tokens": 22_000})
        # 3. Tool-list change (immediately after write-warmed turn)
        t += 15.0
        self._turn(started_at=t, model="model-b", provider="openai", system_prompt=PROMPT_2, tools=tools_b,
                   usage={"input_tokens": 400, "cache_read_tokens": 0, "cache_write_tokens": 23_000})
        # 4. Compaction
        ecosystem_hooks.post_compaction(session_id="sess-1", kind="summarize", reason="threshold")
        t += 15.0
        self._turn(started_at=t, model="model-b", provider="openai", system_prompt=PROMPT_2, tools=tools_b,
                   usage={"input_tokens": 300, "cache_read_tokens": 0, "cache_write_tokens": 8_000})
        # 5. Idle expiry (> 5m default TTL)
        t += 600.0
        self._turn(started_at=t, model="model-b", provider="openai", system_prompt=PROMPT_2, tools=tools_b,
                   usage={"input_tokens": 200, "cache_read_tokens": 0, "cache_write_tokens": 9_000})

        rows = self._read_rows()
        self.assertEqual(
            [row["cause"] for row in rows],
            ["model_switch", "system_prompt_rebuild", "toolset_change", "compression", "cache_expired"],
        )
        self.assertEqual([row["expected"] for row in rows], [False, False, False, True, True])

        # 6. Unknown drop (nothing changed, short idle)
        t += 15.0
        self._turn(started_at=t, model="model-b", provider="openai", system_prompt=PROMPT_2, tools=tools_b,
                   usage={"input_tokens": 9_500, "cache_read_tokens": 0, "cache_write_tokens": 0})
        rows = self._read_rows()
        self.assertEqual(len(rows), 6)
        self.assertEqual(rows[-1]["cause"], "unknown")
        self.assertFalse(rows[-1]["expected"])

        # Privacy check: raw prompt text and secret never appear in events.jsonl.
        raw_log = cache_breaks.events_path(self.omh).read_text(encoding="utf-8")
        self.assertNotIn("You are Kami", raw_log)
        self.assertNotIn("sk-secret", raw_log)
        self.assertNotIn("read_file", raw_log)

        # Build full report with stored system_prompts in state.db to test prompt diff reuse.
        h1 = hashlib.sha256(PROMPT_1.encode("utf-8")).hexdigest()
        h2 = hashlib.sha256(PROMPT_2.encode("utf-8")).hexdigest()
        _make_interactive_db(
            self.hermes,
            sessions=[("sess-1", "local", "model-b", "chat", h2, None, NOW - 4000, NOW - 60, 12, 30_000, 41_000, 62_000)],
            prompts=[(h1, PROMPT_1), (h2, PROMPT_2)],
        )
        report = build_cache_report(self.hermes, days=1, now=NOW, omh_home=self.omh)
        breaks = report["interactive"]["breaks"]
        self.assertEqual(breaks["total"], 6)
        self.assertEqual(breaks["expected"]["count"], 2)
        self.assertEqual(breaks["avoidable"]["count"], 4)
        self.assertEqual(breaks["expected"]["causes"]["compression"]["count"], 1)
        self.assertEqual(breaks["expected"]["causes"]["cache_expired"]["count"], 1)
        # Reused redacted first differing line for system_prompt_rebuild.
        diff = breaks["top_prompt_diff"]
        self.assertIsNotNone(diff)
        assert diff is not None
        self.assertEqual(diff["line"], 2)
        self.assertIn("90%", diff["before"])
        self.assertIn("96%", diff["after"])
        # Largest avoidable cause (toolset_change: 23,400 resent) leads suggestions; expected causes are absent.
        self.assertEqual(len(report["suggestions"]), 4)
        self.assertIn("tool-list", report["suggestions"][0])
        for line in report["suggestions"]:
            self.assertNotIn("compaction", line.lower())
            self.assertNotIn("idle expiry", line.lower())
        text = render_cache_report(report)
        self.assertIn("Interactive cache breaks (observed):", text)
        self.assertIn("expected", text)
        self.assertIn("avoidable", text)
        self.assertIn("first differing line 2", text)

        # CLI --json includes both existing and new keys.
        out = io.StringIO()
        with (
            mock.patch.dict("os.environ", {"HERMES_HOME": str(self.hermes), "OMH_HOME": str(self.omh)}),
            mock.patch.object(cache_report.time, "time", return_value=NOW),
            redirect_stdout(out),
        ):
            self.assertEqual(omh_main(["cache", "--days", "1", "--json"]), 0)
        payload = json.loads(out.getvalue())
        self.assertIn("interactive", payload)
        self.assertEqual(payload["interactive"]["breaks"]["total"], 6)

    def test_expected_only_breaks_do_not_suggest_changes(self) -> None:
        t = NOW - 1500.0
        self._turn(started_at=t, usage={"input_tokens": 200, "cache_read_tokens": 20_000, "cache_write_tokens": 0})
        ecosystem_hooks.post_compaction(session_id="sess-1", old_session_id="sess-1", kind="summarize", reason="limit")
        t += 20.0
        self._turn(started_at=t, usage={"input_tokens": 500, "cache_read_tokens": 0, "cache_write_tokens": 10_000})
        t += 600.0
        self._turn(started_at=t, usage={"input_tokens": 500, "cache_read_tokens": 0, "cache_write_tokens": 10_000})
        _make_interactive_db(
            self.hermes,
            sessions=[("sess-1", "local", "claude-sonnet-4-6", "chat", "h1", None, NOW - 2000, NOW - 60, 10, 1_200, 100_000, 20_000)],
        )
        report = build_cache_report(self.hermes, days=1, now=NOW, omh_home=self.omh)
        self.assertEqual(report["interactive"]["breaks"]["expected"]["count"], 2)
        self.assertEqual(report["interactive"]["breaks"]["avoidable"]["count"], 0)
        joined = " ".join(report["suggestions"]).lower()
        self.assertIn("expected", joined)
        self.assertNotIn("model/provider", joined)
        self.assertNotIn("tool-list", joined)
        self.assertNotIn("system prompt changes", joined)

    def test_rotating_compaction_and_machine_sources_and_session_reset(self) -> None:
        # Rotating compaction carries prior warm baseline to the new session id.
        self._turn(session_id="sess-old", started_at=NOW - 100,
                   usage={"input_tokens": 100, "cache_read_tokens": 15_000, "cache_write_tokens": 0})
        ecosystem_hooks.post_compaction(session_id="sess-new", old_session_id="sess-old", kind="rotate", reason="limit")
        self._turn(session_id="sess-new", started_at=NOW - 80,
                   usage={"input_tokens": 200, "cache_read_tokens": 0, "cache_write_tokens": 6_000})
        # Machine-paced cron/subagent platforms are not logged as interactive breaks.
        self._turn(session_id="cron-1", platform="cron", started_at=NOW - 100,
                   usage={"input_tokens": 100, "cache_read_tokens": 15_000, "cache_write_tokens": 0})
        self._turn(session_id="cron-1", platform="cron", started_at=NOW - 80, model="other",
                   usage={"input_tokens": 15_000, "cache_read_tokens": 0, "cache_write_tokens": 0})
        rows = self._read_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["session_id"], rows[0]["cause"]), ("sess-new", "compression"))

        # Session reset drops prior warm state so a new session with the same id starts fresh.
        reset_local_session(session_id="sess-new")
        self._turn(session_id="sess-new", started_at=NOW - 50,
                   usage={"input_tokens": 6_000, "cache_read_tokens": 0, "cache_write_tokens": 0})
        self.assertEqual(len(self._read_rows()), 1)

    def test_bounded_log_trims_when_over_limit(self) -> None:
        with mock.patch.object(cache_breaks, "_MAX_LOG_BYTES", 800), mock.patch.object(cache_breaks, "_TRIM_KEEP_LINES", 2):
            t = NOW - 500.0
            self._turn(started_at=t, usage={"input_tokens": 100, "cache_read_tokens": 10_000, "cache_write_tokens": 0})
            for idx in range(5):
                t += 10.0
                self._turn(started_at=t, model=f"m-{idx}",
                           usage={"input_tokens": 100, "cache_read_tokens": 0, "cache_write_tokens": 10_000})
        rows = self._read_rows()
        self.assertLessEqual(len(rows), 3)
        self.assertEqual(rows[-1]["model"], "m-4")


if __name__ == "__main__":
    unittest.main()
