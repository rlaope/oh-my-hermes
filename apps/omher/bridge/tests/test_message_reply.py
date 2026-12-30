"""Bot Chat message replies through the websocket and the real submit site."""
import json
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_bridge as fx  # noqa: E402
from test_threads import ThreadEnv  # noqa: E402


class MessageReply(fx.BridgeCase):
    async def test_thread_reply_is_bound_to_the_recorded_thread_and_restores(self):
        async with ThreadEnv() as env:
            ws = await self.open(env)
            await ws.req("chat.open", bot="kami")
            thread = (await ws.req("thread.create", bot="kami", title="One"))["result"]["thread"]
            other = (await ws.req("thread.create", bot="kami", title="Two"))["result"]["thread"]
            client = env.clients["kami"]
            opened = (await ws.req("thread.open", bot="kami", thread=thread))["result"]
            a = opened["messages"][-1]
            ref = {"id": a["id"], "stamp": a["reply_stamp"], "request": str(uuid.uuid4())}
            rows = [{"role": "user", "row_id": 1, "text": "first"},
                    {"role": "assistant", "row_id": 2, "text": "answer"}]
            client.history[f"rt-{thread}"] = rows
            client.history[f"rt-{other}"] = [dict(row) for row in rows]
            client.history[fx.MAIN_RUNTIME] = [dict(row) for row in rows]

            async def send(session=None, **extra):
                where = {"session": session} if session is not None else {}
                return await ws.req("chat.send", bot="kami", text="yes", message_reply=ref, **where, **extra)

            self.assertFalse((await send(other))["ok"])
            self.assertFalse((await send())["ok"])
            self.assertFalse((await send(thread, reply_to="elsewhere"))["ok"])
            rows[-1]["text"] = "changed"
            self.assertFalse((await send(thread))["ok"])
            self.assertEqual(client.find("prompt.submit"), [])
            rows[-1]["text"] = "answer"
            self.assertTrue((await send(thread))["ok"])
            self.assertTrue((await send(thread))["ok"])
            [call] = client.find("prompt.submit")
            self.assertEqual(call["session_id"], f"rt-{thread}")
            self.assertTrue(call["queued"])
            self.assertEqual(call["input_id"], ref["request"])
            self.assertEqual(json.loads(call["text"].splitlines()[-1]), {"target": ref, "quote": "answer"})
            rows.append({"role": "user", "row_id": 3, "text": call["text"]})
            client.store.rows[thread]["messages"] = rows
            reopened = (await ws.req("thread.open", bot="kami", thread=thread))["result"]["messages"][-1]
            self.assertEqual((reopened["text"], reopened["message_reply"]), ("yes", ref))
            pending = {"pending": [{"status": "queued", "text": call["text"], "admission_id": "pending"}]}
            [waiting] = fx.ob.pending_turns(pending, thread_replies=True)[2]
            self.assertEqual((waiting["text"], waiting["message_reply"]), ("yes", ref))

    async def test_thread_excerpt_stays_in_thread_and_round_trips_once(self):
        async with ThreadEnv() as env:
            ws = await self.open(env)
            await ws.req("chat.open", bot="kami")
            thread = (await ws.req("thread.create", bot="kami", title="Only here"))["result"]["thread"]
            opened = (await ws.req("thread.open", bot="kami", thread=thread))["result"]
            answer = opened["messages"][-1]
            ref = {"id": answer["id"], "stamp": answer["reply_stamp"], "request": str(uuid.uuid4()), "excerpt": "ans"}
            client = env.clients["kami"]
            client.history[f"rt-{thread}"] = [{"role": "user", "row_id": 1, "text": "first"},
                                              {"role": "assistant", "row_id": 2, "text": "answer"}]
            for _ in range(2):
                result = await ws.req("chat.send", bot="kami", session=thread, text="why?", message_reply=ref)
                self.assertTrue(result["ok"], result)
            [call] = client.find("prompt.submit")
            self.assertEqual(call["session_id"], f"rt-{thread}")
            self.assertIn(fx.ob._THREAD_REPLY_NOTE, call["text"])
            self.assertEqual(fx.ob._shown_reply(call["text"]), ("why?", ref))
            self.assertEqual(json.loads(call["text"].splitlines()[-1])["quote"], "ans")

    async def test_invalid_or_mixed_never_submits(self):
        async with fx.Env() as env:
            ws = await self.open(env)
            await ws.req("chat.open", bot="kami")
            for bad in (None, {}, {"id": "3", "stamp": "0" * 64, "request": str(uuid.uuid4())}):
                result = await ws.req("chat.send", bot="kami", text="yes", message_reply=bad)
                self.assertFalse(result["ok"], result)
            self.assertEqual(env.clients["kami"].find("prompt.submit"), [])

    async def test_only_selected_row_survives_later_answer_and_reopen(self):
        async with fx.Env() as env:
            ws = await self.open(env)
            opened = await ws.req("chat.open", bot="kami")
            a = opened["result"]["messages"][-1]
            self.assertIn("reply_stamp", a)
            ref = {"id": a["id"], "stamp": a["reply_stamp"], "request": str(uuid.uuid4())}
            client = env.clients["kami"]
            rows = [{"role": "user", "row_id": 1, "text": "hi"},
                    {"role": "assistant", "row_id": 3, "text": "hello"},
                    {"role": "user", "row_id": 5, "text": "another"},
                    {"role": "assistant", "row_id": 6, "text": "hello again"}]
            client.history[fx.MAIN_RUNTIME] = rows
            async def send(**kwargs):
                return await ws.req("chat.send", bot="kami", text="yes", message_reply=ref, **kwargs)
            self.assertFalse((await send(reply_to="elsewhere"))["ok"])
            rows[1]["text"] = "changed"
            self.assertFalse((await send())["ok"])
            rows[1]["text"] = "hello"
            self.assertTrue((await send())["ok"])
            await send()  # lost acknowledgement
            [call] = client.find("prompt.submit")
            self.assertEqual(call["session_id"], fx.MAIN_RUNTIME)
            self.assertEqual(call["text"].partition("\n\n[omher] ")[0], "yes")
            quote = json.loads(call["text"].splitlines()[-1])
            self.assertEqual(quote, {"target": ref, "quote": "hello"})
            rows.append({"role": "user", "row_id": 7, "text": call["text"]})
            restored = fx.ob.chat_messages(rows, main=True)[-1]
            self.assertEqual((restored["text"], restored["message_reply"]), ("yes", ref))
            pending = {"pending": [{"status": "queued", "text": call["text"], "admission_id": "pending"}]}
            [waiting] = fx.ob.pending_turns(pending, main=True)[2]
            self.assertEqual((waiting["text"], waiting["message_reply"]), ("yes", ref))
            # Regular folder chats must not strip the reply envelope in pending_turns.
            [folder_waiting] = fx.ob.pending_turns(pending)[2]
            self.assertNotIn("message_reply", folder_waiting)

    async def test_selected_excerpt_keeps_message_separate_and_restores_reference(self):
        async with fx.Env() as env:
            ws = await self.open(env)
            opened = await ws.req("chat.open", bot="kami")
            a = opened["result"]["messages"][-1]
            target = {"id": a["id"], "stamp": a["reply_stamp"], "request": str(uuid.uuid4())}
            client = env.clients["kami"]
            client.history[fx.MAIN_RUNTIME] = [{"role": "user", "row_id": 1, "text": "hi"},
                                               {"role": "assistant", "row_id": 3, "text": "hello"}]
            for excerpt in (" ", False, "x" * (fx.ob._REPLY_EXCERPT_MAX + 1)):
                result = await ws.req("chat.send", bot="kami", text="why?", message_reply={**target, "excerpt": excerpt})
                self.assertFalse(result["ok"], result)
            self.assertEqual(client.find("prompt.submit"), [])
            ref = {**target, "excerpt": "ell"}
            result = await ws.req("chat.send", bot="kami", text="why?", message_reply=ref)
            self.assertTrue(result["ok"], result)
            [call] = client.find("prompt.submit")
            self.assertEqual(call["text"].split(fx.ob._REPLY_NOTE, 1)[0], "why?")
            self.assertEqual(json.loads(call["text"].splitlines()[-1]), {"target": target, "quote": "ell", "selected": True})
            self.assertEqual(fx.ob._shown_reply(call["text"]), ("why?", ref))
            changed = await ws.req("chat.send", bot="kami", text="why?", message_reply={**ref, "excerpt": "he"})
            self.assertFalse(changed["ok"], changed)
            self.assertEqual(len(client.find("prompt.submit")), 1)

    async def test_same_words_wrong_bot_removed_hidden_mixed_and_duplicate(self):
        async with fx.Env(profiles=("kami", "other")) as env:
            ws = await self.open(env)
            a = (await ws.req("chat.open", bot="kami"))["result"]["messages"][-1]
            ref = {"id": a["id"], "stamp": a["reply_stamp"], "request": str(uuid.uuid4())}
            one = {"role": "assistant", "row_id": 3, "text": "hello"}
            second = {**one, "row_id": 6}
            between = {"role": "user", "row_id": 5, "text": "second"}
            for bot in ("kami", "other"):
                await ws.req("chat.open", bot=bot)
                c = env.clients[bot]
                for rows in ([], [second], [{**one, "display_kind": "hidden"}], [one, between, one]):
                    c.history[fx.MAIN_RUNTIME] = rows
                    self.assertFalse((await ws.req("chat.send", bot=bot, text="yes", message_reply=ref))["ok"])
                c.history[fx.MAIN_RUNTIME] = [one, between, second]
                for extra in ({"session": "elsewhere"}, {"session_id": "elsewhere"}, {"reply_to": "elsewhere"}):
                    self.assertFalse((await ws.req("chat.send", bot=bot, text="yes", message_reply=ref, **extra))["ok"])
                self.assertEqual(c.find("prompt.submit"), [])
                result = await ws.req("chat.send", bot=bot, text="yes", message_reply=ref)
                self.assertEqual(result["ok"], bot == "kami")
                if bot == "kami":
                    [call] = c.find("prompt.submit")
                    self.assertEqual(json.loads(call["text"].splitlines()[-1])["target"]["id"], "3")
                else:
                    self.assertEqual(c.find("prompt.submit"), [])

    async def test_reply_works_after_reset_during_unflushed_turn_and_with_bounded_quote(self):
        async with fx.Env() as env:
            ws = await self.open(env)
            await ws.req("chat.open", bot="kami")
            conn = env.bridge.conns["kami"]
            client = env.clients["kami"]
            # Simulate a committed /new reset updating last_reset_target while main_stored stays previous id.
            await env.bridge._apply_session_reset(
                conn, fx.MAIN_RUNTIME, None,
                {"target_session_id": "stored-after-reset", "previous_target_session_id": conn.main_stored},
            )
            long_answer = "A" * (fx.ob._REPLY_QUOTE_MAX + 500)
            client.history[fx.MAIN_RUNTIME] = [
                {"role": "user", "row_id": 10, "text": "go"},
                {"role": "assistant", "row_id": 11, "text": long_answer},
            ]
            conn.last_answer_id = "11"
            conn.in_turn = True  # New turn running before its user row has flushed to state.db
            stamp = fx.ob._reply_stamp(conn, "11", long_answer)["reply_stamp"]
            ref = {"id": "11", "stamp": stamp, "request": str(uuid.uuid4())}
            res = await ws.req("chat.send", bot="kami", text="confirm", message_reply=ref)
            self.assertTrue(res["ok"], res)
            [call] = client.find("prompt.submit")
            payload = json.loads(call["text"].splitlines()[-1])
            self.assertEqual(payload["target"], ref)
            self.assertLessEqual(len(payload["quote"]), fx.ob._REPLY_QUOTE_MAX)
            self.assertTrue(payload["quote"].endswith("…"))
            # Retry with re-attached temp file path stays idempotent when user text and filename match.
            ref2 = {"id": "11", "stamp": stamp, "request": str(uuid.uuid4())}
            r1 = await ws.req("chat.send", bot="kami", text="@file:/tmp/a/notes.txt\nplease check", message_reply=ref2)
            r2 = await ws.req("chat.send", bot="kami", text="@file:/tmp/b/notes.txt\nplease check", message_reply=ref2)
            self.assertTrue(r1["ok"] and r2["ok"], (r1, r2))
            self.assertEqual(r1["result"]["input_id"], r2["result"]["input_id"])
            self.assertEqual(len(client.find("prompt.submit")), 2)
