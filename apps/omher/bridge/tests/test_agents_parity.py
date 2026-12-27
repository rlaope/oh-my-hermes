"""Wave 6 unit tests: live conversation-delta streaming, 15+ allow-listed coding agent transcript readers,
Linux Codex multi-pane shared-daemon disambiguation, and read-only vendor-verified agents.catalog probes."""
from __future__ import annotations

import asyncio
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import omher_bridge as ob  # noqa: E402

SECRET = "sk-" + "wave6SecretToken99999999"


def _write_codex_rollout(root: Path, rel: str, *, tid: str, cwd: str, ts_iso: str, prompt: str, reply: str, parent: str | None = None) -> Path:
    path = root / "sessions" / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    source = {"subagent": {"thread_spawn": {"parent_thread_id": parent}}} if parent else "cli"
    lines = [
        {"type": "session_meta", "timestamp": ts_iso, "payload": {"id": tid, "cwd": cwd, "timestamp": ts_iso, "source": source}},
        {"type": "turn_context", "timestamp": ts_iso, "payload": {"model": "gpt-5.4"}},
        {"type": "response_item", "timestamp": ts_iso, "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": prompt}]}},
        {"type": "response_item", "timestamp": ts_iso, "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": reply}]}},
    ]
    path.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
    return path


class ConversationDeltaTests(unittest.TestCase):
    def test_append_text_update_step_and_append_item(self) -> None:
        prev = [
            {"type": "user", "text": "Fix tests", "ts": 100.0},
            {"type": "step", "tool": "Bash", "input": '{"command":"pytest"}', "result": "", "ok": True, "ts": 101.0},
            {"type": "assistant", "text": "Running", "ts": 102.0},
        ]
        nxt = [
            {"type": "user", "text": "Fix tests", "ts": 100.0},
            {"type": "step", "tool": "Bash", "input": '{"command":"pytest"}', "result": "12 passed", "ok": True, "ts": 101.0},
            {"type": "assistant", "text": "Running tests now — all green.", "ts": 103.0},
            {"type": "thinking", "text": "Checked failure logs first.", "ts": 103.5},
            {"type": "child", "ref": "claude-sub:proj/sess/abc", "kind": "claude", "goal": "Audit edge case", "state": "running", "summary": ""},
        ]
        ops = ob.compute_session_delta(prev, nxt)
        self.assertEqual([op["op"] for op in ops], ["update_step", "append_text", "append_item", "append_item"])
        self.assertEqual(ops[0]["result"], "12 passed")
        self.assertEqual(ops[1]["chunk"], " tests now — all green.")
        self.assertEqual(ops[2]["item"]["type"], "thinking")
        self.assertEqual(ops[3]["item"]["type"], "child")

    def test_replace_when_history_shrinks_or_changes_type(self) -> None:
        prev = [{"type": "user", "text": "A"}, {"type": "assistant", "text": "B"}]
        self.assertEqual(ob.compute_session_delta(prev, prev), [])
        ops = ob.compute_session_delta(prev, [{"type": "user", "text": "A"}])
        self.assertEqual(len(ops), 1)
        self.assertEqual(ops[0]["op"], "replace")


class MultiAgentTranscriptReadersTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.homes = {k: self.root / k for k in ("hermes", *ob.NS_ALL_CLI_KINDS)}
        for p in self.homes.values():
            p.mkdir(parents=True, exist_ok=True)
        self.ns = ob.NodeSessions(homes=self.homes)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_all_extended_allowlisted_agents_parse_thinking_tools_subagents_and_mask_secrets(self) -> None:
        sid = "11111111-2222-4333-8444-555555555555"
        for kind in ob.NS_EXT_CLI_KINDS:
            sess_dir = self.homes[kind] / "sessions"
            sess_dir.mkdir(parents=True, exist_ok=True)
            f = sess_dir / f"conv_{sid}.jsonl"
            records = [
                {"type": "session", "cwd": f"/tmp/work/{kind}", "timestamp": "2026-12-10T10:00:00Z"},
                {"type": "message", "timestamp": "2026-12-10T10:00:01Z", "message": {"role": "user", "content": f"Check {kind} build"}},
                {
                    "type": "message",
                    "timestamp": "2026-12-10T10:00:02Z",
                    "message": {
                        "role": "assistant",
                        "model": f"{kind}-model-1",
                        "thinking": f"Inspecting {kind} layout with {SECRET}",
                        "content": [
                            {"type": "text", "text": f"Starting {kind} check"},
                            {"type": "tool_use", "id": "tc1", "name": "read_file", "input": {"path": "README.md"}},
                        ],
                    },
                },
                {"type": "message", "timestamp": "2026-12-10T10:00:03Z", "message": {"role": "toolResult", "toolCallId": "tc1", "content": f"token={SECRET}"}},
                {"type": "subagent", "timestamp": "2026-12-10T10:00:04Z", "id": "sub1", "ref": f"{kind}:sub1", "goal": "Verify lint", "state": "done", "summary": "0 errors"},
            ]
            f.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")

            got = self.ns.read(None, None, None, None, f"{kind}:{sid}", include_thinking=True)
            sess = got["session"]
            self.assertEqual(sess["kind"], kind)
            self.assertEqual(sess["model"], f"{kind}-model-1")
            self.assertEqual(sess["cwd"], f"/tmp/work/{kind}")
            types = [it["type"] for it in sess["items"]]
            self.assertIn("user", types)
            self.assertIn("thinking", types)
            self.assertIn("assistant", types)
            self.assertIn("step", types)
            self.assertIn("child", types)
            dump = json.dumps(sess, ensure_ascii=False)
            self.assertNotIn(SECRET, dump, f"secret leaked for {kind}")
            self.assertIn("••••", dump)

    def test_extension_resolution_requires_an_unambiguous_transcript_name(self):
        root = self.homes["opencode"]
        sessions = root / "sessions"
        sessions.mkdir()
        (sessions / "conv_alpha2.jsonl").write_text("{}")
        (root / "alpha.json").write_text("{}")
        (root / "settings").mkdir()
        (root / "settings/conv_alpha.jsonl").write_text("{}")
        for sid in ("alpha", "alpha2.json", ".", "..", "alpha2\n"):
            with self.subTest(sid=sid):
                self.assertIsNone(self.ns.generic_cli_find("opencode", sid))
        exact = sessions / "conv_alpha.jsonl"
        exact.write_text("{}")
        self.assertEqual(self.ns.generic_cli_find("opencode", "alpha"), exact)
        other = sessions / "nested"
        other.mkdir()
        (other / "alpha.json").write_text("{}")
        self.assertIsNone(self.ns.generic_cli_find("opencode", "alpha"))

    def test_cli_transcript_paths_are_anchored_and_no_directory_link_is_followed(self):
        root = self.homes["pi"]
        for relative in ("agent/sessions/key/2026-03-01T12-30-10-000Z_alpha.jsonl",
                         "tmp/work/chats/session-2026-03-01T12-30-alpha.json",
                         "tasks/alpha/ui_messages.json", "session-state/alpha/events.jsonl"):
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("{}")
            with self.subTest(path=relative):
                self.assertEqual(self.ns.generic_cli_find("pi", "alpha"), path)
            path.unlink()
        (root / "hidden").mkdir()
        target = root / "hidden/alpha.json"
        target.write_text("{}")
        try:
            (root / "sessions").symlink_to(root / "hidden", target_is_directory=True)
        except OSError:
            self.skipTest("symlinks unavailable")
        self.assertIsNone(self.ns.generic_cli_find("pi", "alpha"))
        with self.assertRaises(ob.BridgeError):
            self.ns.generic_cli_read("pi", root / "sessions/alpha.json", "pi:alpha")

    def test_symlink_transcript_is_refused(self) -> None:
        sid = "22222222-2222-4333-8444-555555555555"
        outside = self.root / "outside.jsonl"
        outside.write_text('{"role":"user","content":"outside"}\n', encoding="utf-8")
        sess_dir = self.homes["opencode"] / "sessions"
        sess_dir.mkdir(parents=True, exist_ok=True)
        link = sess_dir / f"conv_{sid}.jsonl"
        try:
            link.symlink_to(outside)
        except OSError:
            self.skipTest("symlinks unavailable")
        with self.assertRaises(ob.BridgeError):
            self.ns.read(None, None, None, None, f"opencode:{sid}")


class CodexDisambiguationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.codex_home = self.root / "codex"
        self.cwd_a = self.root / "repo-alpha"
        self.cwd_b = self.root / "repo-beta"
        self.cwd_a.mkdir()
        self.cwd_b.mkdir()
        self.ns = ob.NodeSessions(homes={"codex": self.codex_home})

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_restarted_child_clears_previous_outcome_in_both_readers(self):
        for terminal in ("task_complete", "turn_aborted", "task_aborted"):
            with self.subTest(terminal=terminal):
                data = [{"type": "session_meta", "payload": {"id": "test"}}]
                for typ, tid in (("task_started", "old"), (terminal, "old"), ("task_started", "new")):
                    data.append({"type": "event_msg", "timestamp": "2026-12-10T10:00:02Z",
                                 "payload": {"type": typ, "turn_id": tid, "reason": "old reason",
                                             "last_agent_message": "old result"}})
                path = self.codex_home / "sessions" / "multi.jsonl"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"".join((json.dumps(row) + "\n").encode() for row in data))
                folded = ob._codex_state()
                for line in path.read_bytes().splitlines():
                    ob._codex_fold(folded, line)
                self.assertEqual(folded["status"], "running")
                self.assertIsNone(folded["ended"])
                self.assertFalse(folded["text"] or folded["reason"])
                info = self.ns._codex_parse(path)["info"]
                self.assertIsNone(info["ended"])
                self.assertFalse(info["aborted"])

    def test_codex_late_completion_and_reused_cache_path_never_resolve_another_turn(self):
        path = _write_codex_rollout(
            self.codex_home, "2026/12/10/rollout-a.jsonl",
            tid="a", cwd=str(self.cwd_a), ts_iso="2026-12-10T10:00:00Z", prompt="p", reply="done")
        self.assertEqual(self.ns.codex_find(thread="a"), path)
        with path.open("a") as out:
            for typ, tid in (("task_started", "old"), ("task_complete", "old"),
                             ("task_started", "new"), ("turn_aborted", "old")):
                out.write(json.dumps({"type": "event_msg", "timestamp": "2026-12-10T10:00:02Z",
                                      "payload": {"type": typ, "turn_id": tid}}) + "\n")
        self.assertEqual(self.ns._codex_child_state(path), "running")
        self.assertEqual(self.ns.codex_read(path)["state"], "running")
        _write_codex_rollout(
            self.codex_home, "2026/12/10/rollout-a.jsonl",
            tid="b", cwd=str(self.cwd_a), ts_iso="2026-12-10T10:00:10Z", prompt="p", reply="other")
        self.assertIsNone(self.ns.codex_find(thread="a"))
        self.assertEqual(self.ns.codex_find(thread="b"), path)

    def test_equally_plausible_shared_daemon_panes_do_not_bind_by_filename(self):
        ts = "2026-12-10T10:00:00Z"
        for tid in ("a", "b"):
            path = _write_codex_rollout(
                self.codex_home, f"2026/12/10/rollout-{tid}.jsonl",
                tid=tid, cwd=str(self.cwd_a), ts_iso=ts, prompt="same task", reply="done")
        self.assertIsNone(self.ns.codex_find(str(self.cwd_a), ob._iso_ts(ts), prompt="same task"))
        self.assertEqual(self.ns.codex_find(thread="b"), path)

    def test_two_concurrent_codex_panes_in_different_cwds_bind_cleanly(self) -> None:
        tid_a = "aaaaaaaa-1111-4222-8333-444444444444"
        tid_b = "bbbbbbbb-1111-4222-8333-444444444444"
        sub_a = "cccccccc-1111-4222-8333-444444444444"
        _write_codex_rollout(
            self.codex_home,
            "2026/12/10/rollout-2026-12-10T10-00-00-a.jsonl",
            tid=tid_a,
            cwd=str(self.cwd_a),
            ts_iso="2026-12-10T10:00:05Z",
            prompt="Refactor auth middleware",
            reply="Updated alpha auth.",
        )
        _write_codex_rollout(
            self.codex_home,
            "2026/12/10/rollout-2026-12-10T10-00-01-b.jsonl",
            tid=tid_b,
            cwd=str(self.cwd_b),
            ts_iso="2026-12-10T10:00:06Z",
            prompt="Fix billing invoice totals",
            reply="Updated beta billing.",
        )
        # Spawned subagent in repo-alpha must never hijack the top-level pane binding
        _write_codex_rollout(
            self.codex_home,
            "2026/12/10/rollout-2026-12-10T10-00-02-sub.jsonl",
            tid=sub_a,
            cwd=str(self.cwd_a),
            ts_iso="2026-12-10T10:00:07Z",
            prompt="Child helper",
            reply="Child done.",
            parent=tid_a,
        )
        started = ob._iso_ts("2026-12-10T10:00:05Z") or 0.0
        pick_a = self.ns.codex_disambiguate(str(self.cwd_a), started)
        pick_b = self.ns.codex_disambiguate(str(self.cwd_b), started)
        self.assertIsNotNone(pick_a)
        self.assertIsNotNone(pick_b)
        self.assertEqual(pick_a[0], tid_a)
        self.assertEqual(pick_b[0], tid_b)

    def test_two_codex_panes_in_same_cwd_disambiguate_by_start_time_and_exclusion(self) -> None:
        tid_1 = "11111111-aaaa-4bbb-8ccc-111111111111"
        tid_2 = "22222222-aaaa-4bbb-8ccc-222222222222"
        _write_codex_rollout(
            self.codex_home,
            "2026/12/10/rollout-1.jsonl",
            tid=tid_1,
            cwd=str(self.cwd_a),
            ts_iso="2026-12-10T10:00:00Z",
            prompt="First task",
            reply="Done 1",
        )
        _write_codex_rollout(
            self.codex_home,
            "2026/12/10/rollout-2.jsonl",
            tid=tid_2,
            cwd=str(self.cwd_a),
            ts_iso="2026-12-10T10:02:00Z",
            prompt="Second task",
            reply="Done 2",
        )
        t1 = ob._iso_ts("2026-12-10T10:00:01Z") or 0.0
        t2 = ob._iso_ts("2026-12-10T10:02:02Z") or 0.0
        got1 = self.ns.codex_disambiguate(str(self.cwd_a), t1)
        got2 = self.ns.codex_disambiguate(str(self.cwd_a), t2, exclude_ids={got1[0]})
        self.assertEqual(got1[0], tid_1)
        self.assertEqual(got2[0], tid_2)


class AgentsCatalogProbeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.local_bin = self.home / ".local" / "bin"
        self.local_bin.mkdir(parents=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _make_script(self, name: str, body: str) -> Path:
        p = self.local_bin / name
        p.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
        p.chmod(p.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        return p

    @unittest.skipIf(os.name == "nt", "POSIX shell stub")
    def test_discovers_local_bin_caps_stdout_ignores_stderr_and_enforces_timeout(self) -> None:
        # 1. Normal stdout + noisy stderr + secret in output
        self._make_script(
            "claude",
            f'echo "claude 2.5.0 token={SECRET}"\nprintf "ERR_NOISE" >&2',
        )
        # 2. Oversized stdout (> 4 KB) gets bounded cleanly
        big_bin = self._make_script("codex", "python3 -c 'print(\"codex 1.0 \" + \"A\" * 9000)'")
        # 3. Timeout gets caught and reported as status=error
        slow_bin = self._make_script("agy", "sleep 2")

        env = {"PATH": ""}
        res = ob.probe_agents_catalog(home=self.home, environ=env)
        by_id = {a["id"]: a for a in res["agents"]}
        self.assertGreaterEqual(len(by_id), 15)
        self.assertEqual(by_id["claude"]["status"], "installed")
        self.assertIn("claude 2.5.0", by_id["claude"]["version"])
        self.assertNotIn(SECRET, by_id["claude"]["version"])
        self.assertNotIn("ERR_NOISE", by_id["claude"]["version"])
        self.assertEqual(by_id["claude"]["path"], "~/.local/bin/claude")
        self.assertEqual(by_id["qwen"]["status"], "missing")
        self.assertTrue(by_id["qwen"]["install"])

        st_big, ver_big = ob._probe_agent_version("codex", big_bin, timeout_s=2.0, max_bytes=4096)
        self.assertEqual(st_big, "installed")
        self.assertLessEqual(len(ver_big), 125)

        st_slow, err_slow = ob._probe_agent_version("agy", slow_bin, timeout_s=0.15)
        self.assertEqual(st_slow, "error")
        self.assertIn("timed out", err_slow)

    def test_unknown_agent_id_rejected(self) -> None:
        with self.assertRaises(ob.BridgeError):
            ob._probe_agent_version("evil-bin", Path("/bin/echo"))

    def test_bridge_catalog_caches_until_refresh(self) -> None:
        bridge = ob.Bridge(token="test", hermes_home=self.home, eager=False)
        calls = 0
        orig = ob.probe_agents_catalog

        def fake_probe():
            nonlocal calls
            calls += 1
            return {"agents": [], "checked_at": 1.0, "cached": False}

        ob.probe_agents_catalog = fake_probe
        try:
            r1 = asyncio.run(bridge.op_agents_catalog({}))
            r2 = asyncio.run(bridge.op_agents_catalog({}))
            r3 = asyncio.run(bridge.op_agents_catalog({"refresh": True}))
        finally:
            ob.probe_agents_catalog = orig
        self.assertEqual(calls, 2)
        self.assertFalse(r1["cached"])
        self.assertTrue(r2["cached"])
        self.assertFalse(r3["cached"])


class _FakeProbeProc:
    def __init__(self, output: bytes = b"0.74.1\r\n", returncode: int = 0) -> None:
        self.stdout = io.BytesIO(output)
        self._returncode = returncode

    def wait(self) -> int:
        return self._returncode

    def kill(self) -> None:
        return None


class WindowsAgentShimTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _touch_bytes(self, path: Path, content: bytes = b"") -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def test_windows_discovery_prefers_exe_cmd_bat_and_skips_extensionless_and_ps1(self) -> None:
        npm_dir = self.home / "npm"
        self._touch_bytes(npm_dir / "gemini", b"#!/bin/sh\necho posix\n")
        self._touch_bytes(npm_dir / "gemini.ps1", b"Write-Output ps1\r\n")
        gemini_cmd = self._touch_bytes(npm_dir / "gemini.cmd", b"@echo off\r\necho 0.74.1\r\n")
        self.assertEqual(ob._discover_agent_bin("gemini", [npm_dir], windows=True), gemini_cmd)

        # Precedence in same directory: .exe > .cmd > .bat
        prec_dir = self.home / "prec"
        bat = self._touch_bytes(prec_dir / "opencode.bat", b"@echo off\r\necho 1.0\r\n")
        self.assertEqual(ob._discover_agent_bin("opencode", [prec_dir], windows=True), bat)
        cmd = self._touch_bytes(prec_dir / "opencode.cmd", b"@echo off\r\necho 1.1\r\n")
        self.assertEqual(ob._discover_agent_bin("opencode", [prec_dir], windows=True), cmd)
        exe = self._touch_bytes(prec_dir / "opencode.exe", b"MZ")
        self.assertEqual(ob._discover_agent_bin("opencode", [prec_dir], windows=True), exe)

        # Missing all three returns None even when bare shim and .ps1 exist
        bare_only = self.home / "bare_only"
        self._touch_bytes(bare_only / "opencode", b"#!/bin/sh\n")
        self._touch_bytes(bare_only / "opencode.ps1", b"Write-Output ps1\r\n")
        self.assertIsNone(ob._discover_agent_bin("opencode", [bare_only], windows=True))

        # Earlier directory's .cmd beats later directory's .exe (matches sessions.rs resolve)
        early = self.home / "early"
        late = self.home / "late"
        early_cmd = self._touch_bytes(early / "codex.cmd", b"@echo off\r\n")
        self._touch_bytes(late / "codex.exe", b"MZ")
        self.assertEqual(ob._discover_agent_bin("codex", [early, late], windows=True), early_cmd)

        # Invalid program names still return None
        for bad in ("gemini.cmd", "gemini\n", "../gemini", ""):
            self.assertIsNone(ob._discover_agent_bin(bad, [npm_dir], windows=True), bad)

    def test_posix_discovery_keeps_bare_executable_only(self) -> None:
        win_only = self.home / "win_only"
        self._touch_bytes(win_only / "gemini.exe", b"MZ")
        self._touch_bytes(win_only / "gemini.cmd", b"@echo off\r\n")
        self.assertIsNone(ob._discover_agent_bin("gemini", [win_only], windows=False))

        posix_dir = self.home / "posix"
        bare = self._touch_bytes(posix_dir / "gemini", b"#!/bin/sh\necho ok\n")
        if os.name != "nt":
            bare.chmod(0o644)
            self.assertIsNone(ob._discover_agent_bin("gemini", [posix_dir], windows=False))
            bare.chmod(0o755)
        self.assertEqual(ob._discover_agent_bin("gemini", [posix_dir], windows=False), bare)

    def test_windows_cmd_uses_system_root_and_ignores_comspec(self) -> None:
        self.assertEqual(
            ob._windows_cmd({"SystemRoot": r"D:\Win", "COMSPEC": r"C:\evil\fake.exe"}),
            r"D:\Win\System32\cmd.exe",
        )
        for bad_comspec in ("", "   ", "cmd.exe /c calc", r"C:\evil\fake.exe"):
            self.assertEqual(
                ob._windows_cmd({"SystemRoot": r"D:\Win", "COMSPEC": bad_comspec}),
                r"D:\Win\System32\cmd.exe",
                bad_comspec,
            )
        for bad_root in (None, "", "Windows", r".\evil", r"\Windows", r"\\attacker\share", "C:Windows"):
            env = {} if bad_root is None else {"SystemRoot": bad_root}
            self.assertEqual(ob._windows_cmd(env), r"C:\Windows\System32\cmd.exe", repr(bad_root))
        self.assertEqual(
            ob._windows_cmd({"windir": r"D:\Win"}),
            r"D:\Win\System32\cmd.exe",
        )

    def test_windows_cmd_path_arg_escaping_and_refusals(self) -> None:
        self.assertEqual(
            ob._windows_cmd_path_arg(r"C:\Users\k\AppData\Roaming\npm\gemini.cmd"),
            r"C:\Users\k\AppData\Roaming\npm\gemini.cmd",
        )
        self.assertEqual(
            ob._windows_cmd_path_arg(r"C:\Users\Demo User\npm\gemini.cmd"),
            r"C:\Users\Demo User\npm\gemini.cmd",
        )
        self.assertEqual(
            ob._windows_cmd_path_arg(r"C:\Users\A&B\npm\gemini.cmd"),
            r"C:\Users\A^&B\npm\gemini.cmd",
        )
        self.assertEqual(
            ob._windows_cmd_path_arg(r"C:\x^y\a|b\(1)\<c>@\gemini.cmd"),
            r"C:\x^^y\a^|b\^(1^)\^<c^>^@\gemini.cmd",
        )
        self.assertEqual(
            ob._windows_cmd_path_arg(r"C:\Users\a;b\c,d\e=f\gemini.cmd"),
            r"C:\Users\a^;b\c^,d\e^=f\gemini.cmd",
        )
        for bad in (
            "",
            r"C:\Users\A & B\npm\gemini.cmd",
            r"C:\Program Files (x86)\npm\gemini.cmd",
            r"C:\a | b\gemini.cmd",
            r"C:\a ^ b\gemini.cmd",
            r"C:\%PATH%\gemini.cmd",
            r"C:\a\b%c\gemini.cmd",
            r"C:\Users\a!PATH!b\gemini.cmd",
            r'C:\Users\a"b\gemini.cmd',
            "C:\\Users\\a\nb\\gemini.cmd",
            "C:\\Users\\a\rb\\gemini.cmd",
            "C:\\Users\\a\x00b\\gemini.cmd",
            "C:\\Users\\a\tb\\gemini.cmd",
        ):
            self.assertIsNone(ob._windows_cmd_path_arg(bad), repr(bad))

    def test_probe_agent_version_wraps_cmd_and_bat_safely_on_windows(self) -> None:
        base_env = {"SystemRoot": r"C:\Windows", "COMSPEC": ""}
        for shim, expected_arg in (
            (r"C:\Users\k\AppData\Roaming\npm\gemini.cmd", r"C:\Users\k\AppData\Roaming\npm\gemini.cmd"),
            (r"C:\Users\k\AppData\Roaming\npm\GEMINI.CMD", r"C:\Users\k\AppData\Roaming\npm\GEMINI.CMD"),
            (r"C:\Users\k\AppData\Roaming\npm\opencode.bat", r"C:\Users\k\AppData\Roaming\npm\opencode.bat"),
            (r"C:\Users\A&B\npm\gemini.cmd", r"C:\Users\A^&B\npm\gemini.cmd"),
            (r"C:\Users\Demo User\npm\gemini.cmd", r"C:\Users\Demo User\npm\gemini.cmd"),
        ):
            with mock.patch.dict(ob.os.environ, base_env, clear=True), \
                    mock.patch.object(ob.subprocess, "Popen", return_value=_FakeProbeProc()) as popen:
                status, detail = ob._probe_agent_version("gemini", Path(shim), windows=True)
            self.assertEqual((status, detail), ("installed", "0.74.1"), shim)
            popen.assert_called_once()
            self.assertEqual(
                popen.call_args.args[0],
                [r"C:\Windows\System32\cmd.exe", "/d", "/c", expected_arg, "--version"],
            )
            self.assertIs(popen.call_args.kwargs["shell"], False)
            self.assertIs(popen.call_args.kwargs["stdin"], subprocess.DEVNULL)
            self.assertIs(popen.call_args.kwargs["stderr"], subprocess.DEVNULL)

        for unsafe in (
            r"C:\Users\A & B\npm\gemini.cmd",
            r"C:\%PATH%\gemini.cmd",
            r"C:\Users\a!VAR!b\gemini.cmd",
            r'C:\Users\a"b\gemini.cmd',
            "C:\\Users\\a\nb\\gemini.bat",
            r"C:\Users\demo\AppData\Local\Temp\tmp-long-temp-directory-name-for-truncation\A & echo PWNED\gemini.cmd",
        ):
            with mock.patch.dict(ob.os.environ, base_env, clear=True), \
                    mock.patch.object(ob.subprocess, "Popen") as popen:
                status, detail = ob._probe_agent_version("gemini", Path(unsafe), windows=True)
            self.assertEqual(status, "error", repr(unsafe))
            self.assertIn("unsafe path", detail)
            self.assertNotIn("PWNED", detail)
            self.assertNotIn("tmp-long-temp-directory-name-for-truncation", detail)
            popen.assert_not_called()

        exe = r"C:\Users\A & B\opencode.exe"
        with mock.patch.dict(ob.os.environ, base_env, clear=True), \
                mock.patch.object(ob.subprocess, "Popen", return_value=_FakeProbeProc(b"1.19.6\r\n")) as popen:
            status, detail = ob._probe_agent_version("opencode", Path(exe), windows=True)
        self.assertEqual((status, detail), ("installed", "1.19.6"))
        self.assertEqual(popen.call_args.args[0], [exe, "--version"])
        self.assertIs(popen.call_args.kwargs["shell"], False)

        # Non-Windows invokes even a .cmd path directly without cmd.exe
        posix_cmd = Path("/tmp/npm/gemini.cmd")
        with mock.patch.object(ob.subprocess, "Popen", return_value=_FakeProbeProc(b"0.74.1\n")) as popen:
            status, detail = ob._probe_agent_version("gemini", posix_cmd, windows=False)
        self.assertEqual((status, detail), ("installed", "0.74.1"))
        self.assertEqual(popen.call_args.args[0], [str(posix_cmd), "--version"])

    @unittest.skipUnless(os.name == "nt", "Windows cmd.exe shim execution")
    def test_windows_live_catalog_and_cmd_shim_execution(self) -> None:
        npm_dir = self.home / "npm"
        self._touch_bytes(npm_dir / "gemini", b"#!/bin/sh\necho wrong\n")
        self._touch_bytes(npm_dir / "gemini.ps1", b"Write-Output wrong\r\n")
        gemini_cmd = self._touch_bytes(npm_dir / "gemini.cmd", b"@echo off\r\necho 0.74.1\r\n")
        self._touch_bytes(npm_dir / "opencode", b"#!/bin/sh\necho wrong\n")
        opencode_cmd = self._touch_bytes(npm_dir / "opencode.cmd", b"@echo off\r\necho 1.19.6\r\n")

        env = {"PATH": str(npm_dir), "SystemRoot": os.environ.get("SystemRoot", r"C:\Windows")}
        res = ob.probe_agents_catalog(home=self.home, environ=env)
        by_id = {a["id"]: a for a in res["agents"]}
        self.assertEqual(by_id["gemini"]["status"], "installed")
        self.assertEqual(by_id["gemini"]["version"], "0.74.1")
        self.assertEqual(Path(by_id["gemini"]["path"]), gemini_cmd)
        self.assertEqual(by_id["opencode"]["status"], "installed")
        self.assertEqual(by_id["opencode"]["version"], "1.19.6")
        self.assertEqual(Path(by_id["opencode"]["path"]), opencode_cmd)

        for rel, agent_id, version in (
            (Path("Demo User") / "npm" / "gemini.cmd", "gemini", "0.74.1"),
            (Path("A&B") / "npm" / "gemini.cmd", "gemini", "0.74.1"),
            (Path("a;b") / "npm" / "gemini.cmd", "gemini", "0.74.1"),
            (Path("batbin") / "opencode.bat", "opencode", "1.19.6"),
        ):
            shim = self._touch_bytes(self.home / rel, f"@echo off\r\necho {version}\r\n".encode("ascii"))
            status, detail = ob._probe_agent_version(agent_id, shim)
            self.assertEqual((status, detail), ("installed", version), str(rel))

        unsafe_shim = self._touch_bytes(
            self.home / "A & echo PWNED" / "gemini.cmd",
            b"@echo off\r\necho PWNED\r\n",
        )
        status, detail = ob._probe_agent_version("gemini", unsafe_shim)
        self.assertEqual(status, "error")
        self.assertIn("unsafe path", detail)
        self.assertNotIn("PWNED", detail)


if __name__ == "__main__":
    unittest.main()
