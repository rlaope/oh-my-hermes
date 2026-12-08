import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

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
