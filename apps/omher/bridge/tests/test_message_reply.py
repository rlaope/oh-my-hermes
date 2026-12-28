"""Bot Chat message replies through the websocket and the real submit site."""
import json
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_bridge as fx  # noqa: E402


class MessageReply(fx.BridgeCase):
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
            [waiting] = fx.ob.pending_turns(pending)[2]
            self.assertEqual((waiting["text"], waiting["message_reply"]), ("yes", ref))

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
