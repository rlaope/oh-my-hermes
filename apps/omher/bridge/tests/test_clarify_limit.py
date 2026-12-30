"""How long a bot's question waits for an answer (BOUNDARY rule 123): read from the profile's config.yaml as Hermes reads
it, and set through one fixed `hermes -p <bot> config set agent.clarify_timeout <seconds>`. The op tests use a temp Hermes
home and a fake runner; the real run (`RealHermes`) uses a scratch profile in a temp Hermes home, never a real profile."""
from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import omher_bridge as ob  # noqa: E402

BOT = "demo-bot"


class Ops(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name) / "hermes"
        self.config = self.home / "profiles" / BOT / "config.yaml"
        self.config.parent.mkdir(parents=True)
        for path in (self.home / "config.yaml", self.config):
            path.write_text("model:\n  default: gpt-6.1-sol\n  provider: openai\n", encoding="utf-8")
        self.bridge = ob.Bridge(token="t", hermes_home=self.home)
        self.runs: list[tuple] = []
        self.answer: tuple = (0, "")
        self.store = True
        for m in (mock.patch.object(ob, "run_hermes_clarify_limit", self.fake),
                  mock.patch.object(ob, "hermes_path", lambda *a, **k: "/stub/hermes")):
            m.start()
            self.addCleanup(m.stop)

    def fake(self, hermes, bot, seconds, home, timeout):
        self.runs.append((hermes, bot, seconds, Path(home), timeout))
        if self.store:
            self.config.write_text(f"agent:\n  clarify_timeout: {seconds}\n", encoding="utf-8")
        return self.answer

    def op(self, name: str, **p):
        return asyncio.run(getattr(self.bridge, f"op_clarify_{name}")({"bot": BOT, **p}))

    def refused(self, code: str, **p) -> None:
        with self.assertRaises(ob.BridgeError) as cm:
            self.op("limit_set", **p)
        self.assertEqual(cm.exception.code, code, cm.exception.message)

    def test_each_choice_is_one_run_and_the_time_is_read_back(self):
        self.assertEqual(self.op("limit"), {"seconds": 90, "old": False})
        for seconds in (300, 900, 0, 90):
            self.assertEqual(self.op("limit_set", seconds=seconds), {"outcome": "ok", "seconds": seconds, "old": False})
            self.assertEqual(self.op("limit"), {"seconds": seconds, "old": False})
        self.assertEqual(self.runs, [("/stub/hermes", BOT, n, self.home, 60.0) for n in (300, 900, 0, 90)])

    def test_no_other_number_and_no_other_field_reaches_hermes(self):
        for seconds in (1, -1, 90.0, True, False, "90", "0; x", None, [90]):
            self.refused("bad_request", seconds=seconds)
        self.assertEqual(self.runs, [])
        for bad in ("-h", "a b", "", None):
            with self.assertRaises(ValueError):
                ob.clarify_limit_argv("/h", bad, 90)
        with self.assertRaises(ValueError):
            ob.clarify_limit_argv("/h", BOT, 91)
        self.op("limit_set", seconds=300, key="model.default", value="x")
        self.assertEqual(self.runs, [("/stub/hermes", BOT, 300, self.home, 60.0)])
        self.assertEqual(ob.clarify_limit_argv("/h", BOT, 0), ["/h", "-p", BOT, "config", "set", "agent.clarify_timeout", "0"])

    def test_the_older_entry_wins_and_nothing_runs(self):
        self.config.write_text("clarify:\n  timeout: 120\nagent:\n  clarify_timeout: 300\n", encoding="utf-8")
        self.assertEqual(self.op("limit"), {"seconds": 120, "old": True})
        self.refused("older_key", seconds=900)
        self.config.write_text("clarify:\n  timeout: 0\n", encoding="utf-8")
        self.assertEqual(self.op("limit"), {"seconds": 0, "old": True})
        self.assertEqual(self.runs, [])

    def test_a_config_that_does_not_parse_is_said(self):
        self.config.write_text("a: [", encoding="utf-8")
        self.refused("unreadable", seconds=300)
        with self.assertRaises(ob.BridgeError) as cm:
            self.op("limit")
        self.assertEqual(cm.exception.code, "unreadable")
        self.assertEqual(self.runs, [])

    def test_the_file_decides_and_hermes_words_are_shown(self):
        self.store = False
        for answer, line in (((1, "managed by your organization"), "managed by your organization"),
                             ((None, ""), "did not finish in 60 seconds"), ((0, ""), "reads another time")):
            self.answer = answer
            got = self.op("limit_set", seconds=300)
            self.assertEqual((got["outcome"], got["seconds"]), ("failed", 90))
            self.assertIn(line, got["line"])

    def test_a_dropped_request_keeps_the_bot_taken_until_hermes_ends(self):
        import threading

        go, began = threading.Event(), threading.Event()
        write = self.fake

        def slow(*a):
            began.set()
            go.wait(5)
            return write(*a)

        async def run():
            with mock.patch.object(ob, "run_hermes_clarify_limit", slow):
                first = asyncio.ensure_future(self.bridge.op_clarify_limit_set({"bot": BOT, "seconds": 300}))
                await asyncio.to_thread(began.wait, 5)
                first.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await first
                with self.assertRaises(ob.BridgeError) as cm:
                    await self.bridge.op_clarify_limit_set({"bot": BOT, "seconds": 900})
                self.assertEqual(cm.exception.code, "busy")
                # the page asks again once its link is back: it hears the time after the change, not the one before
                asked = asyncio.ensure_future(self.bridge.op_clarify_limit({"bot": BOT}))
                await asyncio.sleep(0.05)
                self.assertFalse(asked.done())
                go.set()
                self.assertEqual(await asked, {"seconds": 300, "old": False})
                for _ in range(200):
                    if not self.bridge._limit_busy:
                        break
                    await asyncio.sleep(0.01)
                return await self.bridge.op_clarify_limit_set({"bot": BOT, "seconds": 900})

        self.assertEqual(asyncio.run(run())["seconds"], 900)
        self.assertEqual([r[2] for r in self.runs], [300, 900])

    def test_a_bot_on_another_computer_is_refused(self):
        link = ob.PeerLink("mac", "Mac mini", "demo@host.example", "ws://127.0.0.1:1/?token=" + "0" * 32)
        link.rows = [{"name": "mini"}]
        self.bridge.peers["mac"] = link
        for op in ("clarify.limit", "clarify.limit_set"):
            with self.assertRaises(ob.BridgeError) as cm:
                asyncio.run(self.bridge._peer_op({"op": op, "bot": "mac:mini", "seconds": 90}))
            self.assertEqual(cm.exception.code, "remote_bot", op)
            self.assertNotIn(op, ob.PEER_FORWARD)


VENV = next((p for v in ("venv", ".venv") if (p := ob._default_hermes_root() / v / "bin").is_dir()), None)


@unittest.skipUnless(VENV and (VENV / "hermes").is_file(), "no hermes on this computer")
class RealHermes(unittest.TestCase):
    """The exact argv against the installed Hermes' own venv, in a temp Hermes home (see test_backup_model.RealHermes)."""

    def test_a_running_hermes_reads_the_new_time_and_keeps_the_rest(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            profile = home / "profiles" / "scratch"
            profile.mkdir(parents=True)
            (home / "config.yaml").write_text("model:\n  default: claude-opus\n", encoding="utf-8")
            (profile / "config.yaml").write_text("# kept\nagent:\n  reasoning_effort: high\n", encoding="utf-8")
            env = {"HERMES_HOME": str(home), "HERMES_DISABLE_LAZY_INSTALLS": "1", "HERMES_INSTALL_STATE_DIR": str(home / "state")}
            code = ("import sys\nfrom approval.clarify_gateway import get_clarify_timeout\n"
                    "for _ in sys.stdin: print(get_clarify_timeout(), flush=True)\n")
            with mock.patch.dict(os.environ, env):
                hermes = subprocess.Popen([str(VENV / "python"), "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                          text=True, cwd=VENV.parent.parent, env={**os.environ, "HERMES_HOME": str(profile)})
                try:
                    def waits() -> int:
                        hermes.stdin.write("\n")
                        hermes.stdin.flush()
                        return int(hermes.stdout.readline())

                    self.assertEqual(waits(), 90)
                    for seconds in (300, 0, 900):
                        rc, out = ob.run_hermes_clarify_limit(str(VENV / "hermes"), "scratch", seconds, home, 300.0)
                        self.assertEqual(rc, 0, out)
                        self.assertEqual(ob.clarify_limit_read(profile), {"seconds": seconds, "old": False})
                        self.assertEqual(waits(), seconds)
                finally:
                    hermes.stdin.close()
                    hermes.wait(20)
                    hermes.stdout.close()
            text = (profile / "config.yaml").read_text(encoding="utf-8")
            self.assertIn("reasoning_effort: high", text)
            self.assertNotIn("clarify", (home / "config.yaml").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
