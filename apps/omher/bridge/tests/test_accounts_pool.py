"""A bot's credential pool (BOUNDARY rule 73): Hermes' own `hermes -p <bot> auth list`, read line by line. Only
headers, rows and free-tier lines are kept; notes, the external-logins notice and an interrupted update's recovery lines
are dropped, and nothing token-shaped leaves the bridge. The op tests use a temp Hermes home and a fake runner; no real
Hermes runs here."""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import omher_bridge as ob  # noqa: E402

FIX = HERE / "fixtures" / "auth-list"
NOW = 1_800_000_000.0
TOKEN_SHAPES = ("sk-", "eyJ", "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA")


def fixture(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


class Parser(unittest.TestCase):
    def test_the_measured_v0233_output(self):
        for name in ("auth-list-default-v0233.txt", "auth-list-kami-v0233.txt"):
            out = ob.parse_auth_list(fixture(name), NOW)
            self.assertEqual(out["free"], [])
            self.assertEqual([p["id"] for p in out["providers"]], ["openai-codex", "openrouter"])
            codex, router = out["providers"]
            self.assertEqual(codex["credentials"], [
                {"n": 1, "label": "device_code", "auth_type": "oauth", "entry_id": "b770dd", "priority": 1,
                 "source": "device_code", "current": True, "status": "ok"},
                {"n": 2, "label": "openai-codex-oauth-3", "auth_type": "oauth", "entry_id": "2bd9d5", "priority": 2,
                 "source": "device_code", "current": False, "status": "ok"},
            ])
            self.assertEqual([(c["label"], c["source"], c["current"]) for c in router["credentials"]],
                             [("OPENROUTER_API_KEY", "env:OPENROUTER_API_KEY", False), ("openrouter-stealth", "manual", True)])

    def test_notes_notice_and_update_recovery_lines_are_dropped(self):
        out = ob.parse_auth_list(fixture("auth-list-preamble-v0233.txt"), NOW)
        self.assertEqual(out, ob.parse_auth_list(fixture("auth-list-default-v0233.txt"), NOW))
        text = json.dumps(out)
        for gone in ("Restarting", "Could not restart", "Recover", "note", "consolidated", "External CLI", "adopt"):
            self.assertNotIn(gone, text)

    def test_v0235_statuses_free_tier_and_token_shaped_labels(self):
        out = ob.parse_auth_list(fixture("auth-list-v0235-handmade.txt"), NOW)
        self.assertEqual(out["free"], [{"id": "nous", "label": "Nous · free tier"}])
        ids = [p["id"] for p in out["providers"]]
        self.assertEqual(ids, ["anthropic", "openai-codex", "openrouter"])
        anth = out["providers"][0]["credentials"]
        # exhausted with a retry window: the wait Hermes printed, and when that is
        self.assertEqual(anth[0]["status"], "exhausted")
        self.assertEqual(anth[0]["retry_at_text"], "2h 14m")
        self.assertEqual(anth[0]["retry_at"], NOW + 2 * 3600 + 14 * 60)
        self.assertEqual(anth[0]["reason"], "rate-limited usage_limit (429)")
        self.assertTrue(anth[0]["current"])
        # dead: Hermes says re-auth may be required; no retry window
        self.assertEqual(anth[1]["status"], "dead")
        self.assertNotIn("retry_at", anth[1])
        self.assertEqual(anth[1]["source"], "claude_code")
        # an env row keeps its source so the page can say "set in environment"
        self.assertEqual(anth[2]["source"], "env:ANTHROPIC_API_KEY")
        # a label that is a key: the key is dropped, the row stays
        self.assertEqual(anth[3]["label"], "")
        self.assertEqual(anth[3]["entry_id"], "9f8e7d")
        codex = out["providers"][1]["credentials"]
        self.assertEqual((codex[0]["status"], codex[0]["retry_at_text"], codex[0]["retry_at"]),
                         ("exhausted", "3d 4h", NOW + 3 * 86400 + 4 * 3600))
        self.assertEqual((codex[1]["status"], codex[1]["retry_at_text"]), ("exhausted", "0s"))
        # a JWT-shaped label is dropped too
        self.assertEqual(out["providers"][2]["credentials"][0]["label"], "")
        text = json.dumps(out)
        for shape in TOKEN_SHAPES:
            self.assertNotIn(shape, text, shape)

    def test_token_shaped_text_is_dropped_from_every_field(self):
        hexrun, b64 = "a" * 40, "Zm9vYmFy" * 5
        out = ob.parse_auth_list(
            f"anthropic (1 credentials):\n  #1  me-{hexrun} oauth   id={b64} priority=0 manual:sk-ant-xyz "
            f"rate-limited {hexrun} (5m left) ←\n", NOW)
        row = out["providers"][0]["credentials"][0]
        self.assertEqual(row["label"], "")  # `-` joins the run: the whole word goes
        self.assertEqual(row["entry_id"], "")  # not Hermes' plain id: never sent on to `auth remove`
        self.assertEqual(row["source"], "manual:")
        self.assertEqual(row["reason"], "rate-limited")
        for shape in (hexrun, b64, "sk-"):
            self.assertNotIn(shape, json.dumps(out))
        self.assertEqual(ob.pool_text("eyJabc.def"), "")
        self.assertEqual(ob.pool_text("work sk-proj-123 account"), "work account")
        self.assertEqual(ob.pool_text("短い label"), "短い label")

    def test_rows_outside_a_header_and_odd_lines_are_ignored(self):
        out = ob.parse_auth_list(
            "  #1  stray                oauth   id=aaaaaa priority=0 manual\n"
            "warning: something\n"
            "note: x\n  indented note\n"
            "openrouter (1 credentials):\n"
            "  #1  ok                   api_key id=bbbbbb priority=0 manual\n"
            "garbage line here\n"
            "  #2  after-garbage        api_key id=cccccc priority=1 manual\n"
            "\x1b[31mopenai (1 credentials):\x1b[0m\n"
            "  #1  coloured             api_key id=dddddd priority=0 manual\n", NOW)
        self.assertEqual([(p["id"], [c["label"] for c in p["credentials"]]) for p in out["providers"]],
                         [("openrouter", ["ok"]), ("openai", ["coloured"])])
        self.assertEqual(out["free"], [])
        # CRLF output (Windows) reads the same
        crlf = ob.parse_auth_list(fixture("auth-list-default-v0233.txt").replace("\n", "\r\n"), NOW)
        self.assertEqual(crlf, ob.parse_auth_list(fixture("auth-list-default-v0233.txt"), NOW))

    def test_an_unknown_status_is_kept_as_unknown(self):
        out = ob.parse_auth_list("x (1 credentials):\n  #1  a                    oauth   id=abcdef priority=0 manual weird thing\n", NOW)
        self.assertEqual(out["providers"][0]["credentials"][0]["status"], "unknown")


class Argv(unittest.TestCase):
    def test_one_fixed_argv(self):
        self.assertEqual(ob.pool_list_argv("/h", "kami"), ["/h", "-p", "kami", "auth", "list"])
        for bad in ("", "Kami", "-p", "--all", "a b", "x;y", "../x", None, 3):
            with self.assertRaises(ValueError):
                ob.pool_list_argv("/h", bad)


class Op(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.home = root / "hermes"
        self.user = root / "user"
        prof = self.home / "profiles" / "kami"
        prof.mkdir(parents=True)
        (self.home / "config.yaml").write_text("model:\n  provider: anthropic\n  default: claude-opus-5-5\n", encoding="utf-8")
        (prof / "config.yaml").write_text(
            "model:\n  provider: claude-proxy\n  default: claude-opus-5-5\n"
            "providers:\n  claude-proxy:\n    base_url: http://127.0.0.1:8317/v1\n", encoding="utf-8")
        cpa = self.user / ".cli-proxy-api"
        cpa.mkdir(parents=True)
        (cpa / "config.yaml").write_text("port: 8317\n", encoding="utf-8")
        for email in ("a@example.com", "b@example.com"):
            (cpa / f"claude-{email}.json").write_text("{}", encoding="utf-8")
        self.bridge = ob.Bridge(token="t", hermes_home=self.home)
        self.runs = []
        self.answer = (0, fixture("auth-list-default-v0233.txt"))
        patches = [mock.patch.object(ob, "run_hermes_pool_list", self.fake),
                   mock.patch.object(ob, "hermes_path", lambda *a, **k: "/stub/hermes"),
                   mock.patch.object(ob, "hermes_version", lambda: "0.23.3"),
                   mock.patch.object(ob.Path, "home", lambda: self.user)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self._tmp.cleanup)

    def fake(self, hermes, bot, home, timeout):
        self.runs.append((hermes, bot, Path(home), timeout))
        return self.answer

    def op(self, **p):
        return asyncio.run(self.bridge.op_accounts_pool(p))

    def test_reads_the_pool_with_one_run(self):
        out = self.op(bot="kami")
        self.assertEqual(self.runs, [("/stub/hermes", "kami", self.home, ob.POOL_TIMEOUT)])
        self.assertEqual(ob.POOL_TIMEOUT, 10.0)
        self.assertEqual((out["bot"], out["provider"], out["via_cpa"], out["version"]), ("kami", "claude-proxy", True, "0.23.3"))
        self.assertEqual([p["id"] for p in out["providers"]], ["openai-codex", "openrouter"])
        self.assertNotIn("error", out)

    def test_the_default_bot_on_anthropic_is_not_via_cpa(self):
        out = self.op(bot="default")
        self.assertEqual((out["provider"], out["via_cpa"]), ("anthropic", False))

    def test_an_unknown_profile_is_refused_before_anything_runs(self):
        for bad in ("nobody", "", None, "../kami", "kami;rm"):
            with self.assertRaises(ob.BridgeError) as cm:
                self.op(bot=bad)
            self.assertIn(cm.exception.code, ("unknown_bot", "bad_request"))
        self.assertEqual(self.runs, [])

    def test_a_failed_or_slow_run_says_so_with_no_rows(self):
        self.answer = (1, "✗ Error: something sk-leaked-0123456789abcdef0123456789abcdef broke")
        out = self.op(bot="kami")
        self.assertEqual((out["providers"], out["free"]), ([], []))
        self.assertNotIn("sk-", out["error"])
        self.assertNotIn("0123456789abcdef0123456789abcdef", out["error"])
        self.answer = (None, "")
        self.assertEqual(self.op(bot="kami")["error"], "Hermes did not answer in time")

    def test_no_hermes(self):
        with mock.patch.object(ob, "hermes_path", lambda *a, **k: None):
            with self.assertRaises(ob.BridgeError) as cm:
                self.op(bot="kami")
        self.assertEqual(cm.exception.code, "no_hermes")

    def test_a_peer_bot_is_refused(self):
        self.assertIn("accounts.pool", ob.PEER_REFUSED)
        self.assertNotIn("accounts.pool", ob.PEER_FORWARD)

    def test_via_cpa_reads_only_the_named_routes(self):
        prof = self.home / "profiles" / "kami"
        cases = [
            ("model:\n  provider: claude-proxy\n  base_url: http://localhost:8317/v1\n", True),
            ("model:\n  provider: claude-proxy\ncustom_providers:\n  - name: claude-proxy\n    base_url: http://127.0.0.1:8317/v1\n", True),
            ("model:\n  provider: claude-proxy\nproviders:\n  claude-proxy:\n    base_url: https://apis.example.com:8317/v1\n", False),
            ("model:\n  provider: claude-proxy\nproviders:\n  claude-proxy:\n    base_url: http://127.0.0.1:9999/v1\n", False),
            ("model:\n  provider: og\n  base_url: http://127.0.0.1:8317/v1\n", False),
        ]
        for text, want in cases:
            (prof / "config.yaml").write_text(text, encoding="utf-8")
            self.assertEqual(ob.via_cpa(prof, "claude-proxy", self.user), want, text)
        # no CLIProxyAPI logins listed: never via CPA
        for f in (self.user / ".cli-proxy-api").glob("claude-*.json"):
            f.unlink()
        (prof / "config.yaml").write_text(cases[0][0], encoding="utf-8")
        self.assertFalse(ob.via_cpa(prof, "claude-proxy", self.user))


class CpaConfig(unittest.TestCase):
    """Rules 18 and 73: `cpa_config` is the one reader of CLIProxyAPI's `config.yaml`; it keeps only `auth_dir` and
    `port` and clears what it parsed, so a key stored in that file never leaves it."""

    MARK = "synthetic-review-marker"

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.user = Path(self._tmp.name)
        self.cpa = self.user / ".cli-proxy-api"
        self.cpa.mkdir()

    def read(self, text: str):
        (self.cpa / "config.yaml").write_text(text, encoding="utf-8")
        parsed: list = []
        real = ob._yaml_safe_load

        def keep(t):
            parsed.append(real(t))
            return parsed[-1]

        with mock.patch.object(ob, "_yaml_safe_load", side_effect=keep), self.assertNoLogs(level="DEBUG"):
            out = ob.cpa_config(self.user)
        return out, parsed

    def test_a_config_with_api_keys_yields_only_auth_dir_and_port(self):
        out, parsed = self.read(f"server: {{port: 8317}}\nauth-dir: ~/cpa-auth\napi-keys: [{self.MARK}]\n"
                                f"management:\n  secret-key: {self.MARK}\n")
        self.assertEqual(out, {"auth_dir": self.user / "cpa-auth", "port": 8317})
        self.assertNotIn(self.MARK, json.dumps(out, default=str))
        self.assertEqual(parsed, [{}])  # parsed once, then cleared: nothing else is held
        self.assertNotIn(str(self.cpa / "config.yaml"), ob._YAML_CACHE)  # never through the shared cache

    def test_each_value_is_checked(self):
        cases = [
            ("oauth:\n  auth-dir: /srv/cpa\nport: 9000\n", {"auth_dir": Path("/srv/cpa"), "port": 9000}),
            ("port: true\nauth-dir: 7\n", {"auth_dir": self.cpa, "port": None}),
            ("server: {port: 70000}\n", {"auth_dir": self.cpa, "port": None}),
            ("server: {port: '8317'}\n", {"auth_dir": self.cpa, "port": None}),
            ("- not a mapping\n", {"auth_dir": self.cpa, "port": None}),
            ("key: [unclosed\n", {"auth_dir": self.cpa, "port": None}),
        ]
        for text, want in cases:
            self.assertEqual(self.read(text)[0], want, text)
        (self.cpa / "config.yaml").unlink()
        self.assertEqual(ob.cpa_config(self.user), {"auth_dir": None, "port": None})

    def test_it_is_the_only_reader(self):
        src = (HERE.parent / "omher_bridge.py").read_text(encoding="utf-8")
        self.assertEqual(src.count('".cli-proxy-api" / "config.yaml"'), 1)
        self.assertNotIn("def cpa_port", src)
        (self.cpa / "config.yaml").write_text(f"port: 8317\napi-keys: [{self.MARK}]\n", encoding="utf-8")
        (self.cpa / "claude-a@example.com.json").write_text("{}", encoding="utf-8")
        with mock.patch.object(ob, "cpa_config", wraps=ob.cpa_config) as spy:
            self.assertEqual(ob.cpa_names(self.user), ["claude-a@example.com.json"])
            prof = self.user / "prof"
            prof.mkdir()
            (prof / "config.yaml").write_text("model:\n  provider: p\n  base_url: http://127.0.0.1:8317/v1\n", encoding="utf-8")
            self.assertTrue(ob.via_cpa(prof, "p", self.user))
        self.assertEqual(spy.call_count, 2)  # one read per question asked, each through cpa_config


if __name__ == "__main__":
    unittest.main()
