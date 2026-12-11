"""A thread is what omher's own record holds (`split-threads.json`), never what a row's `omher · ` title says: a folder
chat from before `folder-chats.json` existed is not a thread, a thread the person made is recorded when it is made and
listed after a restart, a bot's older threads are taken in once, and the main-chat note lists only threads. No Hermes,
no network beyond loopback."""
from __future__ import annotations

import json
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

    async def test_older_threads_are_adopted_once_and_folder_shaped_chats_never(self):
        store = HermesStore()
        saved(store, FOLDER_CHAT, "omher · khope@sionic.ai", HOME, at=300.0)  # folder-chat-shaped: never a thread
        saved(store, "stored-th-old", "omher · 한도 체크", HOME, at=400.0)  # a task title: an older thread
        saved(store, "stored-th-fold", "omher · recorded folder chat", HOME, at=450.0)
        ob.record_folder_chat(self.home, "kami", HOME, "stored-th-fold")  # folder.open recorded it
        async with ThreadEnv(store) as env:
            s = await self.opened(env)
            self.assertFalse(ob.threads_adopted(self.home, "kami"))
            listed = ok(await s.req("thread.list", bot="kami"))["threads"]
            self.assertEqual([(t["thread"], t["title"]) for t in listed], [("stored-th-old", "한도 체크")])
            self.assertTrue(ob.threads_adopted(self.home, "kami"))
            self.assertEqual(ob.thread_record_ids(self.home, "kami"), {"stored-th-old"})
            # the main-chat note names the thread and never the folder chats; thread ops refuse them too
            ok(await s.req("chat.send", bot="kami", text="hello"))
            sent = env.clients["kami"].find("prompt.submit")[-1]["text"]
            self.assertIn(ob.THREAD_HINT_HEAD, sent)
            self.assertIn("stored-th-old", sent)
            self.assertNotIn(FOLDER_CHAT, sent)
            self.assertNotIn("stored-th-fold", sent)
            for sid in (FOLDER_CHAT, "stored-th-fold"):
                self.assertEqual((await s.req("thread.open", bot="kami", thread=sid))["error"]["code"], "not_found")
        # a session titled `omher · ` after the one adoption is not taken in, on this bridge or the next
        saved(store, "stored-th-later", "omher · renamed elsewhere", "/tmp", at=600.0)
        async with ThreadEnv(store) as env2:
            s2 = await self.opened(env2)
            listed = ok(await s2.req("thread.list", bot="kami"))["threads"]
            self.assertEqual([t["thread"] for t in listed], ["stored-th-old"])
            self.assertEqual(ob.thread_record_ids(self.home, "kami"), {"stored-th-old"})

    async def test_a_person_made_thread_is_recorded_and_listed_after_a_restart(self):
        store = HermesStore()
        async with ThreadEnv(store) as env:
            s = await self.opened(env)
            self.assertEqual(ok(await s.req("thread.list", bot="kami"))["threads"], [])  # adopted: nothing older
            tid = ok(await s.req("thread.create", bot="kami", key="press1"))["thread"]
            self.assertEqual(ob.thread_record_ids(self.home, "kami"), {tid})
            self.assertEqual(ob.read_split_threads(self.home), [])  # a plain thread, not one the bot opened
            ok(await s.req("chat.send", bot="kami", session=tid, text="retry policy for the 502s"))
        saved(store, FOLDER_CHAT, "omher · khope@sionic.ai", HOME, at=300.0)  # appears after the adoption
        async with ThreadEnv(store) as env2:
            s2 = await self.opened(env2)
            listed = ok(await s2.req("thread.list", bot="kami"))["threads"]
            self.assertEqual([(t["thread"], t["title"], t["split"]) for t in listed],
                             [(tid, "retry policy for the 502s", False)])
            ok(await s2.req("thread.open", bot="kami", thread=tid))

    async def test_a_recorded_split_thread_is_listed_and_an_unrecorded_one_is_not(self):
        store = HermesStore()
        saved(store, "stored-th-split", "omher · bot task", at=700.0)
        saved(store, "stored-th-stray", "omher · not recorded", at=800.0)
        ob.adopt_threads(self.home, "kami", set(), done=True)  # the adoption already ran on this computer
        ob.record_split_thread(self.home, {"profile": "kami", "stored": "stored-th-split", "input": "in-1"})
        async with ThreadEnv(store) as env:
            s = await self.opened(env)
            listed = ok(await s.req("thread.list", bot="kami"))["threads"]
            self.assertEqual([(t["thread"], t["split"]) for t in listed], [("stored-th-split", True)])

    async def test_an_unrecorded_older_session_whose_folder_is_unknown_is_never_adopted(self):
        # no cwd in Hermes' row and none in state.db: it may be a folder chat from before folder-chats.json, so it is
        # neither listed nor named in the main-chat note (when unsure, left out); a known-folder task title still is
        store = HermesStore()
        saved(store, "old-folder-without-cwd", "omher · historical-folder", at=500.0)
        saved(store, "stored-th-old", "omher · 한도 체크", HOME, at=400.0)
        async with ThreadEnv(store) as env:
            s = await self.opened(env)
            listed = ok(await s.req("thread.list", bot="kami"))["threads"]
            self.assertEqual([t["thread"] for t in listed], ["stored-th-old"])
            self.assertEqual(ob.thread_record_ids(self.home, "kami"), {"stored-th-old"})
            ok(await s.req("chat.send", bot="kami", text="verify"))
            sent = env.clients["kami"].find("prompt.submit")[-1]["text"]
            self.assertIn("stored-th-old", sent)
            self.assertNotIn("old-folder-without-cwd", sent)
            self.assertEqual((await s.req("thread.open", bot="kami", thread="old-folder-without-cwd"))["error"]["code"],
                             "not_found")

    async def test_an_older_bridge_rewriting_split_threads_keeps_plain_threads_and_the_adoption(self):
        store = HermesStore()
        saved(store, "stored-th-old", "omher · 한도 체크", HOME, at=400.0)
        async with ThreadEnv(store) as env:
            s = await self.opened(env)
            ok(await s.req("thread.list", bot="kami"))  # adopts stored-th-old and marks kami adopted
            tid = ok(await s.req("thread.create", bot="kami", key="press1"))["thread"]
            ok(await s.req("chat.send", bot="kami", session=tid, text="retry policy"))
        ob.record_split_thread(self.home, {"profile": "kami", "stored": "s-split", "input": "in-1"})
        # an older omher (base 6a5f3c388) records a split thread: its writer keeps only entries with an input id
        old_split_writer(self.home, {"profile": "kami", "stored": "s-split2", "input": "in-2"})
        self.assertEqual([r["stored"] for r in ob.read_split_threads(self.home)], ["s-split", "s-split2"])
        self.assertTrue(ob.threads_adopted(self.home, "kami"))
        self.assertEqual(ob.thread_record_ids(self.home, "kami"), {"stored-th-old", tid, "s-split", "s-split2"})
        saved(store, "stored-th-later", "omher · renamed elsewhere", "/tmp", at=600.0)  # after the adoption
        async with ThreadEnv(store) as env2:
            s2 = await self.opened(env2)
            listed = ok(await s2.req("thread.list", bot="kami"))["threads"]
            self.assertEqual({t["thread"] for t in listed}, {"stored-th-old", tid})  # the adoption did not run again

    def test_the_record_files_stay_readable_both_ways(self):
        # an older file (split threads only, no `adopted`) reads as before; plain threads and the adoption mark go to
        # their own file, so the split file stays what an older reader and writer know
        self.home.mkdir(parents=True)
        path = self.home / ob.SPLIT_THREADS_FILE
        old = {"profile": "kami", "stored": "s-split", "input": "in-1", "parent": "main", "created_at": 1.0}
        path.write_text(json.dumps({"version": 1, "threads": [old]}))
        self.assertEqual(ob.read_split_threads(self.home), [old])
        self.assertEqual(ob.thread_record_ids(self.home, "kami"), {"s-split"})
        self.assertFalse(ob.threads_adopted(self.home, "kami"))
        ob.record_thread(self.home, "kami", "s-plain")
        ob.record_thread(self.home, "kami", "s-plain")  # already recorded: kept once
        ob.adopt_threads(self.home, "kami", {"s-older"}, done=True)
        self.assertEqual(json.loads(path.read_text()), {"version": 1, "threads": [old]})  # untouched
        plain = self.home / ob.THREADS_FILE
        doc = json.loads(plain.read_text())
        self.assertEqual(doc["version"], 1)
        self.assertEqual(doc["adopted"], ["kami"])
        self.assertEqual([r["stored"] for r in doc["threads"]], ["s-older", "s-plain"])
        self.assertEqual(ob.read_split_threads(self.home), [old])
        self.assertEqual(ob.thread_record_ids(self.home, "kami"), {"s-older", "s-split", "s-plain"})
        self.assertEqual(ob.thread_record_ids(self.home, "other"), set())
        self.assertEqual(plain.stat().st_mode & 0o777, 0o600)
        # a link in its place is never followed
        plain.unlink()
        (self.home / "elsewhere.json").write_text(json.dumps({"version": 1, "threads": [], "adopted": ["kami"]}))
        plain.symlink_to(self.home / "elsewhere.json")
        self.assertFalse(ob.threads_adopted(self.home, "kami"))

    def test_folder_chat_shape(self):
        self.assertTrue(ob.folder_chat_shaped("omher · khope@sionic.ai", HOME))
        self.assertTrue(ob.folder_chat_shaped("omher · khope@sionic.ai", HOME + "/"))
        self.assertFalse(ob.folder_chat_shaped("omher · 한도 체크", HOME))
        self.assertFalse(ob.folder_chat_shaped("omher · khope@sionic.ai", ""))


if __name__ == "__main__":
    unittest.main()
