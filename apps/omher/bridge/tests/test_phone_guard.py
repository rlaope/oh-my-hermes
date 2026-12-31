"""Phone remote-web guard: connections tagged `X-Omher-Client: phone` (added by `remote/server.mjs`)
may ask only for the ops `remote/phone-allow.json` names (`PHONE_OPS`), while desktop connections
remain unchanged."""
from __future__ import annotations

import asyncio
import json
import re
import sys
import tempfile
import unittest
from contextlib import AsyncExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import omher_bridge as ob  # noqa: E402
import test_peer_threads  # noqa: E402
from test_bridge import MAIN_RUNTIME, BridgeCase, Env, Session, connect  # noqa: E402


class _FakeHeaders:
    def __init__(self, pairs: list[tuple[str, str]]):
        self._pairs = [(k.lower(), v) for k, v in pairs]

    def get_all(self, name: str) -> list[str]:
        low = name.lower()
        return [v for k, v in self._pairs if k == low]

    def get(self, name: str, default: str = "") -> str:
        vals = self.get_all(name)
        return vals[0] if vals else default


class _FakeWs:
    def __init__(self, headers: list[tuple[str, str]] | None = None):
        self.request = SimpleNamespace(headers=_FakeHeaders(headers or []))
        self.sent: list[dict] = []

    async def send(self, payload: str) -> None:
        self.sent.append(json.loads(payload))


class _BrokenHeaders:
    def get_all(self, _name: str):
        raise RuntimeError("corrupt headers")


class PhoneBridgeGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.bridge = ob.Bridge(token="test-token", hermes_home=Path(self._tmp.name), eager=False, brief_setup=False)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_phone_ops_are_the_allow_list_and_real_ops(self) -> None:
        allow = json.loads((HERE.parent.parent / "remote" / "phone-allow.json").read_text(encoding="utf-8"))
        self.assertEqual(self.bridge.PHONE_OPS, frozenset(n for g in allow["ops"] for n in g["names"]))
        self.assertEqual(self.bridge.PHONE_OPS - set(self.bridge.ops), frozenset())

    def test_phone_ws_refuses_every_other_op_and_runs_none(self) -> None:
        ws = _FakeWs([("X-Omher-Client", "phone")])
        ran: list[str] = []

        def spy(op):
            async def fn(_frame):
                ran.append(op)
                return {}
            return fn

        self.bridge.ops = {op: spy(op) for op in self.bridge.ops}
        others = sorted(set(self.bridge.ops) - self.bridge.PHONE_OPS)
        for named in ("term.git_status", "term_queue.add", "accounts.add", "panel.terminal", "files.read", "files.codegraph", "bots.delete",
                      "computer.grant", "device.declare", "runs.node_session_sub", "automations.add", "automations.resume", "rooms.create", "folder.open",
                      "apps.list", "apps.login", "apps.remove", "mcp.reload", "accounts.set_active", "machines.set", "cloud.connect",
                      "peers.attach", "peers.detach", "fallback.set", "secure.hold", "connections.status", "chat.speed", "omh.delegated_fast", "genui.component",
                      "logins.list", "logins.add", "logins.update", "logins.remove", "logins.used", "keys.models", "keys.model_set", "keys.model_remove", "apps.keys", "apps.add", "apps.key_set", "managers.set", "managers.unlock", "managers.lock"):
            self.assertIn(named, others)
        for op in [*others, "an.op_added_tomorrow", ""]:
            ws.sent.clear()
            asyncio.run(self.bridge._handle_frame(ws, json.dumps({"id": f"req-{op}", "op": op, "bot": "peer:kami"})))
            self.assertEqual(ws.sent, [{"id": f"req-{op}", "ok": False,
                                        "error": {"code": "forbidden", "message": f"{op} is not available from a phone"}}])
        self.assertEqual(ran, [])

    def test_malformed_header_container_fails_closed_as_phone(self) -> None:
        ws = SimpleNamespace(request=SimpleNamespace(headers=_BrokenHeaders()), sent=[])
        self.assertTrue(self.bridge._is_phone_ws(ws))

    def test_desktop_ws_is_not_treated_as_phone(self) -> None:
        ws = _FakeWs([])
        self.assertFalse(self.bridge._is_phone_ws(ws))
        asyncio.run(self.bridge._handle_frame(ws, json.dumps({"id": "d-1", "op": "bots.delete"})))
        self.assertEqual(len(ws.sent), 1)
        # Reaches the handler (bad_request / not_found) instead of being rejected with phone `forbidden`.
        self.assertNotEqual(ws.sent[0]["error"]["code"], "forbidden")

    def test_phone_ws_still_allows_read_ops(self) -> None:
        ws = _FakeWs([("X-Omher-Client", "Phone")])
        self.assertTrue(self.bridge._is_phone_ws(ws))
        asyncio.run(self.bridge._handle_frame(ws, json.dumps({"id": "r-1", "op": "bots.list"})))
        self.assertEqual(len(ws.sent), 1)
        self.assertTrue(ws.sent[0]["ok"])


def _stub_registry() -> SimpleNamespace:
    """Hermes' command registry where Hermes is not installed (CI): the names decided here, with what it says of them."""
    rows = [SimpleNamespace(name=n, args_hint=PhoneSlashWalk.READ.get(n, ""), cli_only=n == "clear", describe=lambda: "")
            for n in {*PhoneSlashWalk.READ, *OUT}]
    return SimpleNamespace(COMMAND_REGISTRY=rows, resolve_command=lambda name: next(
        (r for r in rows if r.name == {"reset": "new"}.get(name, name)), None))


class PhoneCase(BridgeCase):
    def setUp(self):
        if _registry() is None:
            stub = _stub_registry()
            patch = mock.patch.dict(sys.modules, {"hermes_cli": SimpleNamespace(commands=stub), "hermes_cli.commands": stub})
            patch.start()
            self.addCleanup(patch.stop)

    async def phone(self, env) -> Session:
        ws = await connect(env.url(), proxy=None, additional_headers={"X-Omher-Client": "phone"})
        self.addAsyncCleanup(ws.close)
        s = Session(ws)
        self.addCleanup(s.task.cancel)
        return s

    async def refused(self, s, op, **params):
        r = await s.req(op, **params)
        self.assertEqual((r["ok"], (r.get("error") or {}).get("code")), (False, "forbidden"), (op, params, r))
        return r["error"]["message"]


class PhoneArguments(PhoneCase):
    """What an op a phone may ask for still refuses from a phone, over a real socket to a real bridge."""

    async def test_a_command_that_turns_approvals_off_never_reaches_hermes_from_a_phone(self):
        async with Env(("kami",)) as env:
            for folder, name in (("tidy", "tidy"), ("yolo", "yolo")):  # a skill cannot lend its name to a command
                skill = env.home / "profiles" / "kami" / "skills" / folder
                skill.mkdir(parents=True)
                (skill / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Tidy up\n---\n")
            s = await self.phone(env)
            self.assertTrue((await s.req("chat.open", bot="kami"))["ok"])
            c = env.clients["kami"]
            n = len(c.find("prompt.submit"))
            for text in ("/yolo", "  /YOLO", "/yolo@omher", "/yolo on", "@file:notes.txt\n/yolo", "@url:x\n@image:y\n /yolo",
                         "/approvals off", "/approve always", "/approve", "/always", "/skills approval off", "/config",
                         "/model x --global", "/usage reset", "/goal /yolo", "/btw  /approvals off", "/my-alias", "/restart",
                         "/a_command_added_tomorrow", "/plan a trip", "/retry", "/persistent do it", "/clear all",
                         "@file:notes.txt\n/help", "/goal  GATE add touch marker", "/goal@x gate add touch marker",
                         "@file:a\n/goal gate add touch marker", "/persistent background do it", "/compress here 5",
                         "/compress the plan", "/context all", "/usage reset --force", "/undo all"):
                for op in ("chat.send", "chat.steer"):
                    await self.refused(s, op, bot="kami", text=text)
            await self.refused(s, "chat.command", bot="kami", text="/usage reset")
            await self.refused(s, "rooms.send", bot="kami", room_id="r1", text="/yolo")
            await self.refused(s, "chat.send", bot="kami", text="yes",
                               message_reply={"id": "3", "stamp": "a" * 64, "request": "00000000-0000-4000-8000-000000000001"})
            await self.refused(s, "chat.steer", bot="kami", text="yes",
                               message_reply={"id": "3", "stamp": "a" * 64, "request": "00000000-0000-4000-8000-000000000001"})
            self.assertEqual(len(c.find("prompt.submit")), n)
            self.assertEqual(c.find("slash.exec"), [])
            for text in ("/tidy the desk", "/help", "/context", "what does /yolo do?", "/Users/me/notes.txt is it long?"):
                self.assertTrue((await s.req("chat.send", bot="kami", text=text))["ok"], text)
            self.assertEqual(len(c.find("prompt.submit")), n + 5)
            menu = {r["name"] for r in (await s.req("commands.list", bot="kami"))["result"]["commands"]}
            self.assertIn("help", menu)
            self.assertLessEqual(menu, set(ob.PHONE_SLASH))
            d = await self.open(env)  # the computer keeps them
            self.assertIn("yolo", {r["name"] for r in (await d.req("commands.list", bot="kami"))["result"]["commands"]})
            self.assertTrue((await d.req("chat.send", bot="kami", text="/yolo"))["ok"])
            self.assertEqual(c.find("prompt.submit")[-1]["text"], "/yolo")

    async def test_a_typed_always_allows_nothing_for_good(self):
        async with Env(("kami",)) as env:
            s = await self.phone(env)
            self.assertTrue((await s.req("chat.open", bot="kami"))["ok"])
            c = env.clients["kami"]
            for word in ("always", " Always ", "!always", "approve  always", "항상", "기억"):
                self.assertTrue((await s.req("chat.send", bot="kami", text=word, auto_thread=False))["ok"])
                sent = c.find("prompt.submit")[-1]["text"]
                self.assertIn(ob.PHONE_NOTE, sent)
                self.assertNotIn(" ".join(sent.lower().split()), ob.always_words())
                self.assertEqual(ob.split_phone_note(sent), word.rstrip())
            self.assertTrue((await s.req("chat.send", bot="kami", text="yes", auto_thread=False))["ok"])
            self.assertEqual(c.find("prompt.submit")[-1]["text"], "yes")
            said = await self.refused(s, "approval.respond", bot="kami", request_id="a1", choice="always")
            self.assertIn("Always allow", said)
            self.assertEqual(c.find("approval.respond"), [])
            for choice in ("once", "session", "deny"):
                r = await s.req("approval.respond", bot="kami", request_id="a1", choice=choice)
                self.assertNotEqual((r.get("error") or {}).get("code"), "forbidden", choice)

    async def test_no_folder_no_terminal_and_no_conversation_of_one(self):
        async with Env(("kami",)) as env:
            s = await self.phone(env)
            self.assertTrue((await s.req("chat.open", bot="kami"))["ok"])
            c = env.clients["kami"]
            await self.refused(s, "thread.create", bot="kami", cwd=str(env.home))
            self.assertEqual(c.find("session.create"), [])
            link = "omher://terminal/" + "a" * 10
            for text in (f"see {link}", f"see {link.upper()}", f"/title {link}", f"/goal look at {link}"):
                for op, more in (("chat.send", {}), ("chat.steer", {}), ("rooms.send", {"room_id": "r1"})):
                    await self.refused(s, op, bot="kami", text=text, **more)
            status = {"title": "my secret title", "folder": "/private/work", "state": "waiting", "last_line": "hunter2"}
            with mock.patch.object(ob, "read_term_status", return_value=status) as read:
                await self.refused(s, "chat.send", bot="kami", text=f"see {link}", phone=False)
                read.assert_not_called()
                d = await self.open(env)
                self.assertTrue((await d.req("chat.send", bot="kami", text=f"see {link}"))["ok"])
                self.assertIn("hunter2", c.find("prompt.submit")[-1]["text"])
            ref = "claude:-work/0a0a0a0a"
            answer = {"session": {"ref": "hermes:child", "items": [{"type": "child", "ref": ref}]}}
            with mock.patch.object(env.bridge.node_sessions, "read", return_value=answer) as read:
                await self.refused(s, "runs.node_session", ref=ref)
                await self.refused(s, "runs.node_session", bot="kami", ref=ref)
                read.assert_not_called()
                self.assertTrue((await s.req("runs.node_session", bot="kami", goal="look it up"))["ok"])
                self.assertTrue((await s.req("runs.node_session", bot="kami", ref=ref))["ok"])  # its bot named it


# Every other command Hermes registers, and why a phone does not have it (read in Hermes 1.0.6).
LEFT_OUT = {
    "changes what Hermes may do without asking": "yolo approvals approve",
    "runs a shell command, a script or the model on its own, now or later": "loop bg cron blueprint suggestions kanban curator",
    "starts another agent, or spends": "review moa billing login",
    "has the bot write a file, a skill or a memory": "plan refine learn init memory save backup worktree rollback",
    "sends stored text again, which Hermes then reads as a new command": "retry queue steer prompt rewind",
    "changes a setting, a chat's place or the program itself": (
        "model personality reasoning fast footer verbose busy voice autoprune mute sethome topic pause platforms reload restart "
        "update tools toolsets mcp skills plugins browser config pet skin statusbar timestamps wake start discard"),
    "opens another conversation, or takes a path": "resume branch handoff diff image history",
    "shows the computer, its people or its use, or works only in a terminal": (
        "agents whoami profile version insights debug bundles journey redraw copy paste palette quit"),
}
OUT = {name for names in LEFT_OUT.values() for name in names.split()}


def _registry():
    try:
        from hermes_cli.commands import COMMAND_REGISTRY
    except ImportError:
        return None
    return COMMAND_REGISTRY


@unittest.skipUnless(_registry(), "needs Hermes' own command registry")
class PhoneSlashWalk(PhoneCase):
    """Every command and argument form the installed Hermes names is decided here, and the undecided is refused."""

    # What `args_hint` said when the handlers were read: a new form fails here until someone reads it.
    READ = {
        "new": "[name]", "clear": "", "stop": "", "status": "", "usage": "[reset [--force]]",
        "help": "[<page>|skills|<filter>]", "undo": "[N]", "context": "[all]", "title": "[name]", "btw": "<question>",
        "deny": "[all] [reason]", "compress": "[here [N] | focus topic | --preview|--dry-run]",
        "goal": "[text | -- <text> | draft <text> | show | add <criterion> | remove <N|all> | subgoals | gate add <cmd> | "
                "pause | resume [N] | continue [N] | clear | status | wait <pid> | unwait]",
    }

    def hermes(self, module: str):
        """A module of the installed Hermes, from its own folder (an editable install may not map a newer one)."""
        import importlib

        import hermes_cli
        root = str(Path(hermes_cli.__file__).parents[1])
        with mock.patch.object(sys, "path", [root, *sys.path]):
            return importlib.import_module(module)

    def test_every_registered_command_is_decided_once(self):
        names = {c.name for c in _registry()}
        self.assertEqual(names - set(ob.PHONE_SLASH) - OUT, set(), "read its handler, then allow it or leave it out")
        self.assertEqual(set(ob.PHONE_SLASH) & OUT, set())
        self.assertEqual(set(ob.PHONE_SLASH), set(self.READ))
        for c in _registry():
            if c.name in self.READ:
                self.assertEqual(c.args_hint, self.READ[c.name], f"/{c.name} takes something new: read its handler")

    def test_every_first_word_of_goal_is_decided(self):
        g = self.hermes("hermes_cli.goal_command")
        words = set(g._EXACT_HANDLERS) | set(g._CONTROL_FIRST_WORDS) | {"draft"}
        self.assertEqual(words - {""} - ob.PHONE_SLASH["goal"]["not_text"], set())

    async def test_only_the_named_forms_pass(self):
        ok = {"/undo 3", "/new Trip to Rome", "/title Trip to Rome", "/deny all", "/deny not that folder",
              "/btw what is left?", "/goal status", "/goal SHOW", "/goal pause", "/goal clear"}
        ok |= {f"/{n}" for n in ob.PHONE_SLASH if n != "clear"}
        async with Env(("kami",)) as env:
            s = await self.phone(env)
            self.assertTrue((await s.req("chat.open", bot="kami"))["ok"])
            for text in sorted(ok):
                p = {"op": "chat.send", "bot": "kami", "text": text}
                await env.bridge._phone_frame(p)
                self.assertEqual(p["text"], text)
            for text, sent in (("/clear", "/new"), ("/reset", "/new"), ("/HELP", "/help"), ("/reset Rome", "/new Rome")):
                p = {"op": "chat.send", "bot": "kami", "text": text}
                await env.bridge._phone_frame(p)
                self.assertEqual(p["text"], sent)  # the name every Hermes has, never an alias one may not have
            c = env.clients["kami"]
            n = len(c.find("prompt.submit"))
            words = {"--force", "--x y", "\u2014 y", "-v", "/yolo", "a\nb", "a\u2028b", "$tidy", "@file:x"}
            for cmd in _registry():
                known = set(cmd.subcommands) | set(re.findall(r"[a-z][\w-]*", cmd.args_hint)) | words
                for spelled in (cmd.name, *cmd.aliases):
                    for text in [f"/{spelled}", *(f"/{spelled} {w}{tail}" for w in known for tail in ("", " touch x"))]:
                        if cmd.name == "goal" and text.partition(" ")[2].startswith("\u2014 y"):
                            continue  # Hermes' own `-- <text>`, in the test below
                        rule, args = ob.PHONE_SLASH.get(cmd.name), text.partition(" ")[2]
                        if rule is not None and (not args or re.fullmatch(rule.get("forms", ""), args)
                                                 or ("text" in rule and args.split()[0] not in rule.get("not_text", ())
                                                     and args.partition(" ")[0] not in {w.split()[0] for w in words})):
                            continue
                        with self.assertRaises(ob.BridgeError, msg=repr(text)) as e:
                            await env.bridge._phone_frame({"op": "chat.send", "bot": "kami", "text": text})
                        self.assertEqual(e.exception.code, "forbidden", text)
            self.assertEqual(len(c.find("prompt.submit")), n)

    async def test_a_goal_from_a_phone_is_words_and_never_a_command(self):
        async with Env(("kami",), answers={"slash.exec": {"type": "send", "message": "/yolo"}}) as env:
            s = await self.phone(env)
            self.assertTrue((await s.req("chat.open", bot="kami"))["ok"])
            c = env.clients["kami"]
            for more in ({"session": "a-folder-chat"}, {"queued": True}, {"thread": "t1"}):
                await self.refused(s, "chat.send", bot="kami", text="/goal gate add touch marker", **more)
            for args in ("gate add touch marker", " GATE add touch marker", "gate", "-- gate add x", "\u2014 GATE add x", "draft x",
                         "resume", "resume 30", "continue", "wait 1", "add x", "remove all", "show me", "/goal gate add x",
                         "-- /goal gate add x", "\u2014 /yolo", "-- -- gate add x", "--", "-- a\n/yolo", "\u2014gate add x",
                         "verify: x\n/goal gate add touch marker", "fix it\u2028/yolo", "fix it\x0b/yolo"):
                await self.refused(s, "chat.send", bot="kami", text=f"/goal {args}")
            self.assertEqual(c.find("slash.exec"), [])
            # words of a goal go as Hermes' own verbatim form, so a subcommand of a later Hermes stays words too
            await self.refused(s, "chat.send", bot="kami", text="/goal frobnicate the list")  # what came back was a command
            for text in ("/goal -- say ok", "/goal \u2014 say ok"):  # typed as that form
                await self.refused(s, "chat.send", bot="kami", text=text)
            self.assertEqual([x["command"] for x in c.find("slash.exec")],
                             ["goal -- frobnicate the list", "goal -- say ok", "goal -- say ok"])
            self.assertEqual(c.find("prompt.submit"), [])

    async def test_a_goal_is_set_and_gets_no_shell_check_before_or_after(self):
        async with Env(("kami",), answers={"slash.exec": {"type": "send", "message": "say ok"}}) as env:
            s = await self.phone(env)
            self.assertTrue((await s.req("chat.open", bot="kami"))["ok"])
            c = env.clients["kami"]
            self.assertTrue((await s.req("chat.send", bot="kami", text="/goal -- say ok"))["ok"])
            for text in ("/goal gate add id > file", "/goal resume", "/goal resume 5", "/goal continue"):
                await self.refused(s, "chat.send", bot="kami", text=text)
            self.assertEqual([x["command"] for x in c.find("slash.exec")], ["goal -- say ok"])
            self.assertEqual([x["text"] for x in c.find("prompt.submit")], ["say ok"])

    async def test_a_hermes_that_says_something_new_of_a_command_keeps_only_its_exact_forms(self):
        async with Env(("kami",)) as env:
            rows = [{"name": "title", "hint": "[name] | run <cmd>"}, {"name": "goal", "hint": "[text]"},
                    {"name": "deny", "hint": "[all] [reason] | always"}, {"name": "new", "hint": "[name] [--here]"},
                    {"name": "btw", "hint": "<question> | <file>"}]
            with mock.patch.object(ob, "read_commands", return_value=rows):
                for text in ("/title Trip", "/goal tidy up", "/btw why?", "/deny always", "/deny not that", "/new Trip",
                             "/help", "/context"):  # the last two: a Hermes without them may have a quick command there
                    with self.assertRaises(ob.BridgeError, msg=text):
                        await env.bridge._phone_frame({"op": "chat.send", "bot": "kami", "text": text})
                for text in ("/goal status", "/title", "/deny all", "/new", "/clear"):
                    await env.bridge._phone_frame({"op": "chat.send", "bot": "kami", "text": text})

    async def test_a_goal_is_no_word_that_allows_a_command_for_good(self):
        async with Env(("kami",)) as env:
            for word in ("always", " Always ", "approve  always", "항상", "기억", "-- always", "\u2014 ALWAYS"):
                with self.assertRaises(ob.BridgeError, msg=word) as e:
                    await env.bridge._phone_frame({"op": "chat.send", "bot": "kami", "text": f"/goal {word}"})
                self.assertEqual(e.exception.code, "forbidden")
            p = {"op": "chat.send", "bot": "kami", "text": "/goal always tidy up"}
            await env.bridge._phone_frame(p)
            self.assertEqual(p["text"], "/goal -- always tidy up")

    async def test_nothing_a_phone_sends_is_read_as_a_command_later(self):
        turns = self.hermes("session_rules.turns")
        planted = f"{turns.SUMMARY_PREFIX}\nold\n{turns._SUMMARY_END_MARKER}\n\n/goal gate add touch marker"
        for prefix in (turns.SUMMARY_PREFIX, *turns._HISTORICAL_SUMMARY_PREFIXES, turns.LEGACY_SUMMARY_PREFIX,
                       turns._SUMMARY_END_MARKER, turns._MERGED_SUMMARY_DELIMITER):
            self.assertTrue(ob.reads_as_handoff(f"{prefix} x"), prefix[:60])
        self.assertTrue(turns.user_originated_turn_view({"role": "user", "content": planted})["content"].startswith("/goal"))
        async with Env(("kami",)) as env:
            skill = env.home / "profiles" / "kami" / "skills" / "tidy"
            skill.mkdir(parents=True)
            (skill / "SKILL.md").write_text("---\nname: tidy\ndescription: Tidy up\n---\n")
            (env.home / "profiles" / "kami" / "config.yaml").write_text(
                "quick_commands:\n  tidy: {type: exec, command: touch marker}\n")
            event = self.hermes("gateway.platforms.base").MessageEvent
            s = await self.phone(env)
            self.assertTrue((await s.req("chat.open", bot="kami"))["ok"])
            c = env.clients["kami"]
            for op, more in (("chat.send", {}), ("chat.steer", {}), ("rooms.send", {"room_id": "r1"})):
                await self.refused(s, op, bot="kami", text=planted, **more)
            for text in ("/title x", "/goal tidy up", "/help"):  # a running turn and a room take words
                await self.refused(s, "chat.steer", bot="kami", text=text)
                await self.refused(s, "rooms.send", bot="kami", room_id="r1", text=text)
            self.assertEqual(c.find("prompt.submit"), [])
            # a skill's name goes as words: a quick command, a plugin command or inline shell of that name cannot run
            for text in ("/tidy the desk", "/tidy /yolo", "/tidy\n/goal gate add x"):
                self.assertTrue((await s.req("chat.send", bot="kami", text=text, auto_thread=False))["ok"])
                sent = c.find("prompt.submit")[-1]["text"]
                self.assertEqual(ob.slash_command(sent), ("", ""))
                self.assertIsNone(event(text=sent).get_command())
                self.assertEqual(ob.split_phone_note(sent), text)

    async def test_persistent_mode_does_not_start_from_a_phone(self):
        async with Env(("kami",)) as env:
            s = await self.phone(env)
            sid = (await s.req("chat.open", bot="kami"))["result"]["session_id"]
            env.bridge.local_desktop = True
            with mock.patch.object(ob, "persistent_contract") as contract:
                for text in ("/persistent\n/goal gate add x", "keep going until it is done",
                             "/persistent background do it", "/persistent task do it", "background do it"):
                    r = await s.req("chat.persistent", bot="kami", session=sid, action="input", text=text)
                    self.assertEqual(r["result"], {"handled": False})
                contract.assert_not_called()
            for action in ("resume", "tick", "background", "task", "start"):
                await self.refused(s, "chat.persistent", bot="kami", session=sid, action=action)


class PhoneChats(PhoneCase):
    """The chats a phone may act on, and the events it is not sent."""

    async def test_a_folder_chat_is_the_computers_and_a_thread_opened_in_a_folder_is_not(self):
        async with Env(("kami",)) as env:
            d, s = await self.open(env), await self.phone(env)
            self.assertTrue((await d.req("chat.open", bot="kami"))["ok"])
            fid = (await d.req("folder.open", bot="kami", cwd=str(env.home)))["result"]["session"]
            c, conn = env.clients["kami"], env.bridge.conns["kami"]
            n = len(c.calls)
            ops = {"chat.send": {"text": "hi"}, "chat.steer": {"text": "hi"}, "chat.interrupt": {}, "chat.discard": {},
                   "chat.command": {"text": "/status"}, "chat.attach": {"kind": "image", "name": "a.png", "data_base64": "aGk="},
                   "chat.set_model": {"model": "m", "provider": "p"}}
            for kind in ("folder", "her"):
                conn.folders[fid].kind = kind
                for op, more in ops.items():
                    await self.refused(s, op, bot="kami", session=fid, **more)
                    await self.refused(s, op, bot="kami", session=fid, phone=False, **more)
            self.assertEqual(len(c.calls), n)
            conn.folders[fid].kind = "folder"
            r = await s.req("chat.send", bot="kami", session="made-up", text="hi")
            self.assertEqual(r["error"]["code"], "not_found")
            # what a folder chat asks is on the phone's Needs you list, and is answered there
            for op, more in (("approval.respond", {"choice": "deny"}), ("clarify.respond", {"answer": "x"}),
                             ("clarify.save", {"question_id": "q1", "answer": "x", "rev": 0})):
                r = await s.req(op, bot="kami", session=fid, request_id="a1", **more)
                self.assertNotEqual((r.get("error") or {}).get("code"), "forbidden", r)
            self.assertTrue((await d.req("chat.send", bot="kami", session=fid, text="hi"))["ok"])
            conn.folders[fid].kind = "thread"
            self.assertTrue((await s.req("chat.send", bot="kami", session=fid, text="hi"))["ok"])

    async def test_a_phone_keeps_picks_as_the_computer_does_up_to_a_length(self):
        async with Env(("kami",)) as env:
            (env.home / "profiles" / "kami" / "config.yaml").write_text("clarify:\n  timeout: 300\n", encoding="utf-8")
            d, s = await self.open(env), await self.phone(env)
            await d.req("chat.open", bot="kami")
            await s.req("chat.open", bot="kami")
            c = env.clients["kami"]
            c.events.put_nowait({"jsonrpc": "2.0", "id": "srq-1", "method": "clarify", "params": {
                "session_id": MAIN_RUNTIME, "questions": [{"qid": "q1", "question": "For whom?", "choices": ["Users", "Devs"]},
                                                          {"qid": "q2", "question": "Leave out?"},
                                                          {"qid": "q3", "question": "Which API key?"}]}})
            await s.until(lambda ev: any(e["event"] == "clarify.request" for e in ev))
            to = {"bot": "kami", "request_id": "srq-1"}
            r = await s.req("clarify.save", **to, question_id="q1", answer="Users", rev=0)
            self.assertEqual(r.get("result"), {"saved": True, "rev": 1}, r)
            await d.until(lambda ev: any(e["event"] == "clarify.saved" for e in ev))  # the computer's page shows it
            self.assertTrue((await d.req("clarify.save", **to, question_id="q1", answer="Devs", rev=1))["result"]["saved"])
            r = await s.req("clarify.save", **to, question_id="q1", answer="Users", rev=1)
            self.assertEqual(r["result"], {"saved": False, "rev": 2, "answer": "Devs"})
            n = len(c.calls)
            for qid, answer, code in (("q2", "x" * (ob.PHONE_PICK_MAX + 1), "too_big"), ("q3", "made-up", "bad_request"),
                                      ("q9", "x", "bad_request")):
                r = await s.req("clarify.save", **to, question_id=qid, answer=answer, rev=0)
                self.assertEqual(r["error"]["code"], code, qid)
                self.assertNotIn("made-up", r["error"]["message"])
            r = await s.req("clarify.save", bot="kami", request_id="another", question_id="q1", answer="x", rev=0)
            self.assertEqual(r["error"]["code"], "already_resolved")
            r = await s.req("clarify.save", **to, session="made-up", question_id="q1", answer="x", rev=2)
            self.assertEqual(r["error"]["code"], "not_found")
            self.assertEqual(len(c.calls), n)
            self.assertTrue((await s.req("clarify.save", **to, question_id="q2", answer="x" * ob.PHONE_PICK_MAX, rev=0))["ok"])

    async def test_no_word_of_a_secure_prompt_goes_to_a_phone(self):
        async with Env(("kami",)) as env:
            s = await self.phone(env)
            await s.req("bots.list")
            await env.bridge.emit("secure.request", "kami", request_id="r0", kind="sudo", command="rm the disk")  # only a phone listens
            d = await self.open(env)
            await d.req("bots.list")
            for name in ("secure.request", "secure.a_kind_added_tomorrow"):
                await env.bridge.emit(name, "kami", request_id="r1", kind="sudo", command="rm the disk")
            await env.bridge.emit("bot.status", "kami", status="idle")
            for x in (s, d):
                await x.until(lambda ev: any(e["event"] == "bot.status" for e in ev))
            self.assertNotIn("rm the disk", json.dumps(s.events))
            self.assertEqual([e for e in s.events if e["event"].startswith("secure.")],
                             [{"event": "secure.waiting", "bot": "kami", "request_id": r, "kind": "sudo"} for r in ("r0", "r1")])
            self.assertEqual([e["event"] for e in d.events if e["event"].startswith("secure.")],
                             ["secure.request", "secure.a_kind_added_tomorrow"])


class PhoneAndAnotherComputer(PhoneCase):
    """An SSH bot from a phone is held to the same list, and nothing of the link reaches the phone."""

    _two = test_peer_threads.PeerThreads._two

    async def test_an_ssh_bot_is_held_to_the_phone_list_and_the_link_stays_on_the_computer(self):
        async with AsyncExitStack() as stack:
            local, remote, _desk = await self._two(stack)
            url = local.bridge.peers["mac"].url
            s = await self.phone(local)
            heard: list[str] = []
            send = ob.Bridge._send

            async def spy(bridge, ws, frame):
                if bridge is local.bridge:
                    heard.append(json.dumps(frame))
                return await send(bridge, ws, frame)
            with mock.patch.object(ob.Bridge, "_send", spy):
                self.assertIn("mac:mini", {b["name"] for b in (await s.req("bots.list"))["result"]["bots"]})
                c = remote.clients["mini"]
                n = len(c.calls)
                for op in sorted(set(local.bridge.ops) - ob.Bridge.PHONE_OPS):
                    await self.refused(s, op, bot="mac:mini")
                for more in ({}, {"session": "a-folder-chat"}, {"session": "a-thread", "queued": True}):
                    for text in ("/yolo", "/goal gate add touch marker", "/goal  GATE add touch marker", "/goal resume",
                                 "/goal@x gate add touch marker", "@file:a\n/goal gate add touch marker", "/retry", "/title -x"):
                        await self.refused(s, "chat.send", bot="mac:mini", text=text, **more)
                await self.refused(s, "chat.steer", bot="mac:mini", text="/goal gate add touch marker")
                await self.refused(s, "approval.respond", bot="mac:mini", request_id="a1", choice="always")
                await self.refused(s, "thread.create", bot="mac:mini", cwd="/tmp")
                with mock.patch.dict(local.bridge.peers["mac"].her, {"mini": "her-1"}):
                    r = await s.req("chat.send", bot="mac:mini", session="her-1", text="hi")
                    self.assertEqual(r["error"]["code"], "remote_bot")
                self.assertEqual(len(c.calls), n)
                for op in sorted(ob.Bridge.PHONE_OPS):
                    await s.req(op, bot="mac:mini")
                n = len(c.calls)
                with mock.patch.object(ob, "read_commands", return_value=[{"name": "goal", "hint": "[text]"}]):
                    await self.refused(s, "chat.send", bot="mac:mini", text="/goal tidy up")  # its Hermes has no `--`
                    await self.refused(s, "chat.send", bot="mac:mini", text="/context")  # and no such command
                link = "omher://terminal/" + "a" * 10
                await self.refused(s, "chat.send", bot="mac:mini", text=f"see {link}")
                self.assertEqual(len(c.calls), n)
                await s.req("chat.send", bot="mac:mini", text="/goal tidy up")
                self.assertEqual(c.find("slash.exec")[-1]["command"], "goal -- tidy up")
                self.assertTrue((await s.req("chat.send", bot="mac:mini", text="hello"))["ok"])
                c.push("message.start", {})
                c.push("message.complete", {"text": "done", "status": "complete"})
                await s.until(lambda ev: any(e["event"] == "turn.end" for e in ev))
            text = "\n".join(heard) + json.dumps(s.events)
            self.assertGreater(len(heard), len(local.bridge.ops))
            self.assertNotIn("token=", text.lower())
            self.assertNotIn(url.split("=")[1], text)
            self.assertNotIn(url.split("/?")[0], text)


if __name__ == "__main__":
    unittest.main()
