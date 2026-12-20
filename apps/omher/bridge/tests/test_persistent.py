"""Rule 108. Exercise the real OMH controller over a local test socket and FakeGateway."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path
import sys
import threading
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_bridge import MAIN_RUNTIME, BridgeCase, Env, goal_control, ob  # noqa: E402


# Hermes 1.0.7 session_contract.AdmissionReceipt, before its owner claims an execution generation.
QUEUED = {"admission_id": "adm1", "ref": {"profile_id": "kami", "session_id": MAIN_RUNTIME},
          "sequence": 1, "status": "queued", "outcome": None, "authority_epoch": 1, "execution_generation": None}


class PersistentMode(BridgeCase):
    async def asyncSetUp(self):
        self.env = await self.enterAsyncContext(Env(answers={"session.control.read": goal_control(None)}))
        self.enterContext(mock.patch.dict(os.environ, {"OMH_HOME": str(self.env.home / "omh")}))
        self.env.bridge.local_desktop = True
        self.page = await self.open(self.env)
        await self.page.req("chat.open", bot="kami")
        self.gateway = self.env.clients["kami"]
        self.conn = self.env.bridge.conns["kami"]

    async def request(self, action="input", text="", **extra):
        res = await self.page.req("chat.persistent", bot="kami", session=MAIN_RUNTIME, action=action, text=text, **extra)
        self.assertTrue(res["ok"], res)
        return res["result"]

    async def waiting(self):
        first = await self.request(text="/persistent start Fix it. Don't stop until all tests pass.")
        self.assertEqual(first["state"], "active")
        self.assertIn("Fix it.", self.gateway.find("prompt.submit")[0]["text"])
        self.gateway.push("message.start", admission_id="adm1")
        self.gateway.push("tool.start", {"name": "terminal", "tool_id": "step", "args": {"command": "test"}})
        self.gateway.push("tool.complete", {"name": "terminal", "tool_id": "step", "result": '{"exit_code":0}'})
        self.gateway.push("message.complete", {"text": "Persistent: continue"}, admission_id="adm1")
        await self.page.until(lambda ev: any(e["event"] == "turn.end" for e in ev))
        self.assertEqual(self.conn.persistent.driver.status()["progress"], "1 step")
        view = await self.request("status")
        self.assertEqual(view["state"], "waiting")
        return view["ticket"]

    def set_policy(self, value):
        config = Path(self.conn.bot["path"]) / "config.yaml"
        config.write_text(f"plugins:\n  entries:\n    omh:\n      settings:\n        persistent_mode: {value}\n")

    async def test_legacy_loop_uses_only_the_foreground_controller(self):
        self.assertTrue((await self.request(text="/ulw-loop background Run the tests"))["handled"])
        self.assertFalse(self.gateway.find("prompt.submit"))
        first = await self.request(text="/ulw-loop Check the build")
        self.assertEqual(first["state"], "active")
        self.assertIn("Check the build", self.gateway.find("prompt.submit")[0]["text"])
        self.assertEqual((await self.request(text="/persistent pause"))["state"], "paused")
        self.set_policy("off")
        self.assertIn("disabled", (await self.request(text="/ulw-loop resume"))["line"])
        self.assertEqual(len(self.gateway.find("prompt.submit")), 1)

    async def test_graph_and_worker_shortcuts_use_installed_skills_only_for_tasks(self):
        cases = {
            "/dag Build the API": "/dag-ulw Build the API",
            "/Agents Fix the parser": "/ulw-work Fix the parser",
            "/dag": "/dag",
            "/dag status": "/dag status",
            "/agents": "/agents",
            "/agents list": "/agents list",
            "/dag What is a DAG?": "/dag What is a DAG?",
            "/dag-ulw Run the tests": "/dag-ulw Run the tests",
        }
        for text in cases:
            response = await self.page.req("chat.send", bot="kami", text=text)
            self.assertTrue(response["ok"], response)
        self.assertEqual([p["text"] for p in self.gateway.find("prompt.submit")], list(cases.values()))
        self.assertFalse(self.gateway.find("slash.exec"))

    async def test_slash_only_default_natural_opt_in_and_live_disable(self):
        self.assertFalse((await self.request(text="Keep going until done"))["handled"])
        self.assertFalse((await self.request(text="persistent verify the build"))["handled"])
        self.assertNotIn("persistent_natural", (await self.page.req("chat.open", bot="kami"))["result"])
        self.set_policy("natural")
        self.assertTrue((await self.page.req("chat.open", bot="kami"))["result"]["persistent_natural"])
        self.assertFalse((await self.request(text="persistent background verify the build"))["handled"])
        self.assertEqual((await self.request(text="Keep going until done"))["state"], "active")
        self.set_policy("off")
        self.assertFalse((await self.request(text="Keep going until done"))["handled"])
        for text in ["/persistent background Fix it", "/persistent start fix it", "/persistent resume"]:
            self.assertIn("disabled", (await self.request(text=text))["line"])
        self.assertEqual((await self.request("stop"))["state"], "stopped")
        self.assertEqual(len(self.gateway.find("prompt.submit")), 1)

    async def test_disabling_an_armed_profile_releases_the_next_ordinary_message(self):
        self.assertEqual((await self.request(text="/persistent start"))["state"], "armed")
        self.set_policy("off")
        self.assertFalse((await self.request(text="Just tell me the time."))["handled"])
        self.assertEqual((await self.request("status"))["state"], "paused")
        self.assertFalse(self.gateway.find("prompt.submit"))

    async def test_matching_start_before_receipt_admits_and_allows_a_real_resume(self):
        self.gateway.slow = {"prompt.submit"}
        start = asyncio.create_task(self.request(text="/persistent start Verify the build"))
        for _ in range(50):
            if self.gateway.find("prompt.submit"):
                break
            await asyncio.sleep(0.005)
        self.assertTrue(self.gateway.find("prompt.submit"))
        entered, release = asyncio.Event(), asyncio.Event()

        async def delayed(*_):
            entered.set()
            await release.wait()

        # In the middle of handling message.start, before the generic chat sets in_turn.
        with mock.patch.object(self.env.bridge, "_wake_notice", delayed):
            self.gateway.push("message.start", admission_id="adm1", execution_generation=3)
            try:
                await asyncio.wait_for(entered.wait(), 2)
                self.assertEqual((await start)["state"], "active")
                self.assertFalse(self.conn.in_turn)
                self.assertIsNone(self.conn.persistent.awaiting_start)
            finally:
                release.set()
        await self.page.until(lambda ev: any(e["event"] == "turn.start" for e in ev))
        self.gateway.push("message.complete", {"text": "Persistent: continue"}, admission_id="adm1")
        await self.page.until(lambda ev: any(e["event"] == "turn.end" for e in ev))
        self.assertEqual((await self.request("status"))["state"], "waiting")
        await self.request("pause")
        self.gateway.slow = set()
        self.assertEqual((await self.request("resume"))["state"], "active")
        self.assertEqual(len(self.gateway.find("prompt.submit")), 2)

    async def test_status_lookup_is_local_direct_read_only_and_does_not_arm_the_chat(self):
        self.set_policy("off")
        ob.persistent_contract()
        from omh.plugin_bundle.omh import persistent_background

        def lookup(profile, bot, target, *, board_root):
            self.assertIsNot(threading.current_thread(), threading.main_thread())
            self.assertEqual((profile, bot), (Path(self.conn.bot["path"]), "kami"))
            self.assertEqual((board_root, target), (self.env.home, "t_ab12cd34 docs"))
            return "Persistent task t_ab12cd34 · running"

        with (mock.patch.object(persistent_background, "task_status", side_effect=lookup) as read,
              mock.patch.object(ob, "run_hermes_kanban") as create):
            raw = await self.page.req("chat.persistent", bot="kami", session=MAIN_RUNTIME,
                                      action="task", task="t_ab12cd34")
            self.assertFalse(raw["ok"])
            first = await self.request(text="/persistent status t_ab12cd34 docs", board="other")
            self.assertIn("running", first["line"])
            self.assertNotIn("ticket", first)
            read.assert_called_once()
            create.assert_not_called()
        self.assertIsNone(self.conn.persistent)
        self.assertFalse(self.gateway.find("prompt.submit"))
        self.assertFalse(self.gateway.find("slash.exec"))

    async def test_background_uses_one_fixed_profile_and_private_stdin_without_a_foreground_turn(self):
        self.enterContext(mock.patch.object(ob, "hermes_path", return_value="/bin/hermes"))
        runner = self.enterContext(mock.patch.object(ob, "run_hermes_kanban",
            return_value=(0, '{"id":"t_ab12cd34","status":"ready","body":"secret"}', "")))
        text = "/persistent background --profile bad; do this"
        first = await self.request(text=text)
        self.assertIn("hermes -p kami kanban --board default show t_ab12cd34", first["line"])
        self.assertNotIn("secret", first["line"])
        self.assertNotIn("ticket", first)
        self.assertIsNone(self.conn.persistent.owner)
        runner.assert_called_once()
        argv, home = runner.call_args.args
        self.assertEqual(home, self.env.home)
        self.assertEqual(argv[:7], ["/bin/hermes", "-p", "kami", "kanban", "--board", "default", "create"])
        self.assertEqual(argv[8:14], ["--body-file", "-", "--assignee", "kami", "--workspace", "scratch"])
        self.assertNotIn("do this", " ".join(argv))
        self.assertTrue(runner.call_args.kwargs["body"].endswith("--profile bad; do this"))
        runner.return_value = (None, "secret", "secret")
        again = await self.request(text=text)
        self.assertIn("before retrying", again["line"])
        self.assertNotIn("secret", again["line"])
        self.assertEqual(runner.call_count, 2)
        self.assertEqual(argv, runner.call_args.args[0])  # deterministic idempotency key
        self.assertFalse(self.gateway.find("prompt.submit"))
        self.assertFalse(self.gateway.find("slash.exec"))

    async def test_background_pins_the_named_board_and_refuses_stale_or_conflicting_selectors(self):
        self.enterContext(mock.patch.object(ob, "hermes_path", return_value="/bin/hermes"))
        runner = self.enterContext(mock.patch.object(ob, "run_hermes_kanban",
            return_value=(0, '{"id":"t_ab12cd34","status":"ready"}', "")))
        folder = self.env.home / "kanban" / "boards" / "alpha"
        folder.mkdir(parents=True)
        (folder / "board.json").write_text("{}")
        selector = self.env.home / "kanban" / "current"
        selector.write_text("alpha\n")
        text = "/persistent background verify the build"
        await self.request(text=text, board="other")
        self.assertEqual(runner.call_args.args[0][4:7], ["--board", "alpha", "create"])
        with mock.patch.dict(os.environ, {"HERMES_KANBAN_BOARD": "other"}):
            with self.assertRaises(ValueError):
                ob._persistent_board(self.env.home)
        for value in ("../../bad", "missing", "alpha"):
            selector.write_text(value)
            (folder / "board.json").write_text('{"archived":true}')
            result = await self.page.req("chat.persistent", bot="kami", session=MAIN_RUNTIME, action="input", text=text)
            self.assertFalse(result["ok"])
        for name in ("default", "alpha"):
            selector.write_text(name)
            marker = folder.parent / name / "board.json"
            marker.parent.mkdir(exist_ok=True)
            marker.write_text('{"dispatch_enabled":false}')
            with self.assertRaises(ValueError):
                ob._persistent_board(self.env.home)
        runner.assert_called_once()

    async def test_background_rejects_raw_actions_workers_stale_chats_and_disabled_profiles(self):
        runner = self.enterContext(mock.patch.object(ob, "run_hermes_kanban"))
        params = dict(action="input", session=MAIN_RUNTIME, text="/persistent background verify the build")
        for override in ({"action": "background"}, {"session": "other"}, {"busy": True}):
            result = await self.page.req("chat.persistent", bot="kami", **{**params, **override})
            self.assertFalse(result["ok"])
        with mock.patch.dict(os.environ, {"HERMES_KANBAN_TASK": "already-running"}):
            result = await self.page.req("chat.persistent", bot="kami", **params)
            self.assertFalse(result["ok"])
        await self.request(text="/persistent start")
        self.assertFalse((await self.page.req("chat.persistent", bot="kami", **params))["ok"])
        self.set_policy("off")
        self.assertIn("disabled", (await self.request(text=params["text"]))["line"])
        self.assertNotIn("persistent_natural", (await self.page.req("chat.open", bot="kami"))["result"])
        runner.assert_not_called()
        self.assertFalse(self.gateway.find("prompt.submit"))

    async def test_leave_before_handoff_aborts_and_double_submit_is_refused(self):
        self.gateway.slow = {"session.control.read"}
        text = "/persistent background Verify the build"
        with mock.patch.object(ob, "run_hermes_kanban") as runner:
            first = asyncio.create_task(self.page.req("chat.persistent", bot="kami", session=MAIN_RUNTIME,
                                                      action="input", text=text))
            for _ in range(50):
                if self.gateway.find("session.control.read"):
                    break
                await asyncio.sleep(0.005)
            self.assertTrue(self.gateway.find("session.control.read"))
            second = await self.page.req("chat.persistent", bot="kami", session=MAIN_RUNTIME, action="input", text=text)
            self.assertFalse(second["ok"])
            await self.request("leave")
            self.assertFalse((await first)["ok"])
            runner.assert_not_called()

    async def test_open_signals_restore_only_for_a_local_chat_with_saved_state(self):
        async def opened():
            return (await self.page.req("chat.open", bot="kami"))["result"]

        with mock.patch.object(ob, "_PERSISTENT_MODULE", []), mock.patch.object(ob, "persistent_contract") as load:
            self.assertNotIn("persistent", await opened())
            load.assert_not_called()
        self.assertIsNone(self.conn.persistent)
        await self.request(text="/persistent start")
        self.assertTrue((await opened())["persistent"])
        self.conn.persistent = None  # a fresh bridge only has the controller's stored record
        self.assertTrue((await opened())["persistent"])
        self.assertIsNone(self.conn.persistent)
        self.env.bridge.local_desktop = False
        self.assertNotIn("persistent", await opened())

    async def test_leaving_during_cold_contract_load_cancels_the_input(self):
        contract = ob.persistent_contract()
        loading, release = threading.Event(), threading.Event()

        def delayed():
            loading.set()
            release.wait(3)
            return contract

        with mock.patch.object(ob, "_PERSISTENT_MODULE", []), mock.patch.object(ob, "persistent_contract", delayed):
            start = asyncio.create_task(self.request(text="/persistent start Verify the build"))
            try:
                self.assertTrue(await asyncio.to_thread(loading.wait, 2))
                await self.request("leave")
            finally:
                release.set()
            self.assertTrue((await start)["handled"])
        self.assertIsNone(self.conn.persistent)
        self.assertFalse(self.gateway.find("prompt.submit"))

    async def test_leave_cancels_a_cold_start_even_when_status_created_a_controller(self):
        contract = ob.persistent_contract()
        loading, release = threading.Event(), threading.Event()

        def delayed():
            loading.set()
            release.wait(3)
            return contract

        with mock.patch.object(ob, "_PERSISTENT_MODULE", []), mock.patch.object(ob, "persistent_contract", delayed):
            start = asyncio.create_task(self.request(text="/persistent start Verify the build"))
            try:
                self.assertTrue(await asyncio.to_thread(loading.wait, 2))
                ob._PERSISTENT_MODULE.append(contract)
                self.assertEqual((await self.request("status"))["state"], "idle")
                self.assertEqual((await self.request("leave"))["state"], "idle")
            finally:
                release.set()
            self.assertTrue((await start)["handled"])
        self.assertEqual(self.conn.persistent.driver.state, "idle")
        self.assertFalse(self.gateway.find("prompt.submit"))

    async def test_foreign_leave_does_not_revoke_the_owner(self):
        await self.request(text="/persistent start")
        epoch = self.conn.persistent_epoch
        other = await self.open(self.env)
        response = await other.req("chat.persistent", bot="kami", session=MAIN_RUNTIME, action="leave")
        self.assertEqual(response["error"]["code"], "busy")
        self.assertEqual(self.conn.persistent_epoch, epoch)
        self.assertEqual((await self.request("status"))["state"], "armed")

    async def test_only_local_human_input_can_arm_and_start(self):
        self.assertEqual(await self.request(text="How does persistent mode work?"), {"handled": False})
        self.assertEqual((await self.request(text="/persistent start"))["state"], "armed")
        self.assertEqual(self.gateway.find("prompt.submit"), [])
        self.assertEqual((await self.request(text="check this"))["state"], "active")
        self.assertEqual((await self.request(text="/persistent pause", busy=True))["state"], "paused")
        self.assertEqual((await self.request("resume"))["state"], "paused")
        self.assertEqual(len(self.gateway.find("prompt.submit")), 1)
        self.gateway.push("message.start", admission_id="adm1")
        self.gateway.push("message.complete", {"text": "Persistent: continue"}, admission_id="adm1")
        await self.page.until(lambda ev: any(e["event"] == "turn.end" for e in ev))
        # The pause revoked the first admission before its start. A late start cannot authorize a continuation.
        self.assertEqual((await self.request("resume"))["state"], "paused")
        self.assertEqual((await self.request(text="/persistent stop", busy=True))["state"], "stopped")
        self.assertEqual(len(self.gateway.find("prompt.submit")), 1)
        self.assertEqual(self.gateway.find("slash.exec"), [])

    async def test_no_timer_without_foreground_and_one_turn_per_ticket(self):
        ticket = await self.waiting()
        self.assertEqual((await self.request("tick", ticket=ticket))["state"], "waiting")
        self.conn.persistent.driver._due = 0
        self.assertEqual((await self.request("tick", ticket="stale"))["state"], "waiting")
        self.assertEqual(len(self.gateway.find("prompt.submit")), 1)
        await asyncio.gather(self.request("tick", ticket=ticket), self.request("tick", ticket=ticket))
        self.assertEqual([s["session_id"] for s in self.gateway.find("prompt.submit")], [MAIN_RUNTIME] * 2)

    async def test_decision_or_another_admission_never_supplies_progress(self):
        await self.request(text="/persistent start verify the build")
        self.gateway.push("message.start", admission_id="other")
        self.gateway.push("message.complete", {"text": "Persistent: complete"}, admission_id="other")
        await self.page.until(lambda ev: any(e["event"] == "turn.end" for e in ev))
        self.assertEqual((await self.request("status"))["state"], "paused")
        # The unrelated turn must not release the real admission or allow a duplicate.
        self.assertEqual((await self.request("resume"))["state"], "paused")
        self.assertEqual(len(self.gateway.find("prompt.submit")), 1)
        self.gateway.push("message.start", admission_id="adm1")
        self.gateway.push("message.complete", {"text": "Persistent: continue"}, admission_id="adm1")
        await self.page.until(lambda ev: sum(e["event"] == "turn.end" for e in ev) == 2)
        self.gateway.answers["prompt.submit"] = {**QUEUED, "admission_id": "adm2", "sequence": 2}
        self.assertEqual((await self.request("resume"))["state"], "paused")
        self.assertEqual(len(self.gateway.find("prompt.submit")), 1)
        await self.request("stop")
        self.assertEqual((await self.request(text="/persistent start Verify the build"))["state"], "active")
        self.gateway.push("message.start", admission_id="adm2")
        self.gateway.push("approval.request", {"prompt_id": "p1", "command": "build"})
        await self.page.until(lambda ev: any(e["event"] == "approval.request" for e in ev))
        self.assertEqual((await self.request("status"))["state"], "paused")
        self.assertEqual(self.gateway.find("approval.respond"), [])

    async def test_goal_and_queue_are_rechecked_before_the_next_turn(self):
        ticket = await self.waiting()
        self.conn.persistent.driver._due = 0
        self.gateway.answers["session.control.read"] = goal_control("active")
        self.assertEqual((await self.request("tick", ticket=ticket))["state"], "paused")
        self.assertEqual(len(self.gateway.find("prompt.submit")), 1)
        self.assertEqual(self.gateway.find("session.control"), [])
        self.gateway.answers["session.control.read"] = goal_control(None)
        self.assertEqual((await self.request("resume", busy=True))["state"], "paused")
        self.assertEqual(len(self.gateway.find("prompt.submit")), 1)

    async def test_disconnect_stale_window_peer_and_session_swap(self):
        ticket = await self.waiting()
        other = await self.open(self.env)
        for bot, sid in (("kami", MAIN_RUNTIME), ("kami", "another"), ("peer:kami", MAIN_RUNTIME)):
            res = await other.req("chat.persistent", bot=bot, session=sid, action="tick", ticket=ticket)
            self.assertFalse(res["ok"], res)
        await self.page.ws.close()
        for _ in range(50):
            if self.conn.persistent.driver.state == "paused":
                break
            await asyncio.sleep(0.01)
        self.assertEqual(self.conn.persistent.driver.state, "paused")
        self.assertEqual(len(self.gateway.find("prompt.submit")), 1)

    async def test_stop_revokes_a_ticket_during_the_gateway_read(self):
        ticket = await self.waiting()
        self.conn.persistent.driver._due = 0
        self.gateway.slow = {"session.control.read"}
        tick = asyncio.create_task(self.request("tick", ticket=ticket))
        for _ in range(50):
            if self.conn.persistent.pending:
                break
            await asyncio.sleep(0.005)
        self.assertTrue(self.conn.persistent.pending)
        await self.request("stop")
        self.assertEqual((await tick)["state"], "stopped")
        self.assertEqual(len(self.gateway.find("prompt.submit")), 1)

    async def test_live_child_delays_without_authorizing_or_spending_a_turn(self):
        ticket = await self.waiting()
        self.gateway.push("subagent.start", {"subagent_id": "child"})
        await self.page.until(lambda events: any(e["event"] == "subagent" for e in events))
        self.conn.persistent.driver._due = 0
        view = await self.request("tick", ticket=ticket)
        self.assertEqual(view["state"], "waiting")
        self.assertNotEqual(view["ticket"], ticket)
        self.assertEqual(self.conn.persistent.driver.status()["rounds"], 1)
        self.assertEqual(len(self.gateway.find("prompt.submit")), 1)
        self.gateway.push("subagent.complete", {"subagent_id": "child", "text": "Persistent: complete"})
        await self.page.until(lambda events: sum(e["event"] == "subagent" for e in events) == 2)
        self.assertEqual((await self.request("status"))["state"], "waiting")
        self.conn.persistent.driver._due = 0
        await self.request("tick", ticket=view["ticket"])
        self.assertEqual(len(self.gateway.find("prompt.submit")), 2)

    async def test_busy_objective_is_refused_and_normal_messages_are_never_submitted_during_classification(self):
        result = await self.page.req("chat.persistent", bot="kami", session=MAIN_RUNTIME, action="input",
                                     text="/persistent start verify the build", busy=True)
        self.assertEqual(result["error"]["code"], "busy")
        self.assertFalse((await self.request(text="Tell me about the bug."))["handled"])
        self.assertEqual(self.gateway.find("prompt.submit"), [])
        self.assertEqual(self.gateway.find("session.control.read"), [])

    async def test_hermes_queued_receipt_and_own_pending_snapshot_before_start(self):
        self.gateway.answers["session.control.read"] = {"control": {"goal": None, "loop": None, "heartbeat": None,
                                                                   "revision": "", "updated_at": None}}
        self.gateway.answers["prompt.submit"] = QUEUED
        self.gateway.slow = {"prompt.submit"}
        start = asyncio.create_task(self.request(text="/persistent start Verify the build"))
        for _ in range(50):
            if self.gateway.find("prompt.submit"):
                break
            await asyncio.sleep(0.005)
        [submitted] = self.gateway.find("prompt.submit")
        pending = {**QUEUED, "input_id": submitted["input_id"], "text": submitted["text"],
                   "steering": False, "automation": False}
        self.gateway.push("session.info", {"pending": [pending], "running": False})
        self.assertEqual((await start)["state"], "active")
        self.assertFalse(self.conn.persistent_queued)
        self.assertEqual(self.conn.persistent.awaiting_start, "adm1")
        self.gateway.push("session.info", {"pending": [pending]})
        self.gateway.push("message.start", {"turn_id": "turn1"}, admission_id="adm1", execution_generation=1)
        self.gateway.push("session.info", {"pending": [{**pending, "status": "started", "execution_generation": 1}]})
        self.gateway.push("message.complete", {"text": "Persistent: continue", "admission_id": "adm1",
                                               "status": "complete"}, admission_id="adm1", execution_generation=1)
        await self.page.until(lambda ev: any(e["event"] == "turn.end" for e in ev))
        view = await self.request("status")
        self.assertEqual(view["state"], "waiting")
        self.assertIsNone(self.conn.persistent.awaiting_start)
        self.assertEqual(len(self.gateway.find("prompt.submit")), 1)
        self.gateway.answers["prompt.submit"] = {**QUEUED, "admission_id": "adm2", "sequence": 2}
        self.conn.persistent.driver._due = 0
        await asyncio.gather(self.request("tick", ticket=view["ticket"]), self.request("tick", ticket=view["ticket"]))
        self.assertEqual(len(self.gateway.find("prompt.submit")), 2)
        self.assertEqual(self.conn.persistent.awaiting_start, "adm2")

    async def test_unidentified_queued_receipt_pauses(self):
        self.gateway.answers["prompt.submit"] = {"status": "queued"}
        view = await self.request(text="/persistent start Verify the build")
        self.assertEqual(view["state"], "paused")
        self.assertNotIn("ticket", view)
        self.assertEqual(len(self.gateway.find("prompt.submit")), 1)

    async def test_second_queued_message_is_not_our_admission(self):
        self.gateway.answers["prompt.submit"] = QUEUED
        await self.request(text="/persistent start Verify the build")
        self.gateway.push("session.info", {"pending": [QUEUED, {**QUEUED, "admission_id": "other"}]})
        self.gateway.push("message.start", admission_id="adm1", execution_generation=4)
        self.gateway.push("message.complete", {"text": "Persistent: continue"}, admission_id="adm1", execution_generation=4)
        await self.page.until(lambda ev: any(e["event"] == "turn.end" for e in ev))
        self.assertEqual((await self.request("status"))["state"], "paused")
        self.assertEqual(len(self.gateway.find("prompt.submit")), 1)

    async def test_persistent_start_emits_only_the_matching_opaque_turn_key(self):
        receipt = await self.request(text="/persistent start check changes")
        self.gateway.push("message.start", {"admission_id": "adm1"}, execution_generation=3)
        await self.page.until(lambda ev: any(e["event"] == "turn.start" for e in ev))
        start = next(e for e in self.page.events if e["event"] == "turn.start")
        self.assertNotIn("admission_id", start)
        self.assertEqual(start.get("admission_key"), receipt["admission_key"])

    async def test_stop_before_message_start_follows_only_its_own_admission_once(self):
        self.gateway.answers["prompt.submit"] = QUEUED
        await self.request(text="/persistent start finish the task")
        self.assertEqual((await self.request("stop"))["state"], "stopped")
        self.assertFalse(self.gateway.find("session.interrupt"))
        self.gateway.push("message.start", admission_id="other", execution_generation=5)
        self.gateway.push("message.complete", {"text": "done"}, admission_id="other")
        await self.page.until(lambda ev: any(e["event"] == "turn.end" for e in ev))
        self.assertFalse(self.gateway.find("session.interrupt"))
        self.gateway.push("message.start", admission_id="adm1", execution_generation=6)
        self.gateway.push("message.start", admission_id="adm1", execution_generation=6)
        self.gateway.push("message.complete", {"status": "interrupted"}, admission_id="adm1")
        await self.page.until(lambda ev: sum(e["event"] == "turn.end" for e in ev) == 2)
        self.assertEqual(self.gateway.find("session.interrupt"), [{"session_id": MAIN_RUNTIME, "execution_generation": 6}])
        self.assertEqual((await self.request("status"))["state"], "stopped")

    async def test_stop_while_submit_in_flight_can_match_the_late_receipt(self):
        # Hold the actual reply until the stop and matching start have both arrived.
        # A fixed delay can expire before the stop even reaches a busy test runner.
        submitted, release = asyncio.Event(), asyncio.Event()
        rpc = self.gateway.rpc

        async def hold_receipt(method, **params):
            reply = await rpc(method, **params)
            if method == "prompt.submit":
                submitted.set()
                await release.wait()
            return reply

        with mock.patch.object(self.gateway, "rpc", hold_receipt):
            start = asyncio.create_task(self.request(text="/persistent start Verify the build"))
            try:
                await asyncio.wait_for(submitted.wait(), 5)
                self.assertEqual((await self.request("stop"))["state"], "stopped")
                self.gateway.push("message.start", admission_id="adm1", execution_generation=7)
                await self.page.until(lambda ev: any(e["event"] == "turn.start" for e in ev))
            finally:
                release.set()
            self.assertEqual((await start)["state"], "stopped")
        self.assertEqual(self.gateway.find("session.interrupt"), [{"session_id": MAIN_RUNTIME, "execution_generation": 7}])

    async def test_stop_interrupts_only_the_observed_admission(self):
        await self.request(text="/persistent start finish the task")
        self.gateway.push("message.start", admission_id="adm1", execution_generation=4)
        await self.page.until(lambda ev: any(e["event"] == "turn.start" for e in ev))
        await self.request("stop")
        await self.request("stop")
        self.assertEqual(self.gateway.find("session.interrupt"), [{"session_id": MAIN_RUNTIME, "execution_generation": 4}])

    async def test_ordinary_send_and_leave_revoke_waiting_ticket(self):
        ticket = await self.waiting()
        self.conn.persistent.driver._due = 0
        self.assertFalse((await self.request(text="Instead, just tell me what changed."))["handled"])
        await self.request("tick", ticket=ticket)
        self.assertEqual(len(self.gateway.find("prompt.submit")), 1)
        self.assertEqual((await self.request("leave"))["state"], "paused")
        self.assertIsNone(self.conn.persistent.owner)

    async def test_server_or_missing_bundle_does_not_send_controls_to_hermes(self):
        self.env.bridge.local_desktop = False
        response = await self.page.req("chat.persistent", bot="kami", session=MAIN_RUNTIME, action="input", text="persistent fix")
        self.assertFalse(response["ok"])
        self.env.bridge.local_desktop = True
        with mock.patch.object(ob, "_PERSISTENT_MODULE", [None]):
            self.assertEqual((await self.request(text="/persistent start"))["state"], "unavailable")
            self.assertEqual((await self.request(text="/ulw-loop Check the build"))["state"], "unavailable")
            self.assertFalse((await self.request(text="ordinary message"))["handled"])
        self.assertFalse(self.gateway.find("prompt.submit"))
