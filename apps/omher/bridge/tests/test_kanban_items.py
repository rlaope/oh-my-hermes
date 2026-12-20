"""A bot's Hermes Kanban items (BOUNDARY rule 74): `hermes -p <bot> kanban list|show --json` read, and the person's
own `kanban comment` and `kanban unblock`, each one fixed argv. The fixtures in fixtures/kanban-v0235 are what Hermes
v0.23.5's own CLI printed on a temp board (fixtures/kanban-v0235/make.sh, run against the v0.23.5 checkout with
HERMES_HOME, HERMES_KANBAN_HOME and HERMES_KANBAN_DB all in a temp folder); only this computer's host name and temp
path were replaced. The op tests use a fake runner; `RealArgv` runs the comment argv against a scratch Hermes when
one is installed."""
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

FX = HERE / "fixtures" / "kanban-v0235"
PARENT, RUN, BLOCK, REVIEW, DONE, OTHER, SCHED, ELSE = (FX / "ids.txt").read_text().split()
NASTY = '-p default; $(id) `x` | --profile=evil "q"'


def fx(name: str) -> str:
    return (FX / name).read_text(encoding="utf-8")


class Argv(unittest.TestCase):
    def test_the_four_argvs(self):
        self.assertEqual(ob.kanban_argv("/h", "kami", "list"), ["/h", "-p", "kami", "kanban", "list", "--assignee", "kami", "--json"])
        self.assertEqual(ob.kanban_argv("/h", "kami", "show", BLOCK), ["/h", "-p", "kami", "kanban", "show", BLOCK, "--json"])
        self.assertEqual(ob.kanban_argv("/h", "kami", "unblock", BLOCK), ["/h", "-p", "kami", "kanban", "unblock", BLOCK])
        self.assertEqual(ob.kanban_argv("/h", "kami", "comment", BLOCK, NASTY),
                         ["/h", "-p", "kami", "kanban", "comment", "--author", "user", BLOCK, "--", NASTY])

    def test_comment_text_with_shell_metacharacters_is_one_element_after_the_separator(self):
        for text in (NASTY, "a\nb", "--help", "-p", "x" * ob.KANBAN_COMMENT_MAX, "'; rm x'"):
            argv = ob.kanban_argv("/h", "kami", "comment", BLOCK, text)
            self.assertEqual(argv[-2:], ["--", text])
            self.assertEqual(len(argv), 10)

    def test_comment_length_and_emptiness(self):
        for bad in ("", "   ", None, 7, "x" * (ob.KANBAN_COMMENT_MAX + 1)):
            with self.assertRaises(ValueError):
                ob.kanban_argv("/h", "kami", "comment", BLOCK, bad)

    def test_task_id_shape_refused(self):
        self.assertEqual(ob.KANBAN_TASK_ID.pattern, r"t_[0-9a-f]{8}")
        for bad in ("t_123", "t_ABCDEF12", "t_0123456g", "-h", "--json", "t_01234567 x", "t_01234567\n", "../t", "", None, 7, "x_01234567"):
            for verb in ("show", "unblock", "comment"):
                with self.assertRaises(ValueError, msg=f"{verb} {bad!r}"):
                    ob.kanban_argv("/h", "kami", verb, bad, "hi")
        # every id in the real fixtures passes
        for t in (PARENT, RUN, BLOCK, REVIEW, DONE, OTHER, SCHED, ELSE):
            self.assertEqual(ob.kanban_task_id(t), t)

    def test_named_board_is_a_show_only_selector(self):
        for board in ("default", "team-1_ops", "9", "a" * 64):
            self.assertEqual(ob.kanban_argv("/h", "kami", "show", BLOCK, board=board),
                             ["/h", "-p", "kami", "kanban", "--board", board, "show", BLOCK, "--json"])
        for verb in ("list", "comment", "unblock"):
            with self.assertRaises(ValueError):
                ob.kanban_argv("/h", "kami", verb, BLOCK, "text", board="team")

    def test_profile_and_verb_checked(self):
        for bad in ("Kami", "-p", "a b", "x;y", "", None):
            with self.assertRaises(ValueError):
                ob.kanban_argv("/h", bad, "list")
        for verb in ("create", "complete", "block", "archive", "assign", "edit", "delete"):
            with self.assertRaises(ValueError):
                ob.kanban_argv("/h", "kami", verb, BLOCK, "x")


class Version(unittest.TestCase):
    def test_gate(self):
        for v, ok in (("0.21.3", False), ("0.20.9", False), ("0.21.4", True), ("0.22.9", True), ("0.23.3", True), ("0.23.5", True), ("0.24.0", True),
                      ("1.0.0", True), ("0.0.0", True), ("", True), (None, True), ("mock", True)):
            self.assertEqual(ob.kanban_version_ok(v), ok, v)


class Parse(unittest.TestCase):
    def test_list_from_the_real_serializer(self):
        tasks = ob.kanban_list(fx("list.json"))
        self.assertEqual({t["id"]: t["status"] for t in tasks},
                         {RUN: "running", PARENT: "todo", BLOCK: "blocked", DONE: "done", REVIEW: "review", OTHER: "ready", SCHED: "scheduled"})
        parent = next(t for t in tasks if t["id"] == PARENT)
        self.assertEqual(parent["title"], "Ship the Kanban items view")
        self.assertTrue(parent["body"].startswith("Done means:"))
        self.assertEqual(parent["pr"], {"url": "https://github.com/rlaope/oh-my-hermes/pull/3292", "repo": "rlaope/oh-my-hermes", "number": 3292})
        other = next(t for t in tasks if t["id"] == OTHER)
        self.assertEqual(other["pr"]["repo"], "octo-org/private-site")
        self.assertIsNone(next(t for t in tasks if t["id"] == RUN)["pr"])  # local-only contract
        for t in tasks:
            self.assertEqual(set(t), {"id", "title", "status", "assignee", "body", "result", "created_at", "started_at",
                                      "completed_at", "session_id", "error", "pr"})
            self.assertNotIn("workspace_path", t)

    def test_show_blocked_has_its_waiting_line(self):
        t = ob.kanban_show(fx(f"show-{BLOCK}.json"))
        self.assertEqual(t["status"], "blocked")
        self.assertEqual(t["waiting"], "CI on #3292")
        self.assertEqual(t["children"], [PARENT])
        self.assertEqual([e["kind"] for e in t["events"]], ["created", "claimed", "commented", "blocked"])
        self.assertEqual(t["events"][-1]["line"], "CI on #3292")
        self.assertNotIn("demo-host", json.dumps(t))  # a claim lock never leaves the bridge
        self.assertEqual(t["comments"][0]["body"], "BLOCKED: CI on #3292")

    def test_show_scheduled_and_unblocked(self):
        self.assertEqual(ob.kanban_show(fx(f"show-{SCHED}.json"))["waiting"], "after the 18:00 quota reset")
        after = ob.kanban_show(fx(f"show-after-{BLOCK}.json"))
        self.assertEqual(after["status"], "ready")
        self.assertIsNone(after["waiting"])
        self.assertEqual(after["comments"][-1], {"author": "user", "body": NASTY, "at": after["comments"][-1]["at"]})

    def test_show_pr_from_the_completion_contract_and_from_published_pr(self):
        self.assertEqual(ob.kanban_show(fx(f"show-{PARENT}.json"))["pr"]["number"], 3292)
        self.assertEqual(ob.kanban_show(fx(f"show-{PARENT}.json"))["parents"], sorted([RUN, BLOCK]))
        done = ob.kanban_show(fx(f"show-{DONE}.json"))
        self.assertEqual(done["pr"], {"url": "https://github.com/rlaope/oh-my-hermes/pull/3290", "repo": "rlaope/oh-my-hermes", "number": 3290})
        self.assertEqual(done["result"], "Rule 73 added")
        self.assertEqual(ob.kanban_show(fx(f"show-{REVIEW}.json"))["summary"], "Copy drafted in en/ko/ja/zh")

    def test_bad_output_refused(self):
        for bad in ("[]x", "{}", '{"task": {"id": "nope"}}', "null"):
            with self.assertRaises((ValueError, AttributeError)):
                ob.kanban_show(bad)
        with self.assertRaises(ValueError):
            ob.kanban_list('{"a": 1}')
        self.assertEqual(ob.kanban_list('[{"id": "../x"}, 3]'), [])

    def test_secrets_and_escapes_dropped(self):
        row = json.loads(fx("list.json"))[0]
        row["title"] = "deploy \x1b[31mred\x1b[0m sk-" + "a" * 40
        t = ob.kanban_task(row)
        self.assertNotIn("\x1b", t["title"])
        self.assertNotIn("a" * 40, t["title"])


class FakeRun:
    def __init__(self, outs):
        self.outs = outs
        self.argvs: list[list[str]] = []

    def __call__(self, argv, home, timeout=ob.KANBAN_TIMEOUT):
        self.argvs.append(argv)
        verb = argv[4]
        if verb == "list":
            return 0, fx("list.json"), ""
        if verb == "show":
            name = f"show-{argv[5]}.json"
            return (0, fx(name), "") if (FX / name).exists() else (1, "", f"no such task: {argv[5]}")
        return 0, f"{verb} ok", ""


class Ops(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        (self.home / "profiles" / "kami").mkdir(parents=True)
        (self.home / "profiles" / "kami" / "config.yaml").write_text("model:\n  default: m\n  provider: p\n")
        self.bridge = ob.Bridge(token="t", hermes_home=self.home)
        self.fake = FakeRun({})
        self.patches = [mock.patch.object(ob, "run_hermes_kanban", self.fake),
                        mock.patch.object(ob, "hermes_path", lambda *a, **k: "/stub/hermes"),
                        mock.patch.object(ob, "kanban_version_ok", lambda v: True)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def op(self, name, **p):
        return asyncio.run(self.bridge.ops[f"kanban.{name}"]({"bot": "kami", **p}))

    def test_list_reads_the_waiting_lines_of_blocked_and_scheduled(self):
        got = {t["id"]: t for t in self.op("list")["tasks"]}
        self.assertEqual(got[BLOCK]["waiting"], "CI on #3292")
        self.assertEqual(got[SCHED]["waiting"], "after the 18:00 quota reset")
        self.assertIsNone(got[RUN]["waiting"])
        verbs = sorted(a[4] + (":" + a[5] if a[4] == "show" else "") for a in self.fake.argvs)
        self.assertEqual(verbs, sorted(["list", f"show:{BLOCK}", f"show:{SCHED}"]))

    def test_linked_task_echoes_only_the_explicit_board_and_never_switches(self):
        expected = ob.kanban_show(fx(f"show-{BLOCK}.json"))
        self.assertEqual(self.op("show", task=BLOCK), {"task": expected})
        self.assertEqual(self.fake.argvs, [["/stub/hermes", "-p", "kami", "kanban", "show", BLOCK, "--json"]])
        with mock.patch.object(ob, "run_hermes_kanban", return_value=(0, fx(f"show-{BLOCK}.json"), "")) as run:
            self.assertEqual(self.op("show", task=BLOCK, board="project_3"), {"task": expected, "board": "project_3"})
            run.assert_called_once_with(["/stub/hermes", "-p", "kami", "kanban", "--board", "project_3",
                                         "show", BLOCK, "--json"], self.home)

    def test_invalid_link_never_runs_hermes(self):
        for bad in ("", " ", None, 7, True, [], "Upper", "-p", "_x", "../team", "a/b", "a b", r"a\b",
                    "a" * 65, "work\n", " team", "team ", "--board"):
            with self.subTest(board=bad), self.assertRaises(ob.BridgeError) as error:
                self.op("show", task=BLOCK, board=bad)
            self.assertEqual(error.exception.code, "bad_request")
        for bad in ("dtask:123", "t_123", BLOCK + "\n", None):
            with self.subTest(task=bad), self.assertRaises(ob.BridgeError) as error:
                self.op("show", task=bad, board="team")
            self.assertEqual(error.exception.code, "bad_request")
        for verb in ("list", "comment", "unblock"):
            with self.subTest(verb=verb), self.assertRaises(ob.BridgeError) as error:
                self.op(verb, board="team", task=BLOCK, text="text")
            self.assertEqual(error.exception.code, "bad_request")
        self.assertEqual(self.fake.argvs, [])

    def test_no_fallback_to_current_board_on_unsupported_missing_or_mismatched_link(self):
        for response in ((2, "", "unrecognized arguments: --board"), (1, "", "no such task"),
                         (0, fx(f"show-{RUN}.json"), "")):
            with self.subTest(code=response[0]), mock.patch.object(ob, "run_hermes_kanban", return_value=response) as run:
                with self.assertRaises(ob.BridgeError) as error:
                    self.op("show", task=BLOCK, board="project-a")
                self.assertEqual(error.exception.code, "hermes")
                run.assert_called_once_with(["/stub/hermes", "-p", "kami", "kanban", "--board", "project-a",
                                             "show", BLOCK, "--json"], self.home)

    def test_comment_sends_one_call_with_the_text_as_one_element(self):
        self.op("comment", task=BLOCK, text=NASTY)
        self.assertEqual(self.fake.argvs, [["/stub/hermes", "-p", "kami", "kanban", "comment", "--author", "user", BLOCK, "--", NASTY]])

    def test_unblock_and_refusals(self):
        self.op("unblock", task=BLOCK)
        self.assertEqual(self.fake.argvs, [["/stub/hermes", "-p", "kami", "kanban", "unblock", BLOCK]])
        for bad in ("t_x", "--all", None):
            with self.assertRaises(ob.BridgeError) as e:
                self.op("unblock", task=bad)
            self.assertEqual(e.exception.code, "bad_request")
        with self.assertRaises(ob.BridgeError) as e:
            self.op("show", task="t_00000000")
        self.assertEqual(e.exception.code, "hermes")
        self.assertIn("no such task", e.exception.message)
        self.assertEqual(len(self.fake.argvs), 2)  # the bad ids never ran

    def test_old_hermes_makes_no_call(self):
        with mock.patch.object(ob, "kanban_version_ok", lambda v: False):
            for name, p in (("list", {}), ("show", {"task": BLOCK}), ("show", {"task": BLOCK, "board": "ops"}),
                            ("comment", {"task": BLOCK, "text": "hi"}), ("unblock", {"task": BLOCK})):
                with self.assertRaises(ob.BridgeError) as e:
                    self.op(name, **p)
                self.assertEqual(e.exception.code, "old_hermes")
        self.assertEqual(self.fake.argvs, [])

    def test_unknown_bot_and_peer_refused(self):
        with self.assertRaises(ob.BridgeError):
            asyncio.run(self.bridge.ops["kanban.list"]({"bot": "nobody"}))
        for op in ("kanban.list", "kanban.show", "kanban.comment", "kanban.unblock"):
            self.assertIn(op, ob.PEER_REFUSED)
            self.assertNotIn(op, ob.PEER_FORWARD)


class Runner(unittest.TestCase):
    def test_create_has_bounded_private_stdin_only(self):
        body = "검증 " * 1300
        script = ("import os,sys; assert os.environ['HERMES_DISABLE_LAZY_INSTALLS']=='1'; "
                  "assert os.environ['HERMES_KANBAN_HOME']==os.environ['HERMES_HOME']; "
                  "print(sys.stdin.buffer.read().decode('utf-8'))")
        argv = [sys.executable, "-c", script, "kanban", "--board", "default", "create"]
        code, out, _ = ob.run_hermes_kanban(argv, Path("/tmp"), body=body)
        self.assertEqual(code, 0)
        self.assertEqual(out.rstrip("\r\n"), body)
        with self.assertRaises(ValueError):
            ob.run_hermes_kanban(argv, Path("/tmp"), body=body * 4)
        with self.assertRaises(ValueError):
            ob.run_hermes_kanban(argv[:-1] + ["list"], Path("/tmp"), body=body)

    def test_a_real_process_no_shell_and_capped(self):
        code, out, err = ob.run_hermes_kanban([sys.executable, "-c", "import sys; print(sys.argv[1:]); print('e', file=sys.stderr)", NASTY], Path("/tmp"))
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), repr([NASTY]))
        code, out, err = ob.run_hermes_kanban([sys.executable, "-c", f"print('x' * {ob.KANBAN_OUTPUT_MAX + 10})"], Path("/tmp"))
        self.assertIsNone(code)
        code, out, err = ob.run_hermes_kanban([sys.executable, "-c", "import time; time.sleep(5)"], Path("/tmp"), timeout=0.5)
        self.assertIsNone(code)
        self.assertIn("did not answer", err)


if __name__ == "__main__":
    unittest.main()
