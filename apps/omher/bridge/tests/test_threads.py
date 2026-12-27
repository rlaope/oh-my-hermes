"""Threads under a bot (`thread.*`): create, list (also after a bridge restart), open, send, remove = interrupt +
withdraw asks + archive in Hermes. The fake stands in for Hermes' canonical gateway (`session.mutate` rename/archive,
`request_id` as the create's retry key) and refuses what it refuses; `legacy=True` is the older tui gateway
(`session.title`, `session.archive`, `idempotency_key`). No Hermes, no network beyond loopback."""
from __future__ import annotations

import asyncio
import errno
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import omher_bridge as ob  # noqa: E402
import test_bridge  # noqa: E402
from symlink_support import CAN_SYMLINK, NO_SYMLINK  # noqa: E402
from test_bridge import BridgeCase, Env, FakeClient, GatewayRPCError, LEGACY_ONLY, MAIN_STORED  # noqa: E402


class HermesStore:
    """What survives a bridge restart: the profile's saved sessions (Hermes' state.db) and its idempotency keys."""

    def __init__(self):
        self.rows: dict[str, dict] = {}   # stored id -> {id, title, started_at, message_count, archived}
        self.keys: dict[str, str] = {}    # retry key (request_id, or idempotency_key on the legacy gateway) -> stored id
        self.requests: dict[str, dict] = {}  # canonical create fields frozen by request_id
        self.routes: dict[str, dict] = {}  # stored id -> the session route, independent of later Bot Chat picks
        self.n = 0
        self.omher: dict[str, bytes] = {}  # omher's own record files (~/.omher/*.json): a restart keeps them too


class ThreadClient(FakeClient):
    """FakeClient plus the session calls threads use, over a HermesStore shared by every connect."""

    def __init__(self, name, store: HermesStore, **kw):
        super().__init__(name, **kw)
        self.store = store
        self.running: set[str] = set()   # runtime ids whose turn runs
        self.pending_prompts: dict[str, list] = {}
        self.profile_info = dict(self.model_info)
        self.thread_info = store.routes

    def _rename(self, sid: str, title: str) -> dict:
        if any(r["title"] == title and r["id"] != sid for r in self.store.rows.values()):
            raise GatewayRPCError("request_failed")  # the canonical gateway's answer to a taken title
        self.store.rows[sid]["title"] = title
        return {"title": title}

    def _thread_sid(self, session_id: str) -> str | None:
        sid = session_id[3:] if session_id.startswith("rt-stored-th-") else session_id
        return sid if sid in self.store.rows else None

    async def rpc(self, method, *, _timeout=None, **params):
        st = self.store
        if method == "session.info" and method not in self.answers and method not in self.lacks:
            self.calls.append((method, params))
            if params["session_id"] != test_bridge.MAIN_RUNTIME:
                raise GatewayRPCError("not_found")
            return dict(self.model_info)
        if (method == "session.mutate" and params["session_id"] == test_bridge.MAIN_RUNTIME
                and params["operation"] == "model"):
            result = await super().rpc(method, _timeout=_timeout, **params)
            if result.get("status") not in ("confirmation_required", "deferred"):
                self.model_info.update({k: v for k, v in params["payload"].items() if k in ("model", "provider")})
            return result
        if method == "session.create" and str(params.get("title", "")).startswith(ob.THREAD_PREFIX):
            self.calls.append((method, params))
            self.refuse(method, params)
            key = params.get("idempotency_key") if self.legacy else params.get("request_id")
            if key and not self.legacy:
                # Hermes strips the placeholder title before comparing frozen launch fields (same_create_retry).
                request = {k: v for k, v in params.items() if k not in ("title", "request_id")}
                if st.requests.setdefault(key, request) != request:
                    raise GatewayRPCError("invalid_params", {"field": "request_id"})
            if key and key in st.keys:
                sid = st.keys[key]
            else:
                st.n += 1
                sid = f"stored-th-{st.n}"
                # a row only after the first prompt, as Hermes does (no "Untitled" litter)
                st.rows[sid] = {"id": sid, "title": params["title"], "started_at": 1000.0 + st.n, "message_count": 0,
                                "archived": False, "saved": False}
                self.thread_info[sid] = {**self.profile_info,
                                         **{k: params[k] for k in ("model", "provider") if k in params}}
                if key:
                    st.keys[key] = sid
            return {"session_id": f"rt-{sid}", "stored_session_id": sid, "messages": [], "subscription_id": f"sub-{sid}",
                    "info": {**self.thread_info[sid], "cwd": params.get("cwd") or "/home/me"}, "revision": 0,
                    "execution_generation": 0}
        if method == "session.list" and params.get("title") is None:
            self.calls.append((method, params))
            rows = [{k: r[k] for k in ("id", "title", "started_at", "message_count")} | {"source": "tui", "preview": ""}
                    | ({"cwd": r["cwd"]} if r.get("cwd") else {})
                    for r in st.rows.values() if r["saved"] and not r["archived"]]
            rows.append({"id": MAIN_STORED, "title": "omher · not a thread really", "source": "tui"})  # never listed
            q = params.get("query")
            if isinstance(q, str) and q:  # Hermes' stored search: only titles or ids containing it
                rows = [r for r in rows if q in str(r.get("title") or "") or q in str(r["id"])]
            return {"sessions": sorted(rows, key=lambda r: -float(r.get("started_at") or 0))}
        if method == "prompt.submit" and params["session_id"].startswith("rt-stored-th-"):
            self.calls.append((method, params))
            st.rows[params["session_id"][3:]]["saved"] = True
            st.rows[params["session_id"][3:]]["message_count"] += 1
            return {"status": "started", "admission_id": "adm", "execution_generation": 4}
        if method == "session.mutate" and self._thread_sid(params["session_id"]) and not self.legacy:
            self.calls.append((method, params))
            self.refuse(method, params)
            sid = self._thread_sid(params["session_id"])
            row = st.rows[sid]
            if params["expected_revision"] != row.get("revision", 0):
                raise GatewayRPCError("revision_conflict", {"reason": "revision_conflict",
                                                            "revision": row.get("revision", 0)})
            op, payload = params["operation"], params["payload"]
            if op == "rename" and set(payload) == {"title"}:
                out = self._rename(sid, payload["title"])
            elif op == "archive" and set(payload) == {"archived"}:
                row["archived"] = payload["archived"]
                out = {"archived": payload["archived"]}
            elif op == "model" and "model" in payload and set(payload) <= {"model", "provider"}:
                # a session-level pick: that session's own route, the profile's default and the main chat untouched
                if self.model_replies:
                    return self.model_replies.pop(0)
                self.thread_info[sid] = {**self.thread_info.get(sid, self.profile_info), **payload}
                out = {}
            elif op == "reasoning" and set(payload) == {"effort"}:
                self.thread_info[sid] = {**self.thread_info.get(sid, self.profile_info), "reasoning_effort": payload["effort"]}
                out = {}
            elif op == "workspace" and set(payload) == {"cwd"}:
                if params["session_id"] in self.running:
                    raise GatewayRPCError("session_busy", {"reason": "session_busy"})
                row["cwd"] = payload["cwd"]
                out = {"cwd": payload["cwd"]}
            elif op == "reset" and not payload:
                row["messages"] = []
                row["generation"] = row.get("generation", 0) + 1
                out = {
                    "target_session_id": f"{sid}-reset-{row['generation']}",
                    "previous_target_session_id": sid,
                    "execution_generation": row["generation"],
                }
            else:
                raise GatewayRPCError("invalid_params")
            row["revision"] = row.get("revision", 0) + 1
            return {"session_id": params["session_id"], "operation": op, "revision": row["revision"], **out}
        if method == "session.title" and params["session_id"].startswith("rt-stored-th-"):
            self.calls.append((method, params))
            self.refuse(method, params)
            if any(r["title"] == params["title"] for r in st.rows.values()):
                raise GatewayRPCError("Title already in use")
            st.rows[params["session_id"][3:]]["title"] = params["title"]
            return {"pending": False, "title": params["title"]}
        if method == "session.resume" and str(params.get("session_id", "")).startswith("stored-th-"):
            self.calls.append((method, params))
            sid = params["session_id"]
            return {"session_id": f"rt-{sid}", "stored_session_id": sid, "running": f"rt-{sid}" in self.running,
                    "messages": st.rows.get(sid, {}).get("messages", [
                        {"role": "user", "text": "first", "timestamp": 1.0, "row_id": 1},
                        {"role": "assistant", "text": "answer", "timestamp": 2.0, "row_id": 2},
                    ]),
                    "info": dict(self.thread_info.get(sid, self.profile_info)), "execution_generation": 5,
                    "prompts": self.pending_prompts.get(sid, [])}
        if method == "session.resume" and str(params.get("session_id", "")).startswith("rt-stored-th-"):
            # by its runtime id, as chat.set_model reads a thread before and after it mutates it
            self.calls.append((method, params))
            sid = params["session_id"][3:]
            return {"session_id": params["session_id"], "stored_session_id": sid,
                    "running": params["session_id"] in self.running, "messages": [],
                    "info": dict(self.thread_info.get(sid, self.profile_info)),
                    "revision": st.rows[sid].get("revision", 0), "execution_generation": 5, "prompts": []}
        if method == "session.archive":
            self.calls.append((method, params))
            self.refuse(method, params)
            st.rows[params["session_id"]]["archived"] = params.get("archived", True)
            return {"archived": True, "session_key": params["session_id"]}
        return await super().rpc(method, _timeout=_timeout, **params)


class ThreadEnv(Env):
    def __init__(self, store: HermesStore | None = None, **kw):
        super().__init__(**kw)
        self.store = store or HermesStore()
        for name, data in self.store.omher.items():  # the record files the bridge before this one left
            self.bridge.omher_home.mkdir(parents=True, exist_ok=True)
            (self.bridge.omher_home / name).write_bytes(data)

    async def __aexit__(self, *exc):
        await self.bridge.close()
        home = self.bridge.omher_home
        for p in (home.glob("*.json") if home.is_dir() else ()):
            self.store.omher[p.name] = p.read_bytes()
        self.tmp.cleanup()

    async def factory(self, stack, path: Path):
        name = "default" if path == self.home else path.name
        self.connects.append(name)
        c = self.clients[name] = ThreadClient(name, self.store, **self.client_kw)
        return c


def ok(r: dict) -> dict:
    assert r["ok"], r
    return r["result"]


class Threads(BridgeCase):
    # the main chat's route fake (test_bridge.BotsAndChat), by reference: importing the class would run its tests here
    COMPAT = test_bridge.BotsAndChat.COMPAT
    LADDER = test_bridge.BotsAndChat.LADDER
    hermes_route = test_bridge.BotsAndChat.hermes_route

    async def open(self, env):
        """A client as the app is one: the bot's main chat is open before its threads are listed."""
        s = await super().open(env)
        ok(await s.req("chat.open", bot="kami"))
        return s

    async def test_thread_and_folder_history_survive_a_read_error(self):
        async with ThreadEnv() as env:
            s = await self.open(env)
            home = env.bridge.omher_home
            old = ok(await s.req("thread.create", bot="kami", key="old"))["thread"]
            folder = ok(await s.req("folder.open", bot="kami", cwd=str(env.home)))
            real_open = os.open

            def fail_read(path, *args, **kwargs):
                if path in (home / ob.THREADS_FILE, home / ob.FOLDER_CHATS_FILE):
                    raise OSError(errno.EIO, "read failed")
                return real_open(path, *args, **kwargs)

            with mock.patch.object(os, "open", fail_read), self.assertLogs("omher.bridge", "ERROR") as logs:
                new = ok(await s.req("thread.create", bot="kami", key="new"))["thread"]
                other = ok(await s.req("folder.open", bot="kami", cwd=str(env.home)))
            self.assertFalse(other["recorded"])
            self.assertIn(new, env.bridge.conns["kami"].folders)
            self.assertEqual(sum("NOT recorded" in line for line in logs.output), 2)
            self.assertEqual(ob.thread_record_ids(home, "kami"), {old})
            self.assertTrue(ob.is_folder_chat(home, "kami", str(env.home), folder["stored"]))

    async def test_interim_progress_is_live_and_scoped_to_its_chat(self):
        async with ThreadEnv() as env:
            s = await self.open(env)
            tid = ok(await s.req("thread.create", bot="kami", key="progress"))["thread"]
            c = env.clients["kami"]
            for sid, session in (("unattached", None), (f"rt-{tid}", tid), (None, None)):
                scope = {"sid": sid} if sid else {}
                turn = sid or "main"
                c.push("message.start", {}, **scope)
                c.push("message.interim", {"text": "  "}, **scope)
                c.push("message.interim", {"text": 42}, **scope)
                c.push("reasoning.delta", {"text": "private reasoning"}, **scope)
                c.push("message.delta", {"text": "Checking files.\n", "turn_id": turn, "segment": 0}, **scope)
                c.push("message.interim", {"text": "Checking files.", "already_streamed": True,
                                           "turn_id": turn, "segment": 0, "reasoning": "another secret"}, **scope)
                c.push("message.interim", {"text": "Running tests.", "already_streamed": False}, **scope)
                c.push("message.complete", {"text": "Tests passed.", "admission_id": f"final-{turn}",
                                            "response_previewed": True}, **scope)
            await s.until(lambda ev: any(e["event"] == "turn.end" and "session" not in e for e in ev))
            self.assertNotIn("secret", str(s.events))
            self.assertNotIn("private reasoning", str(s.events))
            for session in (tid, None):
                ev = [e for e in s.events if e.get("session") == session and e["event"] in
                      ("turn.start", "delta", "progress", "message", "turn.end")]
                self.assertEqual([e["event"] for e in ev],
                                 ["turn.start", "delta", "progress", "progress", "message", "turn.end"])
                self.assertEqual([e["text"] for e in ev[2:5]], ["Checking files.", "Running tests.", "Tests passed."])
                self.assertIs(ev[2]["already_streamed"], True)
                self.assertIs(ev[3]["already_streamed"], False)
                self.assertEqual(ev[1]["segment_id"], ev[2]["id"])
                self.assertIs(ev[4]["settles_progress"], True)

    async def test_previewed_null_completion_is_not_the_same_as_silence(self):
        async with ThreadEnv() as env:
            s = await self.open(env)
            c = env.clients["kami"]
            for text in (None, ""):
                c.push("message.start")
                c.push("message.interim", {"text": "A preview.", "already_streamed": False})
                c.push("message.complete", {"text": text, "status": "complete", "response_previewed": True})
            await s.until(lambda ev: sum(e["event"] == "turn.end" for e in ev) == 2)
            final = [e for e in s.events if e["event"] == "message"]
            self.assertEqual([(e["text"], e["settles_progress"]) for e in final], [("", True)])

    async def test_create_list_restart_lists_it_once(self):
        store = HermesStore()
        async with ThreadEnv(store) as env:
            s = await self.open(env)
            made = ok(await s.req("thread.create", bot="kami", key="press1"))
            tid = made["thread"]
            self.assertEqual(tid, "stored-th-1")
            self.assertEqual(made["title"], "")
            create = env.clients["kami"].find("session.create")[-1]
            self.assertTrue(create["title"].startswith("omher · new thread "))
            self.assertNotIn("cwd", create)  # no cwd: the profile's own default
            self.assertEqual(create["request_id"], "omher-thread:kami:press1")  # the canonical gateway's retry key
            self.assertNotIn("idempotency_key", create)  # which it refuses with invalid_params
            # the same press again (a retry racing a restart) is the same thread, listed once
            again = ok(await s.req("thread.create", bot="kami", key="press1"))
            self.assertEqual(again["thread"], tid)
            listed = ok(await s.req("thread.list", bot="kami"))["threads"]
            self.assertEqual([t["thread"] for t in listed], [tid])
            ok(await s.req("chat.send", bot="kami", session=tid, text="OG 대시보드 502 원인 찾기 — gateway 로그부터 봐줘"))
            c = env.clients["kami"]
            self.assertEqual(c.find("prompt.submit")[-1]["session_id"], "rt-stored-th-1")
            self.assertEqual(c.find("session.mutate")[-1]["payload"], {"title": "omher · OG 대시보드 502 원인 찾기 — gateway 로그부터 봐줘"})
            self.assertEqual(c.find("session.title"), [])
            await s.until(lambda ev: any(e["event"] == "session.title" and e.get("session") == tid for e in ev))
        # a new bridge on the same Hermes: the thread comes back from session.list, once, named
        async with ThreadEnv(store) as env2:
            s2 = await self.open(env2)
            again = ok(await s2.req("thread.list", bot="kami"))["threads"]
            self.assertEqual([(t["thread"], t["title"]) for t in again],
                             [(tid, "OG 대시보드 502 원인 찾기 — gateway 로그부터 봐줘")])
            self.assertNotIn(MAIN_STORED, [t["thread"] for t in again])  # the main chat is never a thread
            ok(await s2.req("thread.create", bot="kami", key="press1"))  # the old key, after the restart
            self.assertEqual(len(ok(await s2.req("thread.list", bot="kami"))["threads"]), 1)
            opened = ok(await s2.req("thread.open", bot="kami", thread=tid))
            self.assertEqual([m["text"] for m in opened["messages"]], ["first", "answer"])
            ok(await s2.req("chat.send", bot="kami", session=tid, text="and the retry policy?"))
            self.assertEqual(env2.clients["kami"].find("prompt.submit")[-1]["session_id"], "rt-stored-th-1")
            self.assertEqual(env2.clients["kami"].find("session.mutate"), [])  # already named

    async def test_a_listed_thread_carries_the_folder_hermes_saved(self):
        """F6: after a restart a thread is listed before it is attached; its row carries the cwd Hermes saved for the
        session (state.db `sessions.cwd`, read-only), so the terminal's next tab starts there. None saved: ""."""
        import sqlite3
        store = HermesStore()
        async with ThreadEnv(store) as env:
            s = await self.open(env)
            tid = ok(await s.req("thread.create", bot="kami"))["thread"]
            ok(await s.req("chat.send", bot="kami", session=tid, text="first"))
            other = ok(await s.req("thread.create", bot="kami"))["thread"]
            ok(await s.req("chat.send", bot="kami", session=other, text="second"))
        async with ThreadEnv(store) as env2:  # a new bridge on the same Hermes: nothing attached yet
            con = sqlite3.connect(env2.home / "profiles" / "kami" / "state.db")
            con.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT, cwd TEXT)")
            con.execute("INSERT INTO sessions VALUES (?, 'tui', '/work/restored')", (tid,))
            con.execute("INSERT INTO sessions VALUES (?, 'tui', NULL)", (other,))
            con.commit()
            con.close()
            s2 = await self.open(env2)
            rows = {t["thread"]: t["cwd"] for t in ok(await s2.req("thread.list", bot="kami"))["threads"]}
            self.assertEqual(rows, {tid: "/work/restored", other: ""})

    async def test_a_plugin_or_automation_made_by_a_thread_shows_in_that_thread(self):
        """A plugin folder or cron job that appears while exactly one thread's turn ran (and the main chat's did not)
        is announced with that thread's ``session``, so its card shows in the thread, not in the main chat. With the
        main chat's turn also running, or two threads, which chat made it is not known: the main chat, as before."""
        import json
        async with ThreadEnv(HermesStore()) as env:
            s = await self.open(env)
            prof = env.home / "profiles" / "kami"
            (prof / "cron").mkdir(parents=True, exist_ok=True)
            (prof / "cron" / "jobs.json").write_text(json.dumps({"jobs": []}))
            env.bridge.poll_plugins()
            env.bridge.poll_routines()
            tid = ok(await s.req("thread.create", bot="kami"))["thread"]

            async def added(name):
                await s.until(lambda ev: any(e["event"] == "plugin.added" and e["name"] == name for e in ev))
                return [e for e in s.events if e["event"] == "plugin.added" and e["name"] == name][-1]
            conn = env.bridge.conns["kami"]
            th = conn.folders[tid]
            # the thread's turn runs (the main chat's does not): what appears now is the thread's
            th.in_turn = True
            (prof / "plugins" / "catalog-cache").mkdir(parents=True)
            self.assertEqual(await env.bridge.poll_plugins_once(), 1)
            (prof / "cron" / "jobs.json").write_text(json.dumps({"jobs": [{"id": "j1", "name": "nightly", "schedule": {"display": "every 1d"}}]}))
            await env.bridge.poll_routines_once()
            await s.until(lambda ev: any(e["event"] == "routine.added" for e in ev))
            plug = await added("catalog-cache")
            job = [e for e in s.events if e["event"] == "routine.added"][-1]
            self.assertEqual((plug["name"], plug.get("session")), ("catalog-cache", tid))
            self.assertEqual(job.get("session"), tid)
            # a turn that just ended still counts (the folder is seen on the next poll)
            th.in_turn = False
            th.turn_seen = env.bridge.clock()
            (prof / "plugins" / "two").mkdir()
            await env.bridge.poll_plugins_once()
            self.assertEqual((await added("two")).get("session"), tid)
            # the main chat's turn runs too: not known which made it -> main chat (no session)
            conn.in_turn = True
            (prof / "plugins" / "three").mkdir()
            await env.bridge.poll_plugins_once()
            self.assertNotIn("session", (await added("three")))
            conn.in_turn = False
            conn.turn_seen = -1e9
            # two threads ran: main chat
            other = ok(await s.req("thread.create", bot="kami"))["thread"]
            conn.folders[other].in_turn = True
            (prof / "plugins" / "four").mkdir()
            await env.bridge.poll_plugins_once()
            self.assertNotIn("session", (await added("four")))
            # nothing ran for long (both old): main chat
            for f in conn.folders.values():
                f.in_turn, f.turn_seen = False, -1e9
            (prof / "plugins" / "five").mkdir()
            await env.bridge.poll_plugins_once()
            self.assertNotIn("session", (await added("five")))

    async def test_an_image_pasted_in_a_thread_is_attached_and_sent_there(self):
        """A thread's composer takes files as the main chat's does: chat.attach with the thread's session stages the
        image in that thread's own Hermes session, and its id is good only for that thread's next chat.send."""
        import base64
        png = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16).decode()
        async with ThreadEnv(HermesStore()) as env:
            s = await self.open(env)
            tid = ok(await s.req("thread.create", bot="kami"))["thread"]
            c = env.clients["kami"]
            orig = c.rpc

            async def staging(method, **params):
                if method == "image.attach_bytes":
                    c.calls.append((method, params))
                    return {"attached": True, "path": "/h/cache/images/upload_1.png", "mime": "image/png",
                            "text": "[User attached image: upload_1.png]"}
                return await orig(method, **params)

            c.rpc = staging
            att = ok(await s.req("chat.attach", bot="kami", session=tid, kind="image", name="pasted", data_base64=png))
            self.assertEqual(c.find("image.attach_bytes")[-1]["session_id"], "rt-stored-th-1")  # the thread's, not main
            aid = att["attachment_id"]
            # the main chat cannot spend the thread's image
            cross = await s.req("chat.send", bot="kami", text="steal", attachment_ids=[aid])
            self.assertEqual(cross["error"]["code"], "bad_request")
            ok(await s.req("chat.send", bot="kami", session=tid, text="[User attached image: upload_1.png]",
                           attachment_ids=[aid]))
            sub = c.find("prompt.submit")[-1]
            self.assertEqual(sub["session_id"], "rt-stored-th-1")
            self.assertEqual(sub["attachments"], [{"path": "/h/cache/images/upload_1.png", "mime": "image/png"}])
            # a session the bridge did not make is never attached to
            other = await s.req("chat.attach", bot="kami", session="20261108_235229_aaaf70c4", kind="image",
                                name="a.png", data_base64=png)
            self.assertEqual(other["error"]["code"], "not_found")
            self.assertEqual(len(c.find("image.attach_bytes")), 1)

    async def test_send_to_unknown_refused_and_main_cannot_be_removed(self):
        async with ThreadEnv() as env:
            s = await self.open(env)
            r = await s.req("chat.send", bot="kami", session="stored-th-99", text="hi")
            self.assertEqual(r["error"]["code"], "not_found")
            for tid in (MAIN_STORED, "rt-main"):
                r = await s.req("thread.remove", bot="kami", thread=tid)
                self.assertFalse(r["ok"])
                self.assertEqual(r["error"]["code"], "bad_request")
            r = await s.req("thread.remove", bot="kami", thread="someone-elses-session")
            self.assertEqual(r["error"]["code"], "not_found")
            r = await s.req("thread.open", bot="kami", thread="someone-elses-session")
            self.assertEqual(r["error"]["code"], "not_found")
            c = env.clients["kami"]
            self.assertEqual(c.find("session.archive"), [])
            self.assertEqual(c.find("session.mutate"), [])
            self.assertEqual([x["session_id"] for x in c.find("prompt.submit")], [])

    async def test_steer_in_a_thread_carries_that_threads_generation_and_a_foreign_id_is_refused(self):
        """Steer queue in a thread: `chat.steer {session}` steers that thread's running turn (its runtime id and its
        own execution_generation, not the main chat's); an id the bridge did not create or list is refused."""
        from test_steer_queue import steer_answers
        async with ThreadEnv() as env:
            s = await self.open(env)
            tid = ok(await s.req("thread.create", bot="kami"))["thread"]
            ok(await s.req("chat.send", bot="kami", session=tid, text="first running task"))
            c = env.clients["kami"]
            c.push("message.start", {}, sid="rt-" + tid, execution_generation=7)
            await s.until(lambda ev: any(e["event"] == "turn.start" and e.get("session") == tid for e in ev))
            steer_answers(env, {"status": "queued"})
            self.assertEqual(ok(await s.req("chat.steer", bot="kami", session=tid, text="keep the old timeout")),
                             {"status": "queued"})
            [call] = c.find("session.steer")
            self.assertEqual((call["session_id"], call["text"], call["execution_generation"]),
                             ("rt-" + tid, "keep the old timeout", 7))
            for sid in ("someone-elses-session", MAIN_STORED, "rt-" + tid):
                r = await s.req("chat.steer", bot="kami", session=sid, text="x")
                self.assertEqual(r["error"]["code"], "not_found", sid)
            self.assertEqual(len(c.find("session.steer")), 1)
            self.assertEqual([x["session_id"] for x in c.find("prompt.submit")], ["rt-" + tid])

    async def test_new_thread_takes_the_main_pick_once_and_only_from_that_bot(self):
        async with ThreadEnv(profiles=("kami", "other")) as env:
            profile = env.home / "profiles" / "kami" / "config.yaml"
            original = "model:\n  default: gemini-4-neon\n  provider: google-ai-ultra\n"
            profile.write_text(original)
            s = await self.open(env)
            c = env.clients["kami"]
            c.profile_info = {"model": "gemini-4-neon", "provider": "google-ai-ultra"}
            c.model_info = {**c.profile_info, "reasoning_effort": "high", "base_url": "https://unused.invalid"}
            main = {"model": "openai/gpt-6.3-astra", "provider": "nous-portal"}
            ok(await s.req("chat.set_model", bot="kami", **main))
            made = ok(await s.req("thread.create", bot="kami", key="first", model="ignored", provider="ignored"))
            tid = made["thread"]
            self.assertEqual({k: made[k] for k in main}, main)
            [create] = c.find("session.create")
            self.assertEqual(set(create), {"title", "follow_profile_config", "request_id", "model", "provider"})
            self.assertIs(create["follow_profile_config"], True)
            self.assertEqual({k: create[k] for k in main}, main)
            self.assertEqual(c.find("session.info"), [{"session_id": test_bridge.MAIN_RUNTIME}])
            # A retry cannot reapply the parent choice over a child's own picked route.
            own = {"model": "gpt-6-sol", "provider": "openai-codex"}
            ok(await s.req("chat.set_model", bot="kami", session=tid, **own))
            retry = ok(await s.req("thread.create", bot="kami", key="first"))
            self.assertEqual(retry["thread"], tid)
            self.assertEqual({k: retry[k] for k in own}, own)
            sibling = ok(await s.req("thread.create", bot="kami", key="second"))
            self.assertEqual({k: sibling[k] for k in main}, main)
            ok(await s.req("chat.set_model", bot="kami", **c.profile_info))
            latest = ok(await s.req("thread.create", bot="kami", key="third"))
            self.assertEqual({k: latest[k] for k in main}, c.profile_info)
            self.assertFalse(set(main) & c.find("session.create")[-1].keys())
            for thread, route in ((tid, own), (sibling["thread"], main)):
                reopened = ok(await s.req("thread.open", bot="kami", thread=thread))
                self.assertEqual({k: reopened[k] for k in main}, route)
            self.assertEqual(len(c.find("session.mutate")), 3)  # only the explicit picks
            self.assertEqual(profile.read_text(), original)
            ok(await s.req("thread.create", bot="other"))
            self.assertFalse(set(main) & env.clients["other"].find("session.create")[-1].keys())

    async def test_same_key_racing_or_retried_after_a_pick_is_one_thread(self):
        async with ThreadEnv() as env:
            s = await self.open(env)
            c = env.clients["kami"]
            args = dict(bot="kami", key="same", title="Leave my title alone")
            a, b = await asyncio.gather(s.req("thread.create", **args), s.req("thread.create", **args))
            tid = ok(a)["thread"]
            self.assertEqual(ok(b)["thread"], tid)
            ok(await s.req("chat.set_model", bot="kami", model="astra", provider="nous-portal"))
            self.assertEqual(ok(await s.req("thread.create", **args))["thread"], tid)
            self.assertEqual(len(c.find("session.create")), 1)
            self.assertEqual(len(c.find("session.info")), 1)
            self.assertEqual(len([e for e in s.events if e["event"] == "thread.added"]), 1)
            self.assertEqual(env.store.rows[tid]["title"], ob.THREAD_PREFIX + args["title"])
            self.assertFalse((await s.req("thread.create", cwd=str(HERE), **args))["ok"])

    async def test_retry_after_lost_reply_freezes_the_original_route_even_if_empty(self):
        for pinned in (True, False):
            async with ThreadEnv() as env:
                s = await self.open(env)
                c = env.clients["kami"]
                if pinned:
                    ok(await s.req("chat.set_model", bot="kami", model="astra", provider="nous-portal"))
                first = c.rpc

                async def lose_reply(method, **params):
                    reply = await first(method, **params)
                    if method == "session.create":
                        raise TimeoutError("response lost after acceptance")
                    return reply

                c.rpc = lose_reply
                self.assertFalse((await s.req("thread.create", bot="kami", key="lost"))["ok"])
                c.rpc = first
                ok(await s.req("chat.set_model", bot="kami", model="sol", provider="openai-codex"))
                made = ok(await s.req("thread.create", bot="kami", key="lost"))
                self.assertEqual(made["model"], "astra" if pinned else c.profile_info["model"])
                self.assertEqual(len(env.store.rows), 1)
                original, retry = c.find("session.create")
                self.assertNotEqual(original["title"], retry["title"])
                self.assertEqual({**original, "title": retry["title"]}, retry)

    async def test_restart_cannot_turn_a_frozen_route_conflict_into_a_legacy_create(self):
        store = HermesStore()
        async with ThreadEnv(store) as env:
            s = await self.open(env)
            ok(await s.req("chat.set_model", bot="kami", model="astra", provider="nous-portal"))
            ok(await s.req("thread.create", bot="kami", key="frozen"))
        async with ThreadEnv(store) as env:
            s = await self.open(env)
            self.assertFalse((await s.req("thread.create", bot="kami", key="frozen"))["ok"])
            [refused] = env.clients["kami"].find("session.create")
            self.assertIn("request_id", refused)
            self.assertEqual(len(store.rows), 1)

    async def test_deferred_refusal_matches_only_the_latest_pick_despite_a_metadata_refresh(self):
        async with ThreadEnv() as env:
            s = await self.open(env)
            c = env.clients["kami"]
            sid = test_bridge.MAIN_RUNTIME
            c.push("message.start")
            c.model_replies.extend([{"status": "deferred", "revision": 7, "execution_generation": 3}] * 2)
            old = ok(await s.req("chat.set_model", bot="kami", model="old", provider="nous-portal"))
            picked = ok(await s.req("chat.set_model", bot="kami", model="sol", provider="openai-codex"))
            self.assertEqual((picked["status"], picked["target_model"], picked["target_provider"]),
                             ("deferred", "sol", "openai-codex"))
            self.assertEqual(picked["model"], c.model_info["model"])
            self.assertNotEqual(old["request_id"], picked["request_id"])
            refused = {"operation": "model", "session_id": sid, "status": "refused", "reason": "model_resolution_failed",
                       "target_model": "sol", "model": c.model_info["model"], "provider": c.model_info["provider"]}
            c.push("session.updated", dict(refused, target_model="old"))
            c.push("session.updated", dict(refused, revision=6))
            c.push("session.updated", dict(refused, execution_generation=2))
            c.push("session.updated", dict(refused, session_id="unrelated"))
            c.push("session.updated", {"operation": "rename", "session_id": sid, "revision": 11})
            c.push("status.update", {"text": "before refusal"})
            await s.until(lambda ev: any(e.get("text") == "before refusal" for e in ev))
            self.assertNotIn("model.outcome", s.kinds())
            c.push("session.updated", refused)  # Hermes' refusals need not carry a revision
            c.push("session.updated", refused)
            c.push("status.update", {"text": "after refusal"})
            await s.until(lambda ev: any(e.get("text") == "after refusal" for e in ev))
            [out] = [e for e in s.events if e["event"] == "model.outcome"]
            self.assertNotIn("session", out)
            self.assertEqual((out["bot"], out["request_id"], out["status"], out["target_model"]),
                             ("kami", picked["request_id"], "refused", "sol"))
            self.assertEqual((out["model"], out["provider"], out["message"]),
                             (picked["model"], picked["provider"], "model_resolution_failed"))
            self.assertEqual(len(c.find("session.mutate")), 2)
            self.assertEqual(env.bridge.conns["kami"].revision, 11)

    async def test_deferred_confirmation_is_reported_only_for_the_thread_without_replaying_or_confirming(self):
        async with ThreadEnv() as env:
            s = await self.open(env)
            c = env.clients["kami"]
            tid = ok(await s.req("thread.create", bot="kami"))["thread"]
            sid = "rt-" + tid
            c.push("message.start", sid=sid)
            c.model_replies.append({"status": "deferred"})
            picked = ok(await s.req("chat.set_model", bot="kami", session=tid, model="astra", provider="nous-portal"))
            self.assertEqual(picked["status"], "deferred")
            ask = {"operation": "model", "session_id": sid, "status": "confirmation_required",
                   "target_model": "astra", "target_provider": "nous-portal", "confirm_message": "Check cost first",
                   "confirm": "private-token", "payload": {"model": "astra", "provider": "nous-portal"},
                   "committed_model": "previous", "committed_provider": "my-provider"}
            c.push("session.updated", ask, sid=test_bridge.MAIN_RUNTIME)
            c.push("session.updated", dict(ask, target_provider="another-provider", payload={}), sid=sid)
            c.push("status.update", {"text": "before confirmation"}, sid=sid)
            await s.until(lambda ev: any(e.get("text") == "before confirmation" for e in ev))
            self.assertNotIn("model.outcome", s.kinds())
            c.push("session.updated", ask, sid=sid)
            c.push("status.update", {"text": "after confirmation"}, sid=sid)
            await s.until(lambda ev: any(e.get("text") == "after confirmation" for e in ev))
            [out] = [e for e in s.events if e["event"] == "model.outcome"]
            self.assertEqual((out["session"], out["request_id"], out["target_model"], out["status"]),
                             (tid, picked["request_id"], "astra", "confirmation_required"))
            self.assertEqual((out["message"], out["model"], out["provider"]),
                             ("Check cost first", "previous", "my-provider"))
            self.assertNotIn("private-token", str(out))
            self.assertNotIn("payload", out)
            [mutation] = [m for m in c.find("session.mutate") if m["operation"] == "model"]
            self.assertEqual(mutation["session_id"], sid)
            self.assertIsNone(env.bridge.conns["kami"].main_pick)

    async def test_deferred_outcome_can_race_the_mutation_reply_and_an_immediate_pick_supersedes_it(self):
        async with ThreadEnv() as env:
            s = await self.open(env)
            c = env.clients["kami"]
            rpc = c.rpc
            refused = {"operation": "model", "session_id": test_bridge.MAIN_RUNTIME, "status": "refused",
                       "target_model": "sol", "reason": "model_resolution_failed", **c.model_info}

            async def early(method, **params):
                if method == "session.mutate" and params["operation"] == "model":
                    c.push("session.updated", refused)
                    await asyncio.sleep(0)  # let the pump take the decision before the RPC answers
                return await rpc(method, **params)

            c.model_replies.extend([{"status": "deferred"}] * 2)
            c.rpc = early
            queued = ok(await s.req("chat.set_model", bot="kami", model="sol", provider="openai-codex"))
            c.rpc = rpc
            ok(await s.req("chat.set_model", bot="kami", model="sol", provider="openai-codex"))
            ok(await s.req("chat.set_model", bot="kami", model="astra", provider="nous-portal"))
            c.push("session.updated", refused)
            c.push("status.update", {"text": "after stale refusal"})
            await s.until(lambda ev: any(e.get("text") == "after stale refusal" for e in ev))
            [out] = [e for e in s.events if e["event"] == "model.outcome"]
            self.assertEqual(out["request_id"], queued["request_id"])
            ok(await s.req("thread.create", bot="kami"))
            self.assertEqual(c.find("session.create")[-1]["model"], "astra")

    async def test_deferred_commit_overtaking_readback_keeps_its_fences(self):
        async with ThreadEnv() as env:
            s = await self.open(env)
            c = env.clients["kami"]
            rpc = c.rpc
            route = {"model": "sol", "provider": "openai-codex"}

            async def delayed_readback(method, **params):
                snap = await rpc(method, **params)
                if method == "session.resume":
                    c.push("session.updated", {"operation": "model", "session_id": test_bridge.MAIN_RUNTIME,
                                               "revision": 8, "execution_generation": 4, **route})
                    await s.until(lambda ev: any(e["event"] == "model.outcome" for e in ev))
                return snap

            c.model_replies.append({"status": "deferred"})
            c.rpc = delayed_readback
            queued = ok(await s.req("chat.set_model", bot="kami", **route))
            c.rpc = rpc
            [out] = [e for e in s.events if e["event"] == "model.outcome"]
            self.assertEqual((out["request_id"], out["status"]), (queued["request_id"], "applied"))
            ok(await s.req("models.options", bot="kami"))  # another stale readback must not undo the decision
            ok(await s.req("chat.set_model", bot="kami", reasoning="low"))
            mutation = c.find("session.mutate")[-1]
            self.assertEqual((mutation["expected_revision"], mutation["expected_generation"]), (8, 4))

    async def test_resident_default_stale_profile_and_deferred_pick_are_not_inherited(self):
        async with ThreadEnv() as env:
            s = await self.open(env)
            c = env.clients["kami"]
            c.model_info.update(model="old-default", provider="old-provider", lazy=False)
            ok(await s.req("thread.create", bot="kami"))
            self.assertNotIn("model", c.find("session.create")[-1])
            ok(await s.req("chat.set_model", bot="kami", model="astra", provider="nous-portal"))
            c.model_replies.append({"status": "deferred"})
            queued = ok(await s.req("chat.set_model", bot="kami", model="sol", provider="openai-codex"))
            ok(await s.req("thread.create", bot="kami"))
            self.assertEqual(c.find("session.create")[-1]["model"], "astra")  # previous committed pick
            receipt = {"operation": "model", "model": "sol", "provider": "openai-codex",
                       "session_id": test_bridge.MAIN_RUNTIME, "revision": 8, "execution_generation": 4}
            c.push("session.updated", dict(receipt, model="old"))
            c.push("session.updated", dict(receipt, revision=7, execution_generation=3))
            c.push("session.updated", {"operation": "rename", "revision": 10})
            c.push("status.update", {"text": "before commit"})
            await s.until(lambda ev: any(e.get("text") == "before commit" for e in ev))
            self.assertNotIn("model.outcome", s.kinds())
            c.push("session.updated", receipt)
            c.push("status.update", {"text": "pick committed"})
            await s.until(lambda ev: any(e.get("text") == "pick committed" for e in ev))
            [out] = [e for e in s.events if e["event"] == "model.outcome"]
            self.assertEqual((out["status"], out["request_id"], out["model"], out["provider"]),
                             ("applied", queued["request_id"], "sol", "openai-codex"))
            self.assertEqual(env.bridge.conns["kami"].revision, 10)
            c.model_info.update(model="sol", provider="openai-codex")
            ok(await s.req("thread.create", bot="kami"))
            self.assertEqual(c.find("session.create")[-1]["model"], "sol")
            (env.home / "profiles" / "kami" / "config.yaml").write_text(
                "model:\n  default: gemini-4-neon\n  provider: google-ai-ultra\n")
            ok(await s.req("thread.create", bot="kami"))
            self.assertNotIn("model", c.find("session.create")[-1])
            self.assertNotIn("provider", c.find("session.create")[-1])

    async def test_split_uses_main_route_before_submitting_first_task(self):
        async with ThreadEnv() as env:
            s = await self.open(env)
            c = env.clients["kami"]
            route = {"model": "openai/gpt-6.3-astra", "provider": "nous-portal"}
            ok(await s.req("chat.set_model", bot="kami", **route))
            ok(await s.req("chat.send", bot="kami", text="Open a thread to check the build."))
            c.push("message.start")
            c.push("message.complete", {"text": '```omher-thread\n{"title":"Build","task":"Check the build"}\n```',
                                        "status": "complete", "persisted_turn": {"final_assistant_row_id": 77}})
            await s.until(lambda ev: any(e["event"] == "thread.split" for e in ev))
            [create] = c.find("session.create")
            self.assertEqual({k: create[k] for k in route}, route)
            tid = next(e["thread"] for e in s.events if e["event"] == "thread.split")
            self.assertEqual(c.find("prompt.submit")[-1]["session_id"], "rt-" + tid)
            self.assertEqual([m["operation"] for m in c.find("session.mutate")], ["model", "rename"])

    async def test_cold_thread_create_uses_only_an_existing_bot_chat(self):
        for exists in (True, False):
            with self.subTest(exists=exists):
                async with ThreadEnv(bot_chat=exists) as env:
                    s = await super().open(env)  # no chat.open yet
                    route = {"model": "openai/gpt-6.3-astra", "provider": "nous-portal"}
                    env.client_kw["answers"] = {"session.resume": {"session_id": test_bridge.MAIN_RUNTIME,
                                                                 "info": {**route, "lazy": True}}}
                    ok(await s.req("thread.create", bot="kami"))
                    c = env.clients["kami"]
                    [create] = c.find("session.create")
                    self.assertTrue(create["title"].startswith(ob.THREAD_PREFIX))
                    self.assertEqual({k: create[k] for k in route if k in create}, route if exists else {})
                    self.assertEqual(c.find("session.resume"), [{"session_id": MAIN_STORED}] if exists else [])

    async def test_no_partial_or_guessed_route_when_main_info_is_unavailable(self):
        missing = GatewayRPCError("method not found")
        missing.code = -32601
        for info in ({"model": "astra"}, {"provider": "nous-portal"}, {"model": "x", "provider": "auto"},
                     {"model": 42, "provider": "other"}, GatewayRPCError("unknown_method"), missing):
            with self.subTest(info=info):
                async with ThreadEnv(answers={"session.info": info}) as env:
                    s = await self.open(env)
                    ok(await s.req("thread.create", bot="kami"))
                    [create] = env.clients["kami"].find("session.create")
                    self.assertFalse({"model", "provider"} & create.keys())

    async def test_refused_main_route_read_does_not_create_on_a_different_route(self):
        async with ThreadEnv(answers={"session.info": GatewayRPCError("permission_denied")}) as env:
            s = await self.open(env)
            self.assertFalse((await s.req("thread.create", bot="kami"))["ok"])
            self.assertEqual(env.clients["kami"].find("session.create"), [])

    async def test_a_thread_takes_its_own_model_and_the_main_chat_keeps_its_own(self):
        """A thread starts on the bot's model (`thread.create`, `thread.open` say it with the level its route sends
        and that route's levels). `chat.set_model {session: thread}` is Hermes' own `session.mutate` on that thread's
        session alone: the main chat and another thread stay on theirs, and an id the bridge did not create or list
        is refused before any call."""
        with self.hermes_route():
            async with ThreadEnv() as env:
                s = await self.open(env)
                c = env.clients["kami"]
                made = ok(await s.req("thread.create", bot="kami"))
                tid, other = made["thread"], ok(await s.req("thread.create", bot="kami"))["thread"]
                self.assertEqual((made["model"], made["provider"], made["reasoning"], made["reasoning_wire"]),
                                 ("claude-opus-5-5", "claude-proxy", "high", ""))
                self.assertEqual(made["reasoning_levels"], list(self.COMPAT))

                r = ok(await s.req("chat.set_model", bot="kami", session=tid, model="gpt-6-sol", provider="openai-codex",
                                   reasoning="max"))
                self.assertEqual((r["model"], r["provider"], r["reasoning"]), ("gpt-6-sol", "openai-codex", "max"))
                self.assertEqual(r["reasoning_levels"], ["none", "low", "medium", "high", "xhigh", "max"])
                muts = [m for m in c.find("session.mutate") if m["operation"] in ("model", "reasoning")]
                self.assertEqual([(m["session_id"], m["operation"], m["payload"]) for m in muts],
                                 [("rt-" + tid, "model", {"model": "gpt-6-sol", "provider": "openai-codex"}),
                                  ("rt-" + tid, "reasoning", {"effort": "max"})])

                # the thread reads back on its own model; the other thread and the main chat on the bot's
                opened = ok(await s.req("thread.open", bot="kami", thread=tid))
                self.assertEqual((opened["model"], opened["provider"], opened["reasoning"]),
                                 ("gpt-6-sol", "openai-codex", "max"))
                self.assertEqual(opened["reasoning_levels"], ["none", "low", "medium", "high", "xhigh", "max"])
                kept = ok(await s.req("thread.open", bot="kami", thread=other))
                self.assertEqual((kept["model"], kept["provider"], kept["reasoning_levels"]),
                                 ("claude-opus-5-5", "claude-proxy", list(self.COMPAT)))
                main = ok(await s.req("chat.open", bot="kami"))
                self.assertEqual((main["model"], main["provider"]), ("claude-opus-5-5", "claude-proxy"))

                before = len(c.find("session.mutate"))
                for sid in ("someone-elses-session", MAIN_STORED, "rt-" + tid):
                    bad = await s.req("chat.set_model", bot="kami", session=sid, model="gpt-6-sol")
                    self.assertEqual(bad["error"]["code"], "not_found", sid)
                self.assertEqual(len(c.find("session.mutate")), before)

    async def _restart_with_thread(self):
        store = HermesStore()
        async with ThreadEnv(store) as first:
            s = await self.open(first)
            tid = ok(await s.req("thread.create", bot="kami"))["thread"]
            ok(await s.req("chat.send", bot="kami", session=tid, text="work"))
        env = await self.enterAsyncContext(ThreadEnv(store))
        return env, await self.open(env), tid

    async def test_remove_after_restart_attaches_and_interrupts_a_running_thread_before_archive(self):
        env, s, tid = await self._restart_with_thread()
        c = env.clients["kami"]
        c.running.add("rt-" + tid)
        c.active = [{"session_key": tid, "status": "working"}]
        self.assertTrue(ok(await s.req("thread.list", bot="kami"))["threads"][0]["running"])
        self.assertNotIn(tid, env.bridge.conns["kami"].folders)
        ok(await s.req("thread.remove", bot="kami", thread=tid))
        self.assertEqual(c.find("session.interrupt"), [{"session_id": "rt-" + tid, "execution_generation": 5}])
        self.assertTrue(env.store.rows[tid]["archived"])
        self.assertEqual(ok(await s.req("thread.list", bot="kami"))["threads"], [])

    async def test_stop_and_remove_joins_an_automatic_open_already_in_flight(self):
        env, s, tid = await self._restart_with_thread()
        c = env.clients["kami"]
        c.running.add("rt-" + tid)
        c.active = [{"session_key": tid, "status": "working"}]
        ok(await s.req("thread.list", bot="kami"))
        entered, joined = asyncio.Event(), asyncio.Event()
        rpc, join = c.rpc, env.bridge._join_opening

        async def hold_resume(method, **params):
            result = await rpc(method, **params)
            if method == "session.resume" and params["session_id"] == tid:
                entered.set()
                await asyncio.wait_for(joined.wait(), 2)
            return result

        async def joining(pending):
            joined.set()
            return await join(pending)

        with mock.patch.object(c, "rpc", hold_resume), mock.patch.object(env.bridge, "_join_opening", joining):
            opening = asyncio.create_task(s.req("thread.open", bot="kami", thread=tid))
            await asyncio.wait_for(entered.wait(), 2)
            ok(await s.req("thread.remove", bot="kami", thread=tid))
            ok(await opening)
        self.assertEqual(len([r for r in c.find("session.resume") if r["session_id"] == tid]), 1)
        self.assertEqual(c.find("session.interrupt"), [{"session_id": "rt-" + tid, "execution_generation": 5}])
        self.assertNotIn(tid, env.bridge.conns["kami"].folders)
        self.assertEqual(ok(await s.req("thread.list", bot="kami"))["threads"], [])

    async def test_an_idle_thread_resume_arriving_after_archive_does_not_reattach_it(self):
        env, s, tid = await self._restart_with_thread()
        c = env.clients["kami"]
        self.assertFalse(ok(await s.req("thread.list", bot="kami"))["threads"][0]["running"])
        entered, release = asyncio.Event(), asyncio.Event()
        rpc = c.rpc

        async def hold_resume(method, **params):
            result = await rpc(method, **params)
            if method == "session.resume" and params["session_id"] == tid:
                entered.set()
                await release.wait()
            return result

        with mock.patch.object(c, "rpc", hold_resume):
            opening = asyncio.create_task(s.req("thread.open", bot="kami", thread=tid))
            await asyncio.wait_for(entered.wait(), 2)
            try:
                ok(await s.req("thread.remove", bot="kami", thread=tid))
            finally:
                release.set()
            self.assertFalse((await opening)["ok"])
        self.assertNotIn(tid, env.bridge.conns["kami"].folders)
        self.assertEqual(ok(await s.req("thread.list", bot="kami"))["threads"], [])

    async def test_remove_interrupts_then_archives_in_order(self):
        async with ThreadEnv() as env:
            s = await self.open(env)
            tid = ok(await s.req("thread.create", bot="kami"))["thread"]
            ok(await s.req("chat.send", bot="kami", session=tid, text="long job"))
            c = env.clients["kami"]
            c.push("message.start", {}, sid="rt-" + tid)
            await s.until(lambda ev: any(e["event"] == "turn.start" and e.get("session") == tid for e in ev))
            res = ok(await s.req("thread.remove", bot="kami", thread=tid))
            self.assertEqual(res, {"thread": tid, "archived": True})
            order = [m if m != "session.mutate" else p["operation"] for m, p in c.calls
                     if m in ("session.interrupt", "session.detach") or (m == "session.mutate" and p["operation"] == "archive")]
            self.assertEqual(order, ["session.interrupt", "archive", "session.detach"])
            self.assertEqual(c.find("session.interrupt")[-1]["session_id"], "rt-" + tid)
            archive = c.find("session.mutate")[-1]
            self.assertEqual((archive["session_id"], archive["operation"], archive["payload"]),
                             (tid, "archive", {"archived": True}))
            self.assertEqual(c.find("session.detach")[-1]["end_reason"], "omher_archive")
            await s.until(lambda ev: any(e["event"] == "thread.removed" and e["thread"] == tid for e in ev))
            ends = [e for e in s.events if e["event"] == "turn.end" and e.get("session") == tid]
            self.assertEqual([e["outcome"] for e in ends], ["interrupted"])
            # gone: no longer listed, sends refused, archived (not deleted) in Hermes
            self.assertEqual(ok(await s.req("thread.list", bot="kami"))["threads"], [])
            r = await s.req("chat.send", bot="kami", session=tid, text="still there?")
            self.assertEqual(r["error"]["code"], "not_found")
            self.assertTrue(env.store.rows[tid]["archived"])
            self.assertNotIn("session.delete", [m for m, _ in c.calls])

    async def test_remove_idle_thread_archives_without_interrupt(self):
        async with ThreadEnv() as env:
            s = await self.open(env)
            tid = ok(await s.req("thread.create", bot="kami"))["thread"]
            ok(await s.req("thread.remove", bot="kami", thread=tid))
            c = env.clients["kami"]
            self.assertEqual(c.find("session.interrupt"), [])
            self.assertEqual([m["operation"] for m in c.find("session.mutate")], ["archive"])
            self.assertTrue(env.store.rows[tid]["archived"])

    async def test_remove_withdraws_a_waiting_approval(self):
        async with ThreadEnv() as env:
            s = await self.open(env)
            tid = ok(await s.req("thread.create", bot="kami"))["thread"]
            ok(await s.req("chat.send", bot="kami", session=tid, text="clean up build/"))
            c = env.clients["kami"]
            c.push("message.start", {}, sid="rt-" + tid)
            c.push("approval.request", {"prompt_id": "ap1", "command": "rm -rf build", "description": "Delete"},
                   sid="rt-" + tid, execution_generation=2)
            await s.until(lambda ev: any(e["event"] == "approval.request" and e.get("session") == tid for e in ev))
            ok(await s.req("thread.remove", bot="kami", thread=tid))
            await s.until(lambda ev: any(e["event"] == "prompt.expired" and e.get("session") == tid for e in ev))
            gone = [e for e in s.events if e["event"] == "prompt.expired"][0]
            self.assertEqual((gone["request_id"], gone["reason"]), ("ap1", "cancelled"))
            # the expiry comes before the archive's thread.removed, so the Needs-you list drops it first
            kinds = [e["event"] for e in s.events if e.get("session") == tid or e.get("thread") == tid]
            self.assertLess(kinds.index("prompt.expired"), kinds.index("thread.removed"))
            # and nothing answers it on the person's behalf
            self.assertEqual(c.find("approval.respond"), [])

    async def test_cancel_makes_no_call(self):
        """The confirm's Cancel sends nothing: the bridge sees no thread op, Hermes sees no interrupt or archive."""
        async with ThreadEnv() as env:
            s = await self.open(env)
            tid = ok(await s.req("thread.create", bot="kami"))["thread"]
            before = list(env.clients["kami"].calls)
            # (the app's Cancel is a no-op; the bridge side of that is that nothing arrives)
            await asyncio.sleep(0.05)
            self.assertEqual(env.clients["kami"].calls, before)
            self.assertEqual([t["thread"] for t in ok(await s.req("thread.list", bot="kami"))["threads"]], [tid])

    async def test_remote_only_project_thread(self):
        store = HermesStore()
        args = {"bot": "kami", "project_id": "p1", "key": "press"}
        async with ThreadEnv(store, profiles=("kami", "other")) as env:
            s = await self.open(env)
            c = env.clients["kami"]
            folder = env.home / "project"
            folder.mkdir()
            project = {"id": "p1", "label": "Docs", "path": str(folder), "folders": [str(env.home)]}
            c.answers["projects.tree"] = {"projects": [project]}
            tid = ok(await s.req("thread.project", **args))["thread"]
            self.assertEqual(ok(await s.req("thread.project", **args))["thread"], tid)
            create = c.find("session.create")[-1]
            self.assertEqual((create["cwd"], create["cwd_explicit"]), (str(folder), True))
            self.assertNotIn("project_id", create)
            ok(await s.req("chat.send", bot="kami", session=tid, text="first"))
            for pid in (None, "", "Docs", "P1", str(folder), "other-profile"):
                self.assertFalse((await s.req("thread.project", bot="kami", project_id=pid))["ok"])
            self.assertFalse((await s.req("thread.project", bot="kami", project_id="p1", cwd=str(env.home)))["ok"])
            ok(await s.req("chat.open", bot="other"))
            env.clients["other"].answers["projects.tree"] = {"projects": [{**project, "id": "p2"}]}
            self.assertFalse((await s.req("thread.project", bot="other", project_id="p1"))["ok"])
            self.assertFalse((await s.req("thread.project", bot="kami", project_id="p2"))["ok"])
            folder.rmdir()  # no fallback to the still valid secondary folder
            self.assertFalse((await s.req("thread.project", bot="kami", project_id="p1"))["ok"])
            folder.mkdir()
            c.answers["projects.tree"] = {"projects": []}  # no cached grant
            self.assertFalse((await s.req("thread.project", bot="kami", project_id="p1"))["ok"])
            c.answers["projects.tree"] = {"projects": [{**project, "isAuto": True}]}
            self.assertFalse((await s.req("thread.project", bot="kami", project_id="p1"))["ok"])
            c.answers.pop("projects.tree")
            c.lacks.add("projects.tree")
            self.assertFalse((await s.req("thread.project", bot="kami", project_id="p1"))["ok"])
            self.assertEqual(store.n, 1)
        async with ThreadEnv(store) as env:
            import sqlite3
            db = sqlite3.connect(env.home / "profiles" / "kami" / "state.db")
            db.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT, cwd TEXT)")
            db.execute("INSERT INTO sessions VALUES (?, 'tui', ?)", (tid, create["cwd"]))
            db.commit()
            db.close()
            s = await self.open(env)
            rows = ok(await s.req("thread.list", bot="kami"))["threads"]
            self.assertEqual([(r["thread"], r["cwd"]) for r in rows], [(tid, str(folder))])
            self.assertEqual(ok(await s.req("thread.open", bot="kami", thread=tid))["thread"], tid)

    async def test_thread_create_validates(self):
        async with ThreadEnv() as env:
            s = await self.open(env)
            for bad in ({"cwd": "relative/path"}, {"cwd": "/no/such/folder/xyz"}, {"title": ""}, {"key": "has space"}):
                r = await s.req("thread.create", bot="kami", **bad)
                self.assertEqual(r["error"]["code"], "bad_request", bad)
            r = await s.req("thread.create", bot="kami", cwd=str(HERE), title="Docs dark mode")
            res = ok(r)
            self.assertEqual(res["title"], "Docs dark mode")
            c = env.clients["kami"]
            create = c.find("session.create")[-1]
            # created under a unique placeholder, then named: the canonical gateway answers a create whose title an
            # open session already has with that session, so creating under the name could reuse another thread
            self.assertEqual((create["cwd"], create["cwd_explicit"]), (str(HERE), True))
            self.assertTrue(create["title"].startswith("omher · new thread "))
            self.assertEqual(c.find("session.mutate")[-1]["payload"], {"title": "omher · Docs dark mode"})
            self.assertEqual(env.store.rows[res["thread"]]["title"], "omher · Docs dark mode")

    async def test_folder_chats_are_not_threads(self):
        async with ThreadEnv() as env:
            s = await self.open(env)
            fid = ok(await s.req("folder.open", bot="kami", cwd=str(HERE)))["session"]
            r = await s.req("thread.remove", bot="kami", thread=fid)
            self.assertEqual(r["error"]["code"], "not_found")
            self.assertEqual(ok(await s.req("thread.list", bot="kami"))["threads"], [])

    async def test_canonical_gateway_creates_names_and_removes_a_thread(self):
        """#2980: the canonical gateway refuses `idempotency_key` (invalid_params) and has no `session.title` or
        `session.archive` (unknown_method). One press opens one thread; the same press again is the same thread;
        naming and removing go through `session.mutate`; nothing the gateway refuses is ever sent."""
        async with ThreadEnv() as env:
            s = await self.open(env)
            made = ok(await s.req("thread.create", bot="kami", key="t1"))
            self.assertEqual(ok(await s.req("thread.create", bot="kami", key="t1"))["thread"], made["thread"])
            self.assertEqual(len(env.store.rows), 1)
            ok(await s.req("chat.send", bot="kami", session=made["thread"], text="retry policy for the 502s"))
            c = env.clients["kami"]
            self.assertEqual(env.store.rows[made["thread"]]["title"], "omher · retry policy for the 502s")
            ok(await s.req("thread.remove", bot="kami", thread=made["thread"]))
            self.assertTrue(env.store.rows[made["thread"]]["archived"])
            sent = {m for m, _ in c.calls}
            self.assertFalse(sent & LEGACY_ONLY, sent & LEGACY_ONLY)
            self.assertFalse(any("idempotency_key" in p for m, p in c.calls if m == "session.create"))
            # no message went to the main chat
            self.assertEqual({x["session_id"] for x in c.find("prompt.submit")}, {"rt-" + made["thread"]})

    async def test_a_taken_title_gets_a_tail_and_a_stale_revision_is_retried_once(self):
        async with ThreadEnv() as env:
            s = await self.open(env)
            a = ok(await s.req("thread.create", bot="kami", title="Docs"))["thread"]
            b = ok(await s.req("thread.create", bot="kami", title="Docs"))["thread"]
            self.assertNotEqual(a, b)
            self.assertEqual(env.store.rows[a]["title"], "omher · Docs")
            self.assertEqual(env.store.rows[b]["title"], f"omher · Docs · {b[-4:]}")
            env.store.rows[a]["revision"] = 5  # someone else moved it since the bridge named it (revision 1)
            ok(await s.req("thread.remove", bot="kami", thread=a))
            self.assertTrue(env.store.rows[a]["archived"])
            tries = [m["expected_revision"] for m in env.clients["kami"].find("session.mutate")
                     if m["session_id"] == a and m["operation"] == "archive"]
            self.assertEqual(tries, [1, 5])  # the revision it last saw, then the one the refusal carried
            # the revision it saw is kept: archiving the other thread needs no retry
            ok(await s.req("thread.remove", bot="kami", thread=b))
            self.assertEqual([m["expected_revision"] for m in env.clients["kami"].find("session.mutate")
                              if m["session_id"] == b and m["operation"] == "archive"], [1])

    async def test_an_older_gateway_still_gets_its_own_verbs(self):
        """The older tui gateway has no `session.mutate` and refuses `request_id`: it gets `idempotency_key`,
        `session.title` and `session.archive`, as before."""
        async with ThreadEnv(legacy=True) as env:
            s = await self.open(env)
            tid = ok(await s.req("thread.create", bot="kami", key="old1"))["thread"]
            self.assertEqual(ok(await s.req("thread.create", bot="kami", key="old1"))["thread"], tid)
            c = env.clients["kami"]
            self.assertEqual(c.find("session.create")[-1]["idempotency_key"], "omher-thread:kami:old1")
            ok(await s.req("chat.send", bot="kami", session=tid, text="name me"))
            self.assertEqual(c.find("session.title")[-1]["title"], "omher · name me")
            ok(await s.req("thread.remove", bot="kami", thread=tid))
            self.assertEqual(c.find("session.archive")[-1], {"session_id": tid, "archived": True})
            self.assertTrue(env.store.rows[tid]["archived"])

    def test_thread_name(self):
        self.assertEqual(ob.thread_name("omher · new thread 1a2b3c"), "")
        self.assertEqual(ob.thread_name("omher · new thread " + "1a2b" * 8), "")
        self.assertEqual(ob.thread_name("omher · OG 대시보드 502 원인 찾기"), "OG 대시보드 502 원인 찾기")

    async def test_reboot_retired_stored_threads_list_and_resume_excluding_archived(self):
        """After a Windows reboot or idle reap, Hermes returns [] for scope='live' while non-archived
        threads remain in scope='stored'. thread.list queries scope='stored' with query=THREAD_PREFIX and
        picker=True (following next_cursor), never resurrects archived rows, and thread.open resumes them."""
        async with ThreadEnv() as env:
            s = await self.open(env)
            c = env.clients["kami"]
            env.store.rows["stored-th-p1"] = {
                "id": "stored-th-p1", "title": "omher · Rebooted task one",
                "started_at": 2000.0, "message_count": 4, "archived": False, "saved": True,
            }
            env.store.rows["stored-th-p2"] = {
                "id": "stored-th-p2", "title": "omher · Rebooted task two",
                "started_at": 1500.0, "message_count": 2, "archived": False, "saved": True,
            }
            real = c.rpc

            async def reboot_rpc(method, **params):
                if method == "session.list" and params.get("title") is None:
                    c.calls.append((method, params))
                    if params.get("scope") != "stored":
                        return {"sessions": [], "scope": "live"}
                    self.assertEqual(params.get("query"), ob.THREAD_PREFIX)
                    self.assertIs(params.get("picker"), True)
                    if params.get("cursor") is None:
                        return {
                            "sessions": [
                                {"id": "stored-th-p1", "title": "omher · Rebooted task one",
                                 "started_at": 2000.0, "message_count": 4, "source": "local",
                                 "preview": "first user message", "cwd": "/work/proj1"},
                                {"id": "stored-th-archived", "title": "omher · Archived thread",
                                 "started_at": 2500.0, "message_count": 9, "source": "local",
                                 "archived": True, "preview": "should not appear"},
                                {"id": "unrelated-session", "title": "plain cli chat",
                                 "started_at": 2600.0, "message_count": 1, "source": "cli"},
                            ],
                            "scope": "stored",
                            "next_cursor": "cur-page-2",
                        }
                    if params.get("cursor") == "cur-page-2":
                        return {
                            "sessions": [
                                {"id": "stored-th-p2", "title": "omher · Rebooted task two",
                                 "started_at": 1500.0, "message_count": 2, "source": "local",
                                 "preview": "second user message", "cwd": "/work/proj2"},
                                {"id": MAIN_STORED, "title": "omher · not a thread",
                                 "started_at": 3000.0, "message_count": 10, "source": "local"},
                            ],
                            "scope": "stored",
                            "next_cursor": None,
                        }
                return await real(method, **params)

            c.rpc = reboot_rpc
            for sid in ("stored-th-p1", "stored-th-p2", "stored-th-archived"):  # threads omher made before the reboot
                ob.record_thread(env.bridge.omher_home, "kami", sid)
            listed = ok(await s.req("thread.list", bot="kami"))["threads"]
            self.assertEqual([(t["thread"], t["title"], t["cwd"], t["preview"], t["message_count"]) for t in listed], [
                ("stored-th-p1", "Rebooted task one", "/work/proj1", "first user message", 4),
                ("stored-th-p2", "Rebooted task two", "/work/proj2", "second user message", 2),
            ])
            # Archived thread is neither listed nor accepted by thread.open
            self.assertNotIn("stored-th-archived", [t["thread"] for t in listed])
            bad = await s.req("thread.open", bot="kami", thread="stored-th-archived")
            self.assertEqual(bad["error"]["code"], "not_found")
            # Retired stored thread resumes cleanly on click
            opened = ok(await s.req("thread.open", bot="kami", thread="stored-th-p1"))
            self.assertEqual(opened["thread"], "stored-th-p1")
            self.assertEqual(opened["cwd"], "/work/proj1")
            self.assertEqual([m["text"] for m in opened["messages"]], ["first", "answer"])

    async def test_live_and_stored_overlap_merges_without_duplicates_and_preserves_rich_fields(self):
        """A thread returned in both live and stored appears once: live wins for fresh non-empty fields
        (title, message_count) without clobbering stored preview/cwd with empty or None values."""
        async with ThreadEnv() as env:
            s = await self.open(env)
            c = env.clients["kami"]
            real = c.rpc

            async def overlap_rpc(method, **params):
                if method == "session.list" and params.get("title") is None:
                    c.calls.append((method, params))
                    if params.get("scope") == "stored":
                        return {
                            "sessions": [
                                {"id": "stored-th-both", "title": "omher · Old title",
                                 "started_at": 1000.0, "message_count": 3, "source": "local",
                                 "preview": "stored preview", "cwd": "/work/kept"},
                                {"id": "stored-th-only", "title": "omher · Stored only",
                                 "started_at": 900.0, "message_count": 1, "source": "local",
                                 "preview": "stored only preview", "cwd": "/work/stored"},
                            ],
                            "scope": "stored",
                            "next_cursor": None,
                        }
                    return {
                        "sessions": [
                            {"id": "stored-th-both", "title": "omher · Live renamed",
                             "started_at": 1000.0, "message_count": 7, "source": "local",
                             "preview": "", "cwd": None},
                            {"id": "stored-th-live", "title": "omher · Live only",
                             "started_at": 1200.0, "message_count": 0, "source": "local"},
                        ],
                        "scope": "live",
                    }
                return await real(method, **params)

            c.rpc = overlap_rpc
            for sid in ("stored-th-both", "stored-th-only", "stored-th-live"):
                ob.record_thread(env.bridge.omher_home, "kami", sid)
            listed = ok(await s.req("thread.list", bot="kami"))["threads"]
            self.assertEqual([t["thread"] for t in listed], ["stored-th-live", "stored-th-both", "stored-th-only"])
            both = next(t for t in listed if t["thread"] == "stored-th-both")
            self.assertEqual(
                (both["title"], both["message_count"], both["preview"], both["cwd"]),
                ("Live renamed", 7, "stored preview", "/work/kept"),
            )

    async def test_stored_list_falls_back_cleanly_on_older_gateways(self):
        """Gateways rejecting query/picker fall back to plain scope='stored'; older gateways rejecting
        scope altogether skip stored without breaking thread.list."""
        # 1) Gateway rejects query/picker but accepts scope="stored"
        async with ThreadEnv() as env:
            s = await self.open(env)
            c = env.clients["kami"]
            real = c.rpc

            async def no_picker_rpc(method, **params):
                if method == "session.list" and params.get("title") is None:
                    c.calls.append((method, params))
                    if "query" in params or "picker" in params:
                        raise GatewayRPCError("invalid_params", {"reason": "invalid_params"})
                    if params.get("scope") == "stored":
                        return {"sessions": [
                            {"id": "stored-th-fb", "title": "omher · Fallback stored",
                             "started_at": 500.0, "message_count": 2, "source": "local"},
                        ]}
                    return {"sessions": []}
                return await real(method, **params)

            c.rpc = no_picker_rpc
            ob.record_thread(env.bridge.omher_home, "kami", "stored-th-fb")
            listed = ok(await s.req("thread.list", bot="kami"))["threads"]
            self.assertEqual([(t["thread"], t["title"]) for t in listed], [("stored-th-fb", "Fallback stored")])

        # 2) Legacy gateway rejects scope altogether -> live rows still returned cleanly
        async with ThreadEnv(legacy=True) as env:
            s = await self.open(env)
            c = env.clients["kami"]
            real = c.rpc

            async def no_scope_rpc(method, **params):
                if method == "session.list" and params.get("title") is None:
                    c.calls.append((method, params))
                    if "scope" in params:
                        raise GatewayRPCError("invalid_params", {"reason": "invalid_params"})
                    return {"sessions": [
                        {"id": "stored-th-legacy", "title": "omher · Legacy live",
                         "started_at": 400.0, "message_count": 1, "source": "tui"},
                    ]}
                return await real(method, **params)

            c.rpc = no_scope_rpc
            ob.record_thread(env.bridge.omher_home, "kami", "stored-th-legacy")
            listed = ok(await s.req("thread.list", bot="kami"))["threads"]
            self.assertEqual([(t["thread"], t["title"]) for t in listed], [("stored-th-legacy", "Legacy live")])

    def test_read_session_cwds_handles_wal_db_without_sidecars_and_large_batches(self):
        """read_session_cwds works on a WAL-mode state.db whose -wal/-shm sidecars are absent (clean shutdown
        / Windows reboot) and chunks large id lists past SQLite's variable limit."""
        import sqlite3
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            prof = Path(tmp)
            db = prof / "state.db"
            con = sqlite3.connect(db)
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, cwd TEXT)")
            ids = [f"s-{i}" for i in range(600)]
            con.executemany("INSERT INTO sessions VALUES (?, ?)", [(sid, f"/work/{sid}") for sid in ids])
            con.commit()
            con.close()
            for sfx in ("-wal", "-shm"):
                p = Path(f"{db}{sfx}")
                if p.exists():
                    p.unlink()
            res = ob.read_session_cwds(prof, ids)
            self.assertEqual(len(res), 600)
            self.assertEqual(res["s-0"], "/work/s-0")
            self.assertEqual(res["s-599"], "/work/s-599")

    @unittest.skipUnless(CAN_SYMLINK, NO_SYMLINK)
    def test_read_session_cwds_refuses_immutable_fallback_when_symlinked_db_or_sidecar_exists(self):
        """If ro_uri fails, read_session_cwds never falls back to immutable=1 when the resolved DB target has
        a -wal/-shm/-journal sidecar or when a sidecar path is a symlink (even dangling)."""
        import sqlite3
        import tempfile
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Case 1: symlinked state.db whose resolved target has an active -wal sidecar
            real_dir = root / "real"
            real_dir.mkdir()
            real_db = real_dir / "state.db"
            real_db.write_bytes(b"")
            Path(f"{real_db}-wal").write_bytes(b"wal")
            link_dir = root / "link"
            link_dir.mkdir()
            (link_dir / "state.db").symlink_to(real_db)

            seen_uris: list[str] = []

            def fail_connect(database, *args, **kwargs):
                seen_uris.append(database)
                raise sqlite3.OperationalError("locked")

            with mock.patch("sqlite3.connect", side_effect=fail_connect):
                self.assertEqual(ob.read_session_cwds(link_dir, ["s-1"]), {})
            self.assertEqual(len(seen_uris), 1)
            self.assertNotIn("immutable=1", seen_uris[0])

            # Case 2: dangling symlink sidecar next to state.db
            dangling_dir = root / "dangling"
            dangling_dir.mkdir()
            (dangling_dir / "state.db").write_bytes(b"")
            Path(f"{dangling_dir / 'state.db'}-wal").symlink_to(root / "nonexistent-wal")
            seen_uris.clear()
            with mock.patch("sqlite3.connect", side_effect=fail_connect):
                self.assertEqual(ob.read_session_cwds(dangling_dir, ["s-1"]), {})
            self.assertEqual(len(seen_uris), 1)
            self.assertNotIn("immutable=1", seen_uris[0])

    async def test_externally_archived_thread_is_evicted_and_int_archived_skipped(self):
        """A thread cached by an earlier thread.list then omitted on the next complete listing (archived
        externally in Hermes) is evicted from conn.threads so thread.open rejects it with not_found; integer
        archived=1 rows are also excluded defensively."""
        async with ThreadEnv() as env:
            s = await self.open(env)
            c = env.clients["kami"]
            real = c.rpc
            present = True

            async def rpc(method, **params):
                if method == "session.list" and params.get("title") is None:
                    c.calls.append((method, params))
                    if params.get("scope") != "stored":
                        return {"sessions": [], "scope": "live"}
                    rows = [
                        {"id": "stored-th-int-arch", "title": "omher · SQLite int archived",
                         "started_at": 1900.0, "message_count": 1, "source": "local", "archived": 1},
                    ]
                    if present:
                        rows.append({
                            "id": "stored-th-ext", "title": "omher · Externally archived later",
                            "started_at": 2000.0, "message_count": 3, "source": "local",
                        })
                    return {"sessions": rows, "scope": "stored", "next_cursor": None}
                return await real(method, **params)

            c.rpc = rpc
            for sid in ("stored-th-ext", "stored-th-int-arch"):
                ob.record_thread(env.bridge.omher_home, "kami", sid)
            first = ok(await s.req("thread.list", bot="kami"))["threads"]
            self.assertEqual([t["thread"] for t in first], ["stored-th-ext"])
            self.assertIn("stored-th-ext", env.bridge.conns["kami"].threads)
            self.assertNotIn("stored-th-int-arch", env.bridge.conns["kami"].threads)

            # Hermes archives the thread externally -> omitted on the next complete thread.list
            present = False
            second = ok(await s.req("thread.list", bot="kami"))["threads"]
            self.assertEqual(second, [])
            self.assertNotIn("stored-th-ext", env.bridge.conns["kami"].threads)
            bad = await s.req("thread.open", bot="kami", thread="stored-th-ext")
            self.assertEqual(bad["error"]["code"], "not_found")


class OmherClientLabel(BridgeCase):
    """A thread's turn goes over a connection that named itself omher (`client.capabilities`), so Hermes stamps the
    turn and OMH's plugin tells the bot that MEDIA lines render here (`omher_surface.py`)."""

    async def test_a_thread_turn_runs_on_a_connection_named_omher(self):
        async with ThreadEnv() as env:
            s = await self.open(env)
            ok(await s.req("chat.open", bot="kami"))
            tid = ok(await s.req("thread.create", bot="kami"))["thread"]
            ok(await s.req("chat.send", bot="kami", session=tid, text="draw the chart"))
            c = env.clients["kami"]
            names = [i for i, (m, _p) in enumerate(c.calls) if m == "client.capabilities"]
            sends = [i for i, (m, p) in enumerate(c.calls) if m == "prompt.submit" and p["session_id"] == f"rt-{tid}"]
            self.assertEqual(c.find("client.capabilities"), [{"client": {"name": "omher", "version": ob.VERSION}}])
            self.assertTrue(sends and names and names[0] < sends[0], c.calls)

    async def test_a_gateway_that_refuses_the_label_is_asked_again_without_it(self):
        def caps(params):
            if "client" in params:
                raise GatewayRPCError("invalid_params", {"reason": "invalid_params"})
            return {"canonical_clarify_batch": True}
        async with ThreadEnv(answers={"client.capabilities": caps}) as env:
            s = await self.open(env)
            ok(await s.req("chat.send", bot="kami", text="hi"))
            c = env.clients["kami"]
            self.assertEqual(c.find("client.capabilities"), [{"client": ob.OMHER_CLIENT}, {}])
            self.assertIs(env.bridge.conns["kami"].clarify_batch, True)
            self.assertEqual(c.find("prompt.submit")[-1].get("clarify_batch"), True)

    async def test_an_older_gateway_without_the_method_is_asked_once(self):
        async with ThreadEnv(lacks=("client.capabilities",)) as env:
            s = await self.open(env)
            ok(await s.req("chat.send", bot="kami", text="hi"))
            self.assertEqual(env.clients["kami"].find("client.capabilities"), [{"client": ob.OMHER_CLIENT}])


if __name__ == "__main__":
    unittest.main()
