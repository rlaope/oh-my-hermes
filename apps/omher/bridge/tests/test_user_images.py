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

    def test_a_pending_row_that_names_its_pictures_in_its_text_shows_them(self):
        snap = {"messages": [], "pending": [
            {"admission_id": "A", "status": "queued", "sequence": 1, "input_id": "i1",
             "text": f"hi\n\n[Image attached at: {WIN}]\n[screenshot]"}]}
        _, _, queued = ob.pending_turns(snap)
        self.assertEqual(queued[0]["text"], "hi")
        self.assertEqual(queued[0]["files"][0]["path"], WIN)


def pending(aid: str, status: str, text: str, seq: int = 1) -> dict:
    """A pending row as Hermes sends it (`session_authority._pending_receipt`): the text, never the attachments."""
    return {"admission_id": aid, "status": status, "sequence": seq, "input_id": f"i-{aid}", "text": text,
            "execution_generation": 3 if status == "started" else None, "steering": False}


def admissions(prof: Path, rows, sessions=(("main", "tui", ob.BOT_CHAT_TITLE),)):
    """The columns of Hermes' `session_admissions` the bridge reads. rows: (id, session, status, text, paths)."""
    con = sqlite3.connect(prof / "state.db")
    con.execute("CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, source TEXT, title TEXT)")
    con.executemany("INSERT OR IGNORE INTO sessions VALUES (?, ?, ?)", sessions)
    con.execute("CREATE TABLE session_admissions (seq INTEGER PRIMARY KEY AUTOINCREMENT, admission_id TEXT NOT NULL UNIQUE,"
                " target_session_id TEXT NOT NULL, payload_json TEXT NOT NULL, status TEXT NOT NULL)")
    for aid, sid, status, text, paths in rows:
        payload = {"text": text}
        if paths:
            payload["attachments_v1"] = {"media": [{"path": str(x), "sha256": "a65f", "size": 9} for x in paths],
                                         "media_types": ["image/png"] * len(paths)}
        con.execute("INSERT INTO session_admissions (admission_id, target_session_id, payload_json, status)"
                    " VALUES (?, ?, ?, ?)", (aid, sid, json.dumps(payload), status))
    con.commit()
    con.close()


class PendingPictures(unittest.TestCase):
    """A picture sent while the bot works, read back by a reload before Hermes saved the message's row."""

    def _open(self, rows, stored, messages=()):
        with tempfile.TemporaryDirectory() as d:
            admissions(Path(d), stored)
            snap = {"messages": list(messages), "pending": rows}
            return ob.pending_turns(snap, pictures=ob.pending_pictures(Path(d), snap))[2]

    def test_waiting_and_just_started_messages_keep_their_pictures(self):
        rows = [pending("A", "started", "look", 1), pending("B", "queued", "여기도", 2), pending("C", "queued", "words", 3)]
        got = self._open(rows, [("A", "main", "started", "look", ["/p/cache/1.png"]),
                                ("B", "main", "queued", "여기도", [WIN, "/p/cache/한글.png"]),
                                ("C", "main", "queued", "words", [])])
        self.assertEqual([(m["id"], m["text"], [f["path"] for f in m.get("files", [])]) for m in got],
                         [("s-A", "look", ["/p/cache/1.png"]), ("q-B", "여기도", [WIN, "/p/cache/한글.png"]),
                          ("q-C", "words", [])])
        self.assertEqual(got[0]["files"], [{"name": "1.png", "kind": "image", "path": "/p/cache/1.png"}])
        self.assertNotIn("files", got[2])

    def test_a_picture_alone_shows_no_stand_in_text(self):
        text = "[User attached image: shot.png]"
        [m] = self._open([pending("A", "queued", text)], [("A", "main", "queued", text, ["/p/cache/shot.png"])])
        self.assertEqual((m["text"], m["files"][0]["path"]), ("", "/p/cache/shot.png"))

    def test_a_started_picture_already_in_the_transcript_is_not_shown_twice(self):
        text = "[User attached image: shot.png]"
        saved = lambda p: user(f"{text}\n\n[Image attached at: {p}]\n[screenshot]")
        row, stored = pending("A", "started", text), [("A", "main", "started", text, ["/p/cache/shot.png"])]
        self.assertEqual(self._open([row], stored, [saved("/p/cache/shot.png")]), [])
        # another picture sent without words is another message
        self.assertEqual([m["id"] for m in self._open([row], stored, [saved("/p/cache/other.png")])], ["s-A"])

    def test_no_store_or_an_older_one_still_shows_the_words(self):
        snap = {"messages": [], "pending": [pending("A", "queued", "hi")]}
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(ob.pending_pictures(Path(d), snap), {})
            sqlite3.connect(Path(d) / "state.db").close()
            self.assertEqual(ob.pending_pictures(Path(d), snap), {})
        self.assertEqual(ob.pending_turns(snap, pictures={})[2][0]["text"], "hi")

    def test_a_malformed_payload_gives_no_pictures(self):
        with tempfile.TemporaryDirectory() as d:
            admissions(Path(d), [(a, "main", "queued", "x", []) for a in "ABCD"])
            con = sqlite3.connect(Path(d) / "state.db")
            for aid, raw in (("A", "{"), ("B", "[]"), ("C", '{"attachments_v1": {"media": "x"}}'),
                             ("D", '{"attachments_v1": {"media": [{"path": 3}, {"path": "rel.png"}, {"path": "/p/a.mp4"}]}}')):
                con.execute("UPDATE session_admissions SET payload_json = ? WHERE admission_id = ?", (raw, aid))
            con.commit()
            con.close()
            snap = {"pending": [pending(a, "queued", "x") for a in "ABCD"]}
            self.assertEqual(ob.pending_pictures(Path(d), snap), {})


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

    async def test_serves_the_picture_of_a_message_hermes_has_not_saved_yet(self):
        async with Env() as env:
            prof = env.home / "profiles" / "kami"
            store = prof / "cache" / "documents" / "native-inputs" / "a65f"
            store.mkdir(parents=True)
            names = ("queued", "started", "thread", "settled", "slack", "never")
            pics = {n: store / f"{n}.png" for n in names}
            outside = env.home / "outside.png"
            for f in (*pics.values(), outside):
                f.write_bytes(b"\x89PNG-ish")
            self._db(prof, [("main", "user", "earlier")])
            admissions(prof, [("A", "main", "queued", "x", [pics["queued"], outside]),
                              ("B", "main", "started", "x", [pics["started"]]),
                              ("C", "th", "queued", "x", [pics["thread"]]),
                              ("D", "main", "terminal", "x", [pics["settled"]]),
                              ("E", "sl", "queued", "x", [pics["slack"]])],
                       sessions=[("th", "tui", ob.THREAD_PREFIX + "job")])
            s = await self.open(env)
            for n in ("queued", "started", "thread"):
                self.assertTrue((await s.req("media.read", bot="kami", path=str(pics[n])))["ok"], n)
            for path in (pics["settled"], pics["slack"], pics["never"], outside):
                r = await s.req("media.read", bot="kami", path=str(path))
                self.assertFalse(r["ok"], path)

    async def test_a_reload_mid_turn_brings_back_the_picture_and_serves_it(self):
        async with Env() as env:
            prof = env.home / "profiles" / "kami"
            pic = prof / "cache" / "documents" / "native-inputs" / "a65f" / "shot.png"
            pic.parent.mkdir(parents=True)
            pic.write_bytes(b"\x89PNG-ish")
            self._db(prof, [])
            admissions(prof, [("A", "main", "queued", "이거 봐", [pic])])
            s = await self.open(env)
            await s.req("chat.open", bot="kami")
            client = env.clients["kami"]
            real = client.rpc

            async def rpc(method, **k):
                r = await real(method, **k)
                if method == "session.resume" and isinstance(r, dict):
                    r = {**r, "running": True, "pending": [pending("A", "queued", "이거 봐")]}
                return r

            client.rpc = rpc
            r = await s.req("chat.open", bot="kami")
            self.assertTrue(r["ok"], r)
            [m] = [m for m in r["result"]["messages"] if m["id"] == "q-A"]
            self.assertEqual((m["text"], [f["path"] for f in m["files"]]), ("이거 봐", [str(pic)]))
            got = await s.req("media.read", bot="kami", path=m["files"][0]["path"])
            self.assertEqual(base64.b64decode(got["result"]["data_base64"]), b"\x89PNG-ish")


if __name__ == "__main__":
    unittest.main()
