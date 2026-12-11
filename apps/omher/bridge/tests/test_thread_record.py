"""A thread is what omher's own record holds (`split-threads.json`, `threads.json`), never what a row's `omher · `
title, folder or source says: an older `omher · ` session neither file holds (a folder chat from before
`folder-chats.json`, one renamed, one with no folder, one with a task title) is not a thread and is never taken in, a
thread the person made is recorded when it is made and listed after a restart, an older bridge's writer cannot drop
it, and the main-chat note lists only threads. No Hermes, no network beyond loopback."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import omher_bridge as ob  # noqa: E402
from test_bridge import BridgeCase  # noqa: E402
from test_threads import HermesStore, ThreadEnv, ok  # noqa: E402

HOME = "/Users/khope@sionic.ai"
FOLDER_CHAT = "local-c44a72d5"  # the real case: a home-folder chat opened 11-16, before folder-chats.json existed


def old_split_writer(home: Path, rec: dict) -> None:
    """The base bridge's (6a5f3c388) `record_split_thread`, cut to what it does to the file: it reads back only the
    entries with an input id and writes `{"version": 1, "threads": [...]}`, nothing else. A copy, not `git show`, so
    the test needs no history (CI clones shallow)."""
    keys = ("profile", "stored", "input", "parent", "asked_input", "asked_row")

    def split_row(r) -> bool:
        return (isinstance(r, dict) and all(isinstance(r.get(k), str) and r.get(k) for k in ("profile", "stored", "input"))
                and all(isinstance(r[k], str) for k in keys if k in r))

    row = {k: rec[k] for k in keys if isinstance(rec.get(k), str) and rec.get(k)}
    row["created_at"] = 2.0
    path = home / ob.SPLIT_THREADS_FILE
    with ob._folder_chats_locked(home):
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            data = {}
        rows = data["threads"] if isinstance(data, dict) and isinstance(data.get("threads"), list) else []
        rows = [r for r in rows if split_row(r) and (r["profile"], r["stored"]) != (row["profile"], row["stored"])]
        tmp = home / f".{ob.SPLIT_THREADS_FILE}.old.tmp"
        tmp.write_text(json.dumps({"version": 1, "threads": [*rows, row]}) + "\n")
        tmp.replace(path)


def saved(store: HermesStore, sid: str, title: str, cwd: str = "", at: float = 500.0) -> None:
    store.rows[sid] = {"id": sid, "title": title, "started_at": at, "message_count": 2, "archived": False,
                       "saved": True, **({"cwd": cwd} if cwd else {})}


class ThreadRecord(BridgeCase):
    def setUp(self):
        super().setUp()
        self.omher = tempfile.TemporaryDirectory()
        self.addCleanup(self.omher.cleanup)
        self.home = Path(self.omher.name) / ".omher"

    async def opened(self, env):
        env.bridge.omher_home = self.home  # one omher folder across bridge restarts
        s = await self.open(env)
        ok(await s.req("chat.open", bot="kami"))
        return s

    async def assert_never_a_thread(self, store: HermesStore, ids: list[str]) -> None:
        """Two bridge runs: ``ids`` are in no thread list, not in the main-chat note, refused by thread ops and never
        written into omher's record."""
        for _ in range(2):  # a restart takes nothing in either
            async with ThreadEnv(store) as env:
                s = await self.opened(env)
                listed = ok(await s.req("thread.list", bot="kami"))["threads"]
                self.assertEqual([t["thread"] for t in listed if t["thread"] in ids], [])
                ok(await s.req("chat.send", bot="kami", text="read the open thread note"))
                sent = env.clients["kami"].find("prompt.submit")[-1]["text"]
                for sid in ids:
                    self.assertNotIn(sid, sent)
                    self.assertEqual((await s.req("thread.open", bot="kami", thread=sid))["error"]["code"],
                                     "not_found")
            self.assertEqual(ob.thread_record_ids(self.home, "kami"), set())

    async def test_unrecorded_prefixed_sessions_are_never_threads(self):
        # every older `omher · ` shape omher's record does not hold: whatever its title or folder, left out
        store = HermesStore()
        saved(store, FOLDER_CHAT, "omher · khope@sionic.ai", HOME, at=300.0)  # folder-chat-shaped
        saved(store, "old-folder-without-cwd", "omher · historical-folder", at=350.0)  # no folder known
        saved(store, "old-folder-retitled", "omher · Revisit the release notes", HOME, at=400.0)  # renamed
        saved(store, "stored-th-old", "omher · 한도 체크", HOME, at=450.0)  # a task title
        saved(store, "stored-th-fold", "omher · recorded folder chat", HOME, at=480.0)
        ob.record_folder_chat(self.home, "kami", HOME, "stored-th-fold")  # folder.open recorded it
        await self.assert_never_a_thread(store, [FOLDER_CHAT, "old-folder-without-cwd", "old-folder-retitled",
                                                 "stored-th-old", "stored-th-fold"])
        self.assertFalse((self.home / ob.THREADS_FILE).exists())

    async def test_an_unrecorded_renamed_folder_chat_with_a_known_folder_is_not_a_thread(self):
        # the re-verifier's case: a folder chat saved before folder-chats.json, its folder on disk, renamed in Hermes
        folder = Path(self.omher.name) / "historical-folder"
        folder.mkdir()
        store = HermesStore()
        saved(store, "old-folder-retitled-qa", "omher · Revisit the release notes", str(folder), at=500.0)
        await self.assert_never_a_thread(store, ["old-folder-retitled-qa"])

    async def test_a_person_made_thread_is_recorded_and_listed_after_a_restart(self):
        store = HermesStore()
        saved(store, "stored-th-old", "omher · 한도 체크", HOME, at=400.0)  # unrecorded: never listed
        async with ThreadEnv(store) as env:
            s = await self.opened(env)
            self.assertEqual(ok(await s.req("thread.list", bot="kami"))["threads"], [])
            tid = ok(await s.req("thread.create", bot="kami", key="press1"))["thread"]
            self.assertEqual(ob.thread_record_ids(self.home, "kami"), {tid})
            self.assertEqual(ob.read_split_threads(self.home), [])  # a plain thread, not one the bot opened
            ok(await s.req("chat.send", bot="kami", session=tid, text="retry policy for the 502s"))
        saved(store, FOLDER_CHAT, "omher · khope@sionic.ai", HOME, at=300.0)
        async with ThreadEnv(store) as env2:
            s2 = await self.opened(env2)
            listed = ok(await s2.req("thread.list", bot="kami"))["threads"]
            self.assertEqual([(t["thread"], t["title"], t["split"]) for t in listed],
                             [(tid, "retry policy for the 502s", False)])
            ok(await s2.req("thread.open", bot="kami", thread=tid))
            ok(await s2.req("chat.send", bot="kami", text="hello"))
            sent = env2.clients["kami"].find("prompt.submit")[-1]["text"]
            self.assertIn(ob.THREAD_HINT_HEAD, sent)
            self.assertIn(tid, sent)
            self.assertNotIn(FOLDER_CHAT, sent)
            self.assertNotIn("stored-th-old", sent)

    async def test_a_recorded_thread_whose_title_lost_the_prefix_is_listed_after_a_restart(self):
        # the re-verifier's case: Hermes' stored search matches the title, so a recorded thread renamed without the
        # `omher · ` prefix is not in it; the record still makes it a thread, its row read from state.db (read-only)
        import sqlite3
        store = HermesStore()
        async with ThreadEnv(store) as env:
            s = await self.opened(env)
            tid = ok(await s.req("thread.create", bot="kami", key="press1"))["thread"]
            ok(await s.req("chat.send", bot="kami", session=tid, text="retry policy for the 502s"))
        # renamed in Hermes (no prefix any more) and not live after the restart: neither the live list nor the stored
        # search (it matches the title) returns it; only the profile's state.db holds it
        store.rows[tid]["title"] = "Retry policy (renamed)"
        store.rows[tid]["saved"] = False
        ob.record_thread(self.home, "kami", "stored-th-hidden")  # recorded, but hidden in Hermes: never listed
        async with ThreadEnv(store) as env2:
            db = env2.home / "profiles" / "kami" / "state.db"
            con = sqlite3.connect(db)
            con.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, title TEXT, started_at REAL, message_count INT,"
                        " cwd TEXT, archived INT, hidden INT)")
            con.execute("INSERT INTO sessions VALUES (?, ?, 900.0, 3, '/work/x', 0, 0)", (tid, "Retry policy (renamed)"))
            con.execute("INSERT INTO sessions VALUES ('stored-th-hidden', 'Hidden one', 600.0, 2, NULL, 0, 1)")
            con.execute("INSERT INTO sessions VALUES (?, 'Bot Chat', 1.0, 1, NULL, 0, 0)", (FOLDER_CHAT,))
            con.commit()
            con.close()
            s2 = await self.opened(env2)
            listed = ok(await s2.req("thread.list", bot="kami"))["threads"]
            self.assertEqual([(t["thread"], t["title"], t["cwd"]) for t in listed],
                             [(tid, "Retry policy (renamed)", "/work/x")])
            ok(await s2.req("chat.send", bot="kami", text="hello"))
            sent = env2.clients["kami"].find("prompt.submit")[-1]["text"]
            self.assertIn(tid, sent)
            self.assertNotIn("stored-th-hidden", sent)
            self.assertNotIn(FOLDER_CHAT, sent)
            ok(await s2.req("thread.open", bot="kami", thread=tid))

    async def test_a_recorded_split_thread_is_listed_and_an_unrecorded_one_is_not(self):
        store = HermesStore()
        saved(store, "stored-th-split", "omher · bot task", at=700.0)
        saved(store, "stored-th-stray", "omher · not recorded", at=800.0)
        ob.record_split_thread(self.home, {"profile": "kami", "stored": "stored-th-split", "input": "in-1"})
        async with ThreadEnv(store) as env:
            s = await self.opened(env)
            listed = ok(await s.req("thread.list", bot="kami"))["threads"]
            self.assertEqual([(t["thread"], t["split"]) for t in listed], [("stored-th-split", True)])

    async def test_an_older_bridge_rewriting_split_threads_keeps_person_made_threads(self):
        store = HermesStore()
        async with ThreadEnv(store) as env:
            s = await self.opened(env)
            tid = ok(await s.req("thread.create", bot="kami", key="press1"))["thread"]
            ok(await s.req("chat.send", bot="kami", session=tid, text="retry policy"))
        ob.record_split_thread(self.home, {"profile": "kami", "stored": "s-split", "input": "in-1"})
        # an older omher (base 6a5f3c388) records a split thread: its writer keeps only entries with an input id
        old_split_writer(self.home, {"profile": "kami", "stored": "s-split2", "input": "in-2"})
        self.assertEqual([r["stored"] for r in ob.read_split_threads(self.home)], ["s-split", "s-split2"])
        self.assertEqual(ob.thread_record_ids(self.home, "kami"), {tid, "s-split", "s-split2"})
        async with ThreadEnv(store) as env2:
            s2 = await self.opened(env2)
            listed = ok(await s2.req("thread.list", bot="kami"))["threads"]
            self.assertEqual([t["thread"] for t in listed], [tid])

    def test_the_record_files_stay_readable_both_ways(self):
        # an older file (split threads only) reads as before; person-made threads go to their own file, so the split
        # file stays what an older reader and writer know
        self.home.mkdir(parents=True)
        path = self.home / ob.SPLIT_THREADS_FILE
        old = {"profile": "kami", "stored": "s-split", "input": "in-1", "parent": "main", "created_at": 1.0}
        path.write_text(json.dumps({"version": 1, "threads": [old]}))
        self.assertEqual(ob.read_split_threads(self.home), [old])
        self.assertEqual(ob.thread_record_ids(self.home, "kami"), {"s-split"})
        ob.record_thread(self.home, "kami", "s-plain")
        ob.record_thread(self.home, "kami", "s-plain")  # already recorded: kept once
        self.assertEqual(json.loads(path.read_text()), {"version": 1, "threads": [old]})  # untouched
        plain = self.home / ob.THREADS_FILE
        doc = json.loads(plain.read_text())
        self.assertEqual(set(doc), {"version", "threads"})
        self.assertEqual([r["stored"] for r in doc["threads"]], ["s-plain"])
        self.assertEqual(ob.read_split_threads(self.home), [old])
        self.assertEqual(ob.thread_record_ids(self.home, "kami"), {"s-split", "s-plain"})
        self.assertEqual(ob.thread_record_ids(self.home, "other"), set())
        if os.name != "nt":  # Windows stat does not expose POSIX owner/group mode bits.
            self.assertEqual(plain.stat().st_mode & 0o777, 0o600)

    def test_a_symlinked_thread_record_is_not_read(self):
        self.home.mkdir(parents=True)
        plain = self.home / ob.THREADS_FILE
        target = self.home / "elsewhere.json"
        target.write_text(json.dumps({"version": 1, "threads": [
            {"profile": "kami", "stored": "s-linked", "created_at": 1.0}]}))
        try:
            plain.symlink_to(target)
        except OSError as exc:
            if os.name == "nt" and getattr(exc, "winerror", None) == 1314:
                self.skipTest("creating symlinks requires an additional privilege on this Windows host")
            raise
        self.assertEqual(ob.thread_record_ids(self.home, "kami"), set())


if __name__ == "__main__":
    unittest.main()
