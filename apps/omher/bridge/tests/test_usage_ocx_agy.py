import importlib.util
import json
import sys
import tempfile
import unittest
from contextlib import chdir
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

BRIDGE_PATH = Path(__file__).resolve().parents[1] / "omher_bridge.py"
spec = importlib.util.spec_from_file_location("omher_bridge_ocx_test", BRIDGE_PATH)
assert spec and spec.loader
ob = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = ob
spec.loader.exec_module(ob)


class TestUsageOcxAndAgy(unittest.TestCase):
    def setUp(self):
        ob._CLI_USAGE_CACHE.clear()

    def _home(self) -> Path:
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        return Path(td.name)

    def test_windows_agy_auto_refresh_uses_a_hidden_console_and_local_skips_the_probe(self):
        home = self._home()
        now = 1796695000.0
        exe = r"C:\Program Files\Antigravity\agy.exe"
        startup = SimpleNamespace(dwFlags=0x40, wShowWindow=1)
        cli = mock.Mock(wraps=ob.subprocess, DEVNULL=ob.subprocess.DEVNULL, CREATE_NEW_CONSOLE=0x10,
                        STARTF_USESHOWWINDOW=1, SW_HIDE=0)
        cli.STARTUPINFO = mock.Mock(return_value=startup)
        cli.run.return_value = SimpleNamespace(returncode=0, stdout=json.dumps({
            "groups": [{"buckets": [{"window": "weekly", "remaining_fraction": 0.82}]}],
        }))

        def read(source, elapsed):
            return ob.read_usage(home, now=now + elapsed, which=lambda c: exe if c == "agy" else None,
                                 with_accounts=False, with_api=False, sources={"agy": source}, allow_cli=True)

        with mock.patch.object(ob.sys, "platform", "win32"), mock.patch.object(ob, "subprocess", cli):
            self.assertEqual(read("auto", 0)["providers"][0]["windows"][0]["used_percent"], 18.0)
            read("auto", 30)
            self.assertEqual(cli.run.call_count, 1)
            read("auto", 61)
            read("local", 122)
            self.assertEqual(cli.run.call_count, 2)
        for args, kwargs in cli.run.call_args_list:
            self.assertEqual(args, ([exe, "usage", "--json"],))
            self.assertEqual(kwargs["creationflags"], cli.CREATE_NEW_CONSOLE)
            self.assertEqual(kwargs["startupinfo"].dwFlags, 0x40 | cli.STARTF_USESHOWWINDOW)
            self.assertEqual(kwargs["startupinfo"].wShowWindow, cli.SW_HIDE)
            self.assertIs(kwargs["stdin"], ob.subprocess.DEVNULL)
            self.assertTrue(kwargs["capture_output"])
            self.assertFalse(kwargs.get("shell"))
            self.assertEqual(kwargs["timeout"], 10.0)

    def test_other_quota_probes_keep_their_launch_options(self):
        for platform, kind in (("linux", "agy"), ("darwin", "agy"), ("win32", "ocx")):
            with self.subTest(platform=platform, kind=kind), mock.patch.object(ob.sys, "platform", platform), \
                    mock.patch.object(ob.subprocess, "CREATE_NO_WINDOW", 0x08000000, create=True), \
                    mock.patch.object(ob.subprocess, "run") as run:
                run.return_value = SimpleNamespace(returncode=0, stdout="{}")
                ob._run_usage_cli(kind, f"{platform}/{kind}", 0)
                self.assertNotIn("startupinfo", run.call_args.kwargs)
                if platform == "win32":
                    self.assertEqual(run.call_args.kwargs["creationflags"], 0x08000000)
                else:
                    self.assertNotIn("creationflags", run.call_args.kwargs)

    @unittest.skipUnless(sys.platform == "win32", "uses the native Windows console API")
    def test_windows_quota_launcher_and_child_share_a_hidden_console(self):
        # Stand in for agy.exe with python.exe. The fixed argv runs the file named
        # usage, whose second process deliberately uses default launch options.
        with chdir(self._home()):
            Path("usage").write_text("""
import ctypes, json, subprocess, sys
get_window = ctypes.windll.kernel32.GetConsoleWindow
get_window.restype = ctypes.c_void_p
window = get_window()
visible = ctypes.windll.user32.IsWindowVisible(ctypes.c_void_p(window))
if sys.argv[1] == "--json":
    child = json.loads(subprocess.check_output([sys.executable, "usage", "--child"]))
    print(json.dumps({"launcher": [window, visible], "child": child}))
else:
    print(json.dumps([window, visible]))
""", encoding="utf-8")
            observed = ob._run_usage_cli("agy", sys.executable, 0)
        self.assertTrue(observed["launcher"][0])
        self.assertEqual(observed["launcher"][1], 0)
        self.assertEqual(observed["child"], observed["launcher"])

    def test_ocx_account_pool_codex_and_claude_with_rate_limit_and_reauth(self):
        now = 1796695000.0
        h = self._home()
        calls: list[tuple[str, list[str]]] = []

        ocx_payload = {
            "accounts": [
                {
                    "id": "codex-1",
                    "provider": "openai",
                    "email": "alice@example.com",
                    "active": True,
                    "quota": {
                        "fiveHourPercent": 42,
                        "fiveHourResetAt": int((now + 3600) * 1000),
                        "weeklyPercent": 61,
                        "weeklyResetAt": int((now + 86400 * 3) * 1000),
                    },
                },
                {
                    "id": "codex-2",
                    "provider": "openai",
                    "email": "bob@example.com",
                    "paused": True,
                    "quota": {"weeklyPercent": 15},
                },
                {
                    "id": "claude-1",
                    "provider": "anthropic",
                    "email": "c1@example.com",
                    "active": True,
                    "health": "rate_limited",
                    "quota": {
                        "fiveHourPercent": 100,
                        "fiveHourResetAt": int((now + 7200) * 1000),
                        "weeklyPercent": 58,
                        "weeklyResetAt": int((now + 86400 * 5) * 1000),
                    },
                },
                {
                    "id": "claude-2",
                    "provider": "anthropic",
                    "email": "c2@example.com",
                    "needsReauth": True,
                },
            ]
        }

        def fake_run(exe: str, args: list[str]):
            calls.append((exe, args))
            if "ocx" in exe:
                return ocx_payload
            return None

        res = ob.read_usage(
            h,
            now=now,
            which=lambda c: f"/usr/local/bin/{c}" if c in ("ocx", "codex", "claude") else None,
            with_accounts=False,
            with_api=False,
            run_cli=fake_run,
        )
        # Never pass --refresh implicitly!
        self.assertEqual(calls, [("/usr/local/bin/ocx", ["account", "list", "--quota", "--json"])])
        by_id = {p["id"]: p for p in res["providers"]}

        codex = by_id["codex"]
        self.assertEqual(codex["source"], "ocx")
        self.assertEqual(codex["state"], "ok")
        self.assertEqual(codex["available_sources"], ["local", "ocx"])
        self.assertEqual([(w["label"], w["used_percent"]) for w in codex["windows"]], [("5 hours", 42.0), ("Weekly", 61.0)])
        self.assertEqual(len(codex["accounts"]), 2)
        self.assertEqual(codex["accounts"][0]["email"], "alice@example.com")
        self.assertTrue(codex["accounts"][0]["active"])
        self.assertEqual(codex["accounts"][1]["state"], "paused")

        claude = by_id["claude"]
        self.assertEqual(claude["source"], "ocx")
        self.assertEqual(claude["state"], "limited")
        self.assertEqual(claude["windows"][0]["used_percent"], 100.0)
        self.assertEqual(claude["windows"][0]["resets_at"], now + 7200)
        self.assertEqual([a["state"] for a in claude["accounts"]], ["limited", "reauth"])

    def test_source_preference_switches_between_local_and_ocx(self):
        now = 1794300000.0
        h = self._home()
        rollout = h / ".codex/sessions/2026/11/03/rollout-a.jsonl"
        rollout.parent.mkdir(parents=True, exist_ok=True)
        rollout.write_text(
            json.dumps({
                "timestamp": "2026-11-04T02:33:18.000Z",
                "type": "event_msg",
                "payload": {
                    "type": "token_count",
                    "rate_limits": {
                        "primary": {"used_percent": 15.0, "window_minutes": 10080, "resets_at": 1794331456},
                        "secondary": None,
                        "plan_type": "pro",
                    },
                },
            }) + "\n",
            encoding="utf-8",
        )
        ocx_payload = [
            {"provider": "openai", "email": "pool@example.com", "active": True, "quota": {"weeklyPercent": 88, "weeklyResetAt": int((now + 86400) * 1000)}}
        ]

        res_local = ob.read_usage(
            h,
            now=now,
            which=lambda c: f"/bin/{c}" if c in ("ocx", "codex") else None,
            with_accounts=False,
            with_api=False,
            sources={"codex": "local"},
            run_cli=lambda exe, args: ocx_payload if "ocx" in exe else None,
        )
        codex_local = res_local["providers"][0]
        self.assertEqual(codex_local["source"], "local")
        self.assertEqual(codex_local["available_sources"], ["local", "ocx"])
        self.assertEqual(codex_local["windows"][0]["used_percent"], 15.0)

        res_ocx = ob.read_usage(
            h,
            now=now,
            which=lambda c: f"/bin/{c}" if c in ("ocx", "codex") else None,
            with_accounts=False,
            with_api=False,
            sources={"codex": "ocx"},
            run_cli=lambda exe, args: ocx_payload if "ocx" in exe else None,
        )
        codex_ocx = res_ocx["providers"][0]
        self.assertEqual(codex_ocx["source"], "ocx")
        self.assertEqual(codex_ocx["windows"][0]["used_percent"], 88.0)

    def test_agy_cli_quota_merges_groups_with_local_activity_and_drops_epoch_zero(self):
        now = 1796695000.0
        h = self._home()
        agy_payload = {
            "status": "SUCCESS",
            "command": {
                "name": "usage",
                "data": {
                    "groups": [
                        {
                            "name": "Gemini Models",
                            "buckets": [
                                {"id": "gemini-weekly", "window": "weekly", "remaining_fraction": 0.82, "reset_time": "2026-12-12T22:26:13Z"},
                                {"id": "gemini-5h", "window": "5h", "remaining_fraction": 0.05, "reset_time": "2026-12-08T02:54:55Z"},
                            ],
                        },
                        {
                            "name": "Claude and GPT models",
                            "buckets": [
                                {"id": "3p-weekly", "window": "weekly", "remaining_fraction": 1, "reset_time": "1970-01-01T00:00:00Z"},
                            ],
                        },
                    ]
                },
            },
        }
        res = ob.read_usage(
            h,
            now=now,
            which=lambda c: "/usr/local/bin/agy" if c == "agy" else None,
            with_accounts=False,
            with_api=False,
            run_cli=lambda exe, args: agy_payload if "agy" in exe else None,
        )
        agy = res["providers"][0]
        self.assertEqual(agy["id"], "agy")
        self.assertEqual(agy["source"], "cli")
        self.assertEqual(agy["state"], "near")
        self.assertEqual(agy["windows"][0]["label"], "Gemini Models · 5 hours")
        self.assertEqual(agy["windows"][0]["used_percent"], 95.0)
        self.assertEqual(agy["windows"][1]["label"], "Gemini Models · Weekly")
        self.assertEqual(agy["windows"][1]["used_percent"], 18.0)
        self.assertEqual(agy["windows"][2]["label"], "Claude and GPT models · Weekly")
        self.assertEqual(agy["windows"][2]["used_percent"], 0.0)
        self.assertNotIn("resets_at", agy["windows"][2])

    def test_ocx_drops_token_like_identities_and_handles_malformed_json_gracefully(self):
        now = 1796695000.0
        h = self._home()
        # Token-shaped string in email/label must be scrubbed.
        payload = [{"provider": "openai", "email": "sk-proj-1234567890abcdef", "label": "work", "quota": {"weeklyPercent": 20}}]
        res = ob.read_usage(
            h,
            now=now,
            which=lambda c: "/bin/ocx" if c == "ocx" else None,
            with_accounts=False,
            with_api=False,
            run_cli=lambda exe, args: payload,
        )
        self.assertEqual(res["providers"][0]["accounts"][0]["email"], "")
        self.assertEqual(res["providers"][0]["accounts"][0]["label"], "work")

        # Malformed JSON falls back to connected when CLI is on PATH.
        res_bad = ob.read_usage(
            h,
            now=now,
            which=lambda c: f"/bin/{c}" if c in ("ocx", "agy") else None,
            with_accounts=False,
            with_api=False,
            run_cli=lambda exe, args: "{bad json",
        )
        self.assertEqual(res_bad["providers"], [{"id": "agy", "windows": [], "state": "connected", "source_mtime": None}])


if __name__ == "__main__":
    unittest.main()
