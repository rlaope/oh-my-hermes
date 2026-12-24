"""A person's pictures in their own chat bubbles after a reload: the user row as typed plus its pictures (Hermes'
`typed_ask`, or its picture layout with the injected context dropped), and `media.read` serving such a picture only
from the bot's profile cache or attachments, only when a user row of the bot's own chats named it. No Hermes."""
from __future__ import annotations

import base64
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import omher_bridge as ob  # noqa: E402
from symlink_support import CAN_SYMLINK  # noqa: E402
from test_bridge import BridgeCase, Env  # noqa: E402

WIN = r"C:\Users\demo\AppData\Local\hermes\cache\documents\native-inputs\a65f\upload_7f31ecj4.png"
REPLY_LANGUAGE = ("<reply-language>\n[System note from the reply-language plugin, not the person's words]\n"
                  "Reply in Korean.\n</reply-language>")


def user(text: str, **extra) -> dict:
    return {"role": "user", "text": text, "timestamp": 1000.0, "row_id": 7, **extra}


class UserRowPictures(unittest.TestCase):
    def test_a_board_news_row_omh_answered_is_not_shown_as_the_persons_message(self):
        withheld = "[Message withheld: a pre_llm_call policy hook blocked it.]"
        rows = [user(withheld, display_kind="internal_notification"),
                {"role": "assistant", "text": "✅ Fix the login", "timestamp": 1001.0, "row_id": 8}]
        self.assertEqual([(m["role"], m["text"]) for m in ob.chat_messages(rows)], [("assistant", "✅ Fix the login")])
        [typed] = ob.chat_messages([user(withheld)])  # a message of the person's own that a policy hook stopped
        self.assertEqual(typed["text"], withheld)

    def test_typed_ask_is_preferred_over_the_flattened_row(self):
        flat = f"look here\n\n[Image attached at: /p/cache/a.png]\n[screenshot]\n\n\n{REPLY_LANGUAGE}"
        typed = "look here\n\n[Image attached at: /p/cache/a.png]"
        rows = [user(flat, display_metadata={"typed_ask": typed})]
        [m] = ob.chat_messages(rows)
        self.assertEqual(m["text"], "look here")
        self.assertEqual(m["files"], [{"name": "a.png", "kind": "image", "path": "/p/cache/a.png"}])

    def test_the_layout_drops_hermes_injected_context(self):
        flat = f"여기 잘림\n\n[Image attached at: {WIN}]\n[screenshot]\n\n\n{REPLY_LANGUAGE}"
        [m] = ob.chat_messages([user(flat)])
        self.assertEqual(m["text"], "여기 잘림")
        self.assertEqual(m["files"], [{"name": "upload_7f31ecj4.png", "kind": "image", "path": WIN}])
        for leak in ("[Image attached at:", "[screenshot]", "<reply-language>", "System note"):
            self.assertNotIn(leak, m["text"])

    def test_several_pictures_keep_their_order(self):
        flat = ("two\n\n[Image attached at: /p/cache/1.png]\n[Image attached at: /p/cache/2.jpg]\n"
                "[screenshot]\n[screenshot]\n\nrecalled memory")
        text, files = ob.split_user_images(flat)
        self.assertEqual(text, "two")
        self.assertEqual([f["path"] for f in files], ["/p/cache/1.png", "/p/cache/2.jpg"])

    def test_an_image_only_message_has_no_text_but_its_files(self):
        flat = "[User attached image: upload_k.png]\n\n[Image attached at: /p/cache/upload_k.png]\n[screenshot]"
        [m] = ob.chat_messages([user(flat, display_metadata={"typed_ask": flat.rsplit("\n", 1)[0]})])
        self.assertEqual(m["text"], "")
        self.assertEqual(m["files"], [{"name": "upload_k.png", "kind": "image", "path": "/p/cache/upload_k.png"}])

    def test_hermes_projected_image_refs(self):
        text = "see\n\n@image:`/p/cache/a b.png`\n@image:/p/cache/c.png"
        self.assertEqual(ob.split_user_images(text),
                         ("see", [{"name": "a b.png", "kind": "image", "path": "/p/cache/a b.png"},
                                  {"name": "c.png", "kind": "image", "path": "/p/cache/c.png"}]))
        # a ref the person typed in their words, or a relative one, is not a picture Hermes attached
        for typed in ("see @image:/p/cache/c.png please", "see\n\n@image:notes.png", "see\n@image:/p/x.png"):
            self.assertEqual(ob.split_user_images(typed), (typed, []))

    def test_a_text_only_row_is_unchanged(self):
        for text in ("hello\n\nworld", "[Image attached at: x] is what Hermes writes", "a\n\n[screenshot]",
                     "@image:", "**bold**\n\n- item"):
            rows = [user(text)]
            [m] = ob.chat_messages(rows)
            self.assertEqual(m["text"], text)
            self.assertNotIn("files", m)

    def test_a_queued_admission_with_pictures_shows_them(self):
        snap = {"messages": [], "pending": [
            {"admission_id": "A", "status": "queued", "sequence": 1, "input_id": "i1",
             "text": f"hi\n\n[Image attached at: {WIN}]\n[screenshot]"}]}
        _, _, queued = ob.pending_turns(snap)
        self.assertEqual(queued[0]["text"], "hi")
        self.assertEqual(queued[0]["files"][0]["path"], WIN)


def save(prof: Path, rows, display_metadata=True):
    con = sqlite3.connect(prof / "state.db")
    meta = ", display_metadata TEXT" if display_metadata else ""
    con.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, role TEXT, content TEXT,"
                f" timestamp REAL, display_kind TEXT{meta})")
    for i, (role, content, md) in enumerate(rows):
        if display_metadata:
            con.execute("INSERT INTO messages (session_id, role, content, timestamp, display_metadata) VALUES (?, ?, ?, ?, ?)",
                        ("th", role, content, 1000.0 + i, json.dumps(md) if md is not None else None))
        else:
            con.execute("INSERT INTO messages (session_id, role, content, timestamp) VALUES (?, ?, ?, ?)",
                        ("th", role, content, 1000.0 + i))
    con.commit()
    con.close()


class ThreadRowsDisplayMetadata(unittest.TestCase):
    def test_typed_ask_comes_with_the_row_and_nothing_else_of_it(self):
        with tempfile.TemporaryDirectory() as d:
            flat = f"x\n\n[Image attached at: /p/a.png]\n[screenshot]\n\n{REPLY_LANGUAGE}"
            save(Path(d), [("user", flat, {"typed_ask": "x\n\n[Image attached at: /p/a.png]", "other": "secret"}),
                           ("assistant", "ok", None)])
            rows = ob.read_thread_rows(Path(d), "th")
            self.assertEqual(rows[0]["display_metadata"], {"typed_ask": "x\n\n[Image attached at: /p/a.png]"})
            self.assertNotIn("display_metadata", rows[1])
            self.assertEqual(ob.chat_messages(rows)[0]["text"], "x")

    def test_an_older_state_db_without_display_metadata(self):
        with tempfile.TemporaryDirectory() as d:
            save(Path(d), [("user", "x\n\n[Image attached at: /p/a.png]\n[screenshot]", None)], display_metadata=False)
            rows = ob.read_thread_rows(Path(d), "th")
            self.assertEqual(len(rows), 1)
            self.assertNotIn("display_metadata", rows[0])
            [m] = ob.chat_messages(rows)
            self.assertEqual((m["text"], m["files"][0]["path"]), ("x", "/p/a.png"))


class UserPictureMedia(BridgeCase):
    def _db(self, prof: Path, rows):
        con = sqlite3.connect(prof / "state.db")
        con.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT, title TEXT)")
        con.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT)")
        con.executemany("INSERT INTO sessions VALUES (?, ?, ?)",
                        [("main", "tui", ob.BOT_CHAT_TITLE), ("sl", "slack", None), ("sub", "subagent", None)])
        con.executemany("INSERT INTO messages (session_id, role, content) VALUES (?, ?, ?)", rows)
        con.commit()
        con.close()

    async def test_serves_a_picture_the_person_sent_and_nothing_else(self):
        async with Env() as env:
            prof = env.home / "profiles" / "kami"
            store = prof / "cache" / "documents" / "native-inputs" / "a65f"
            store.mkdir(parents=True)
            pic, att = store / "upload_1.png", prof / "attachments" / "u2.jpg"
            att.parent.mkdir()
            outside, secret = env.home / "outside.png", env.home / "secret.png"
            for f in (pic, att, outside, secret, store / "notes.txt", store / "never.png", store / "slack.png",
                      store / "bot.png"):
                f.write_bytes(b"\x89PNG-ish")
            if CAN_SYMLINK:
                (store / "link.png").symlink_to(secret)
            hint = lambda p: f"[Image attached at: {p}]"
            self._db(prof, [
                ("main", "user", f"look\n\n{hint(pic)}\n{hint(outside)}\n{hint(store / 'link.png')}\n"
                                 f"{hint(store / 'notes.txt')}\n[screenshot]\n\n{REPLY_LANGUAGE}"),
                ("main", "user", f"@image:{att}"),
                ("sl", "user", f"x\n\n{hint(store / 'slack.png')}"),
                ("main", "assistant", f"x\n\n{hint(store / 'bot.png')}"),
            ])
            s = await self.open(env)
            r = await s.req("media.read", bot="kami", path=str(pic))
            self.assertTrue(r["ok"], r)
            self.assertEqual((r["result"]["name"], r["result"]["mime"]), ("upload_1.png", "image/png"))
            self.assertEqual(base64.b64decode(r["result"]["data_base64"]), b"\x89PNG-ish")
            self.assertTrue((await s.req("media.read", bot="kami", path=str(att)))["ok"], "attachments, @image: ref")
            for path, why in [(outside, "outside the profile"), (store / "link.png", "symlink escape"),
                              (store / "notes.txt", "not a picture"), (store / "never.png", "no row named it"),
                              (store / "slack.png", "an elsewhere session's user row"),
                              (store / "bot.png", "an assistant row's hint line")]:
                r = await s.req("media.read", bot="kami", path=str(path))
                self.assertFalse(r["ok"], why)
                self.assertEqual(r["error"]["code"], "not_found", why)
            before = (prof / "state.db").stat().st_mtime_ns
            await s.req("media.read", bot="kami", path=str(pic))
            self.assertEqual((prof / "state.db").stat().st_mtime_ns, before)


if __name__ == "__main__":
    unittest.main()
