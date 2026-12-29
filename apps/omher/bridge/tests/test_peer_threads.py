"""Threads on a bot on another computer (#3172, BOUNDARY rule 31): a second, real bridge on loopback stands in for the
other computer's (its gateway is a ThreadClient). The local bridge forwards `thread.*` with the bare name, takes
`session=<thread>` on the chat ops only for an id the peer's bridge answered as a thread, passes that thread's events
back under the namespaced name, ends its live turn when the link drops, and still refuses folder chats, Restart and a
folder on this computer. No Hermes, no network beyond loopback."""
from __future__ import annotations

import base64
import sys
import unittest
from contextlib import AsyncExitStack
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import omher_bridge as ob  # noqa: E402
from test_bridge import BridgeCase  # noqa: E402
from test_thread_split import admitting, block  # noqa: E402
from test_threads import HermesStore, ThreadEnv, ok  # noqa: E402

PEER_TOKEN = "cd" * 16
PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 32).decode()


class PeerThreads(BridgeCase):
    async def _two(self, stack):
        local = await stack.enter_async_context(ThreadEnv(profiles=("kami",)))
        remote = ThreadEnv(HermesStore(), profiles=("mini",))
        remote.bridge.token = PEER_TOKEN
        await stack.enter_async_context(remote)
        s = await self.open(local)
        url = f"ws://127.0.0.1:{remote.port}/?token={PEER_TOKEN}"
        ok(await s.req("peers.attach", peer="mac", label="Mac mini", host="demo@host.example", url=url))
        ok(await s.req("chat.open", bot="mac:mini"))
        return local, remote, s

    async def test_create_send_stream_and_remove_a_thread_on_the_other_computer(self):
        async with AsyncExitStack() as stack:
            local, remote, s = await self._two(stack)
            made = ok(await s.req("thread.create", bot="mac:mini", key="press1"))
            tid = made["thread"]
            self.assertEqual(tid, "stored-th-1")
            self.assertEqual(made["cwd"], "")  # a folder over there is not a path here
            c = remote.clients["mini"]
            self.assertEqual(c.find("session.create")[-1]["request_id"], "omher-thread:mini:press1")  # the bare name
            self.assertEqual(local.connects, [])  # nothing local attached for a remote bot's thread
            await s.until(lambda ev: any(e["event"] == "thread.added" and e["bot"] == "mac:mini" for e in ev))
            ok(await s.req("chat.send", bot="mac:mini", session=tid, text="look at the nightly logs"))
            self.assertEqual(c.find("prompt.submit")[-1]["session_id"], "rt-stored-th-1")
            self.assertEqual(c.find("prompt.submit")[-1]["text"], "look at the nightly logs")
            c.push("message.start", {}, sid="rt-stored-th-1")
            c.push("message.delta", {"text": "rea"}, sid="rt-stored-th-1")
            c.push("message.complete", {"text": "reading", "status": "complete"}, sid="rt-stored-th-1")
            await s.until(lambda ev: any(e["event"] == "turn.end" and e.get("session") == tid for e in ev))
            ev = [e for e in s.events if e.get("session") == tid and e["event"] in ("turn.start", "delta", "message", "turn.end")]
            self.assertEqual([e["event"] for e in ev], ["turn.start", "delta", "message", "turn.end"])
            self.assertTrue(all(e["bot"] == "mac:mini" for e in ev), ev)
            # the main chat stays the main chat: no main-chat turn was started by the thread's send
            self.assertFalse(any(e["event"] == "turn.start" and e["bot"] == "mac:mini" and "session" not in e for e in s.events))
            listed = ok(await s.req("thread.list", bot="mac:mini"))["threads"]
            self.assertEqual([(t["thread"], t["cwd"]) for t in listed], [(tid, "")])
            opened = ok(await s.req("thread.open", bot="mac:mini", thread=tid))
            self.assertEqual([m["text"] for m in opened["messages"]], ["first", "answer"])
            # a file goes into that thread too, and only into a thread that computer answered
            client, staged = remote.clients["mini"], {"path": "/there/cache/a.png", "mime": "image/png"}
            rpc = client.rpc

            async def staging(method, **params):
                return {"attached": True, **staged} if method == "image.attach_bytes" else await rpc(method, **params)

            client.rpc = staging
            pic = {"kind": "image", "name": "a.png", "data_base64": PNG}
            aid = ok(await s.req("chat.attach", bot="mac:mini", session=tid, **pic))["attachment_id"]
            ok(await s.req("chat.send", bot="mac:mini", session=tid, text="look", attachment_ids=[aid]))
            self.assertEqual(client.find("prompt.submit")[-1]["attachments"], [staged])
            r = await s.req("chat.attach", bot="mac:mini", session="made-up", **pic)
            self.assertEqual(r["error"]["code"], "remote_bot")
            ok(await s.req("chat.interrupt", bot="mac:mini", session=tid))
            gone = ok(await s.req("thread.remove", bot="mac:mini", thread=tid))
            self.assertEqual(gone, {"thread": tid, "archived": True})
            self.assertTrue(remote.store.rows[tid]["archived"])  # archived in that Hermes, never deleted
            # once removed, the id no longer crosses
            r = await s.req("chat.send", bot="mac:mini", session=tid, text="again")
            self.assertEqual(r["error"]["code"], "remote_bot")

    async def test_open_a_bot_created_thread_from_its_announcement_before_relisting(self):
        async with AsyncExitStack() as stack:
            local, remote, s = await self._two(stack)
            ok(await s.req("chat.open", bot="kami"))
            for env, bot, name, label in ((local, "kami", "kami", "Local"), (remote, "mac:mini", "mini", "Remote")):
                with self.subTest(bot=bot):
                    missing = await s.req("thread.open", bot=bot, thread="missing-thread")
                    self.assertEqual(missing["error"], {"code": "not_found", "message": "no such thread"})
                    self.assertEqual(ok(await s.req("thread.list", bot=bot))["threads"], [])
                    task = {"title": f"{label} work", "task": f"Check the {label.lower()} logs"}
                    client = env.clients[name]
                    ok(await s.req("chat.send", bot=bot, text="Split out this task"))
                    client.push("message.start")
                    client.push("message.complete", {"text": block(task), "status": "complete"})
                    # The desktop adds the sidebar row directly from thread.split, without another thread.list.
                    await s.until(lambda ev: any(e["event"] == "thread.split" and e["bot"] == bot for e in ev))
                    row = next(e for e in s.events if e["event"] == "thread.split" and e["bot"] == bot)
                    tid = row["thread"]
                    sent = client.find("prompt.submit")[-1]
                    self.assertEqual(sent["session_id"], f"rt-{tid}")
                    # The fake gateway resumes the selected session with its saved task and its own reply,
                    # not the generic fixture messages. Both bots can have the same stored id.
                    reply = f"{label} logs checked."
                    env.store.rows[tid]["messages"] = [
                        {"role": "user", "text": sent["text"], "timestamp": 1.0, "row_id": 1},
                        {"role": "assistant", "text": reply, "timestamp": 2.0, "row_id": 2},
                    ]
                    opened = ok(await s.req("thread.open", bot=bot, thread=tid))
                    self.assertEqual((opened["thread"], opened["title"], opened["split"]), (tid, task["title"], True))
                    handoff, answer = opened["messages"]
                    self.assertEqual((handoff["kind"], handoff["split_task"]["task"]), ("split_task", task["task"]))
                    self.assertEqual((answer["role"], answer["text"]), ("assistant", reply))
                    listed, = ok(await s.req("thread.list", bot=bot))["threads"]
                    self.assertEqual((listed["thread"], listed["title"], listed["split"]), (tid, task["title"], True))

    async def test_a_thread_the_other_computers_bot_opens_in_a_project_brings_no_folder_here(self):
        """Rule 31: `thread.split` (and `thread.added`) of a peer's bot name a folder on that computer. The announcement
        crosses, the path does not; a bot of this computer keeps its own."""
        async with AsyncExitStack() as stack:
            local, remote, s = await self._two(stack)
            ok(await s.req("chat.open", bot="kami"))
            for env, bot, name in ((local, "kami", "kami"), (remote, "mac:mini", "mini")):
                with self.subTest(bot=bot):
                    folder = env.home / "fitness-app"
                    folder.mkdir()
                    client = env.clients[name]
                    client.answers["projects.tree"] = {"projects": [
                        {"id": "prj-fit", "label": "Fitness App", "path": str(folder), "folders": [str(folder)]}]}
                    ok(await s.req("chat.send", bot=bot, text="Split out this task"))
                    client.push("message.start")
                    client.push("message.complete", {"status": "complete", "text": block(
                        {"title": "Goal picker", "task": "Build it", "project": "Fitness App"})})
                    await s.until(lambda ev: any(e["event"] == "thread.split" and e["bot"] == bot for e in ev))
                    # the thread itself did start in the project's folder, on its own computer
                    self.assertEqual(client.find("session.create")[-1]["cwd"], str(folder))
                    row = next(e for e in s.events if e["event"] == "thread.split" and e["bot"] == bot)
                    if bot == "kami":
                        self.assertEqual(row["cwd"], str(folder))
                    else:
                        self.assertNotIn("cwd", row)
                        self.assertNotIn(str(folder), str([e for e in s.events if e["bot"] == bot]))
                    self.assertEqual((row["title"], row["task"]), ("Goal picker", "Build it"))
                    ok(await s.req("thread.open", bot=bot, thread=row["thread"]))  # its id was still learned
            link = local.bridge.peers["mac"]
            for event in ("thread.added", "thread.moved"):
                await local.bridge._peer_event(link, {"event": event, "bot": "mini", "thread": "stored-th-7", "title": "",
                                                      "cwd": "/home/demo/app"})
                await s.until(lambda ev: any(e["event"] == event and e.get("thread") == "stored-th-7" for e in ev))
                self.assertFalse(next(e for e in s.events if e["event"] == event and e.get("thread") == "stored-th-7").get("cwd"))

    async def test_a_route_card_of_the_other_computers_bot_names_its_own_message(self):
        async with AsyncExitStack() as stack:
            local, remote, s = await self._two(stack)
            tid = ok(await s.req("thread.create", bot="mac:mini", title="Nightly"))["thread"]
            c = remote.clients["mini"]
            c.answers["prompt.submit"] = admitting()
            a = ok(await s.req("chat.send", bot="mac:mini", text="look at picture A"))
            c.push("message.start", {}, admission_id="adm-1")
            await s.until(lambda ev: any(e["event"] == "turn.start" and e["bot"] == "mac:mini" for e in ev))
            b = ok(await s.req("chat.send", bot="mac:mini", text="and picture B", queued=True))
            c.push("message.complete", {"text": block({"thread": tid}, "omher-thread-route"), "status": "complete"})
            await s.until(lambda ev: any(e["event"] == "thread.route" for e in ev))
            ask = next(e for e in s.events if e["event"] == "thread.route")
            self.assertEqual((ask["bot"], ask["thread"]), ("mac:mini", tid))
            self.assertEqual((ask["input_id"], ask["admission_key"]), (a["input_id"], a["admission_key"]))
            self.assertNotEqual(ask["input_id"], b["input_id"])

    async def test_archive_only_the_owner_even_when_the_stored_ids_collide(self):
        async with AsyncExitStack() as stack:
            local, remote, s = await self._two(stack)
            ok(await s.req("chat.open", bot="kami"))
            tid = ok(await s.req("thread.create", bot="kami"))["thread"]
            self.assertEqual(ok(await s.req("thread.create", bot="mac:mini"))["thread"], tid)
            history = [{"role": "user", "text": "saved", "timestamp": 1.0, "row_id": 1}]
            for bot, env in (("kami", local), ("mac:mini", remote)):
                ok(await s.req("chat.send", bot=bot, session=tid, text="saved"))
                env.store.rows[tid]["messages"] = [dict(m) for m in history]
            client = remote.clients["mini"]
            client.push("message.start", {}, sid="rt-" + tid)
            await s.until(lambda events: any(e["event"] == "turn.start" and e.get("bot") == "mac:mini"
                                             and e.get("session") == tid for e in events))
            before = dict(local.store.rows[tid])
            self.assertEqual(ok(await s.req("thread.remove", bot="mac:mini", thread=tid)),
                             {"thread": tid, "archived": True})
            self.assertEqual(len(client.find("session.interrupt")), 1)
            self.assertEqual([p["session_id"] for p in client.find("session.mutate") if p["operation"] == "archive"], [tid])
            self.assertTrue(remote.store.rows[tid]["archived"])
            self.assertEqual(remote.store.rows[tid]["messages"], history)
            self.assertFalse(client.find("session.delete"))
            ok(await s.req("peers.detach", peer="mac"))
            url = f"ws://127.0.0.1:{remote.port}/?token={PEER_TOKEN}"
            ok(await s.req("peers.attach", peer="mac", label="Mac mini", host="demo@host.example", url=url))
            self.assertEqual(ok(await s.req("thread.list", bot="mac:mini"))["threads"], [])
            self.assertEqual([r["thread"] for r in ok(await s.req("thread.list", bot="kami"))["threads"]], [tid])
            self.assertEqual(local.store.rows[tid], before)
            self.assertFalse(local.clients["kami"].find("session.interrupt"))

    async def test_a_listed_thread_crosses_after_a_restart_of_this_bridge(self):
        async with AsyncExitStack() as stack:
            local, remote, s = await self._two(stack)
            tid = ok(await s.req("thread.create", bot="mac:mini", key="k"))["thread"]
            ok(await s.req("chat.send", bot="mac:mini", session=tid, text="first words"))
            # a fresh link (as after omher restarted) knows no thread until the peer lists it
            ok(await s.req("peers.detach", peer="mac"))
            url = f"ws://127.0.0.1:{remote.port}/?token={PEER_TOKEN}"
            ok(await s.req("peers.attach", peer="mac", label="Mac mini", host="demo@host.example", url=url))
            r = await s.req("chat.send", bot="mac:mini", session=tid, text="before list")
            self.assertEqual(r["error"]["code"], "remote_bot")
            self.assertEqual((await s.req("thread.open", bot="mac:mini", thread=tid))["error"]["code"], "not_found")
            listed = ok(await s.req("thread.list", bot="mac:mini"))["threads"]
            self.assertEqual([t["thread"] for t in listed], [tid])
            ok(await s.req("thread.open", bot="mac:mini", thread=tid))
            ok(await s.req("chat.send", bot="mac:mini", session=tid, text="after list"))
            self.assertEqual(remote.clients["mini"].find("prompt.submit")[-1]["text"], "after list")

    async def test_speed_offer_belongs_to_the_peers_thread(self):
        async with AsyncExitStack() as stack:
            local, remote, s = await self._two(stack)
            made = ok(await s.req("thread.create", bot="mac:mini"))
            tid = made["thread"]
            c = remote.clients["mini"]
            menu = {"value": "normal", "options": ["normal", "fast"]}

            def choose(params):
                menu["value"] = params["value"]
                return {"key": "fast", "value": menu["value"]}

            c.answers.update({"session.info": c.model_info, "config.get": menu, "config.set": choose})
            params = dict(bot="mac:mini", expected=tid, model=made["model"], provider=made["provider"])
            bad = await s.req("chat.speed", session="other", **params)
            self.assertEqual(bad["error"]["code"], "remote_bot")
            self.assertEqual(c.find("config.get"), [])
            offer = ok(await s.req("chat.speed", session=tid, **params))
            result = ok(await s.req("chat.speed", session=tid, **params, ticket=offer["ticket"], value="fast"))
            self.assertEqual(result["value"], "fast")
            self.assertEqual(c.find("config.set"), [{"key": "fast", "value": "fast", "session_id": "rt-" + tid}])
            self.assertEqual(local.connects, [])

    async def test_a_thread_over_there_takes_its_own_model(self):
        """`chat.set_model` with a thread of a bot on another computer crosses as the chat ops do, only for an id that
        computer's bridge answered as a thread, and is its Hermes' `session.mutate` on that thread alone; the model
        fields of `thread.create` and `thread.open` come back whole."""
        async with AsyncExitStack() as stack:
            local, remote, s = await self._two(stack)
            made = ok(await s.req("thread.create", bot="mac:mini"))
            tid = made["thread"]
            self.assertEqual((made["model"], made["provider"], made["reasoning_wire"]), ("claude-opus-5-5", "claude-proxy", ""))
            self.assertTrue(made["reasoning_levels"])
            c = remote.clients["mini"]
            r = ok(await s.req("chat.set_model", bot="mac:mini", session=tid, model="claude-sonnet-5-5", provider="claude-proxy"))
            self.assertEqual((r["model"], r["provider"]), ("claude-sonnet-5-5", "claude-proxy"))
            muts = [m for m in c.find("session.mutate") if m["operation"] == "model"]
            self.assertEqual([(m["session_id"], m["payload"]) for m in muts],
                             [("rt-" + tid, {"model": "claude-sonnet-5-5", "provider": "claude-proxy"})])
            opened = ok(await s.req("thread.open", bot="mac:mini", thread=tid))
            self.assertEqual((opened["model"], opened["reasoning_levels"]), ("claude-sonnet-5-5", made["reasoning_levels"]))
            self.assertEqual(ok(await s.req("chat.open", bot="mac:mini"))["model"], "claude-opus-5-5")
            self.assertEqual(local.connects, [])  # nothing of this computer's Hermes was asked
            # an id that computer never answered as a thread does not cross
            bad = await s.req("chat.set_model", bot="mac:mini", session="stored-th-99", model="claude-sonnet-5-5")
            self.assertEqual(bad["error"]["code"], "remote_bot")
            self.assertEqual(len([m for m in c.find("session.mutate") if m["operation"] == "model"]), 1)

    async def test_ids_the_peer_did_not_answer_and_this_computers_ops_stay_refused(self):
        async with AsyncExitStack() as stack:
            local, remote, s = await self._two(stack)
            c = remote.clients["mini"]
            before = len(c.find("prompt.submit"))
            # a made-up id, or the id of a folder chat over there: refused as a folder chat, nothing sent
            for sid in ("stored-folder-0", "stored-th-99", 7):
                r = await s.req("chat.send", bot="mac:mini", session=sid, text="x")
                self.assertEqual(r["error"]["code"], "remote_bot", sid)
                self.assertIn("Mac mini", r["error"]["message"])
            self.assertEqual(len(c.find("prompt.submit")), before)
            tid = ok(await s.req("thread.create", bot="mac:mini"))["thread"]
            # a thread id on an op that never takes a session there
            r = await s.req("panel.diff", bot="mac:mini", session=tid)
            self.assertEqual(r["error"]["code"], "remote_bot")
            # a folder here, folder chats and Restart: still this computer's
            r = await s.req("thread.create", bot="mac:mini", cwd=str(local.home))
            self.assertEqual(r["error"]["code"], "remote_bot")
            for op, extra in (("omh.delegated_fast", {"scope": "bot", "choice": "on"}),
                              ("folder.open", {"cwd": "/tmp"}), ("folder.close", {"session": tid}),
                              ("folder.resume", {"stored": tid}), ("bots.restart", {})):
                r = await s.req(op, bot="mac:mini", **extra)
                self.assertEqual(r["error"]["code"], "remote_bot", op)
            # the thread's PRs are read on this computer only, so not for a bot over there
            r = await s.req("thread.prs", bot="mac:mini", thread=tid)
            self.assertEqual(r["error"]["code"], "remote_bot")
            self.assertNotIn("thread.prs", ob.PEER_FORWARD)

    async def test_events_of_a_session_that_is_not_a_thread_are_dropped(self):
        async with AsyncExitStack() as stack:
            local, remote, s = await self._two(stack)
            link = local.bridge.peers["mac"]
            await local.bridge._peer_event(link, {"event": "delta", "bot": "mini", "session": "stored-folder-0", "text": "x"})
            self.assertFalse(any(e.get("session") == "stored-folder-0" for e in s.events))
            await local.bridge._peer_event(link, {"event": "thread.added", "bot": "mini", "thread": "stored-th-7", "title": ""})
            await local.bridge._peer_event(link, {"event": "delta", "bot": "mini", "session": "stored-th-7", "text": "y"})
            await s.until(lambda ev: any(e.get("session") == "stored-th-7" and e["event"] == "delta" for e in ev))
            await local.bridge._peer_event(link, {"event": "thread.removed", "bot": "mini", "thread": "stored-th-7"})
            n = len([e for e in s.events if e.get("session") == "stored-th-7"])
            await local.bridge._peer_event(link, {"event": "delta", "bot": "mini", "session": "stored-th-7", "text": "z"})
            self.assertEqual(len([e for e in s.events if e.get("session") == "stored-th-7"]), n)

    async def test_a_dropped_link_ends_the_threads_live_turn_as_stopped(self):
        async with AsyncExitStack() as stack:
            local, remote, s = await self._two(stack)
            tid = ok(await s.req("thread.create", bot="mac:mini"))["thread"]
            ok(await s.req("chat.send", bot="mac:mini", session=tid, text="long job"))
            remote.clients["mini"].push("message.start", {}, sid="rt-stored-th-1")
            await s.until(lambda ev: any(e["event"] == "turn.start" and e.get("session") == tid for e in ev))
            await remote.bridge.close()
            await s.until(lambda ev: any(e["event"] == "turn.end" and e.get("session") == tid for e in ev))
            end = [e for e in s.events if e["event"] == "turn.end" and e.get("session") == tid]
            self.assertEqual(len(end), 1)
            self.assertEqual(end[0]["outcome"], "interrupted")
            self.assertIn("Mac mini", end[0]["error"])
            self.assertEqual(len(remote.clients["mini"].find("prompt.submit")), 1)  # never resent


if __name__ == "__main__":
    unittest.main()
