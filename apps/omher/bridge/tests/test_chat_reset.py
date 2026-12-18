"""Tests for canonical session reset (`/new`, `/reset`, `/clear`, `chat.reset`), `/undo`, and slash-confirm guards (#3575)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import omher_bridge as ob  # noqa: E402
from test_bridge import BridgeCase, Env, GatewayRPCError, MAIN_RUNTIME, MAIN_STORED  # noqa: E402
from test_thread_split import HermesStore, ThreadEnv, ok  # noqa: E402


class ChatResetAndSlashConfirmTests(BridgeCase):
    async def test_new_reset_and_clear_use_canonical_session_mutate_never_prompt_submit(self):
        for cmd in ("/new", "  /NEW  ", "/reset", "/clear", "/new fresh start"):
            with self.subTest(cmd=cmd):
                target = f"child-{abs(hash(cmd)) % 10000}"
                answers = {
                    "session.mutate": {
                        "session_id": MAIN_RUNTIME,
                        "operation": "reset",
                        "revision": 8,
                        "execution_generation": 4,
                        "target_session_id": target,
                        "previous_target_session_id": MAIN_STORED,
                    },
                }
                async with Env(answers=answers) as env:
                    s = await self.open(env)
                    await s.req("chat.open", bot="kami")
                    c = env.clients["kami"]
                    r = await s.req("chat.send", bot="kami", text=cmd)
                    self.assertTrue(r["ok"], r)
                    self.assertTrue(r["result"].get("reset"))
                    self.assertEqual(r["result"]["session_id"], MAIN_RUNTIME)
                    self.assertEqual(r["result"]["target_session_id"], target)
                    # Never admitted via prompt.submit (would trigger AuthorityRefusal('session_busy') in Hermes)
                    self.assertEqual(c.find("prompt.submit"), [])
                    [mut] = [m for m in c.find("session.mutate") if m["operation"] == "reset"]
                    self.assertEqual(mut["session_id"], MAIN_RUNTIME)
                    self.assertEqual(mut["payload"], {})
                    self.assertEqual(mut["expected_revision"], 7)
                    self.assertEqual(mut["expected_generation"], 3)
                    await s.until(lambda ev: any(e["event"] == "chat.reset" for e in ev))
                    [ev] = [e for e in s.events if e["event"] == "chat.reset"]
                    self.assertEqual(ev["bot"], "kami")
                    self.assertEqual(ev["session_id"], MAIN_RUNTIME)
                    self.assertEqual(ev["target_session_id"], target)
                    self.assertEqual(ev["previous_target_session_id"], MAIN_STORED)
                    # Logical Bot Chat binding is preserved; generation advances
                    conn = env.bridge.conns["kami"]
                    self.assertEqual(conn.main_id, MAIN_RUNTIME)
                    self.assertEqual(conn.main_stored, MAIN_STORED)
                    self.assertEqual(conn.generation, 4)

    async def test_session_updated_dedupes_own_reset_and_propagates_external_reset(self):
        answers = {
            "session.mutate": {
                "session_id": MAIN_RUNTIME,
                "operation": "reset",
                "revision": 8,
                "execution_generation": 4,
                "target_session_id": "child-own-1",
                "previous_target_session_id": MAIN_STORED,
            },
        }
        async with ThreadEnv(HermesStore(), answers=answers) as env:
            s = await self.open(env)
            ok(await s.req("chat.open", bot="kami"))
            ok(await s.req("thread.list", bot="kami"))
            c = env.clients["kami"]
            # First normal message caches hint_sig
            ok(await s.req("chat.send", bot="kami", text="hello"))
            self.assertIsNotNone(env.bridge.conns["kami"].hint_sig)

            # Own reset via /new emits chat.reset once and clears hint_sig
            ok(await s.req("chat.send", bot="kami", text="/new"))
            await s.until(lambda ev: any(e["event"] == "chat.reset" for e in ev))
            # Duplicate session.updated from Hermes for the same target_session_id emits nothing extra
            c.push("session.updated", {
                "session_id": MAIN_RUNTIME,
                "operation": "reset",
                "execution_generation": 4,
                "target_session_id": "child-own-1",
                "previous_target_session_id": MAIN_STORED,
            })
            # Next normal message after reset gets full [omher] Open threads: note again
            ok(await s.req("chat.send", bot="kami", text="fresh turn"))
            sent = c.find("prompt.submit")[-1]["text"]
            self.assertIn(ob.THREAD_HINT_SPLIT, sent)
            self.assertIsNotNone(env.bridge.conns["kami"].hint_sig)

            # External client reset (new target_session_id) clears hint_sig and emits a second chat.reset
            c.push("session.updated", {
                "session_id": MAIN_RUNTIME,
                "operation": "reset",
                "execution_generation": 5,
                "target_session_id": "child-ext-2",
                "previous_target_session_id": "child-own-1",
            })
            await s.until(lambda ev: sum(1 for e in ev if e["event"] == "chat.reset") == 2)
            self.assertIsNone(env.bridge.conns["kami"].hint_sig)
            self.assertEqual(env.bridge.conns["kami"].generation, 5)
            reset_targets = [e["target_session_id"] for e in s.events if e["event"] == "chat.reset"]
            self.assertEqual(reset_targets, ["child-own-1", "child-ext-2"])

    async def test_chat_reset_op_works_on_main_and_thread_and_retries_conflicts(self):
        attempts = {"n": 0}

        def mutate_answer(params):
            if params["operation"] != "reset":
                return {"session_id": params["session_id"], "operation": params["operation"]}
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise GatewayRPCError("stale_generation", {"revision": 9, "execution_generation": 6})
            return {
                "session_id": params["session_id"],
                "operation": "reset",
                "revision": 10,
                "execution_generation": 7,
                "target_session_id": f"child-try-{attempts['n']}",
                "previous_target_session_id": MAIN_STORED,
            }

        async with ThreadEnv(HermesStore(), answers={"session.mutate": mutate_answer}) as env:
            s = await self.open(env)
            ok(await s.req("chat.open", bot="kami"))
            r = ok(await s.req("chat.reset", bot="kami"))
            self.assertEqual(r["session_id"], MAIN_RUNTIME)
            self.assertEqual(r["target_session_id"], "child-try-2")
            reset_calls = [m for m in env.clients["kami"].find("session.mutate") if m["operation"] == "reset"]
            self.assertEqual(len(reset_calls), 2)
            self.assertEqual((reset_calls[1]["expected_revision"], reset_calls[1]["expected_generation"]), (9, 6))

            # Thread reset tags chat.reset with session=tid and keeps thread's logical stored_id intact
            tid = ok(await s.req("thread.create", bot="kami", title="Alpha"))["thread"]
            chat = env.bridge.conns["kami"].folders[tid]
            orig_stored = chat.stored_id
            tr = ok(await s.req("chat.reset", bot="kami", session=tid))
            self.assertEqual(tr["target_session_id"], f"{orig_stored}-reset-1")
            self.assertEqual(chat.stored_id, orig_stored)
            await s.until(lambda ev: any(e["event"] == "chat.reset" and e.get("session") == tid for e in ev))

    async def test_chat_reset_refuses_her_and_handles_legacy_gateway(self):
        async with Env(legacy=True) as env:
            s = await self.open(env)
            await s.req("chat.open", bot="kami")
            r = await s.req("chat.reset", bot="kami")
            self.assertFalse(r["ok"])
            self.assertEqual(r["error"]["code"], "unsupported")
            # On legacy gateways lacking session.mutate, `/new` via chat.send falls back cleanly to prompt.submit
            r2 = await s.req("chat.send", bot="kami", text="/new")
            self.assertTrue(r2["ok"], r2)
            self.assertEqual([p["text"] for p in env.clients["kami"].find("prompt.submit")], ["/new"])

        async with Env() as env:
            s = await self.open(env)
            await s.req("chat.open", bot="kami")
            conn = env.bridge.conns["kami"]
            conn.folders["her-1"] = ob.FolderChat("her-1", "", "rt-her-1", "stored-her-1", kind="her")
            r = await s.req("chat.reset", bot="kami", session="her-1")
            self.assertFalse(r["ok"])
            self.assertEqual(r["error"]["code"], "bad_request")

    async def test_undo_uses_canonical_rewind_never_prompt_submit(self):
        answers = {
            "session.resume": {
                "session_id": MAIN_RUNTIME,
                "stored_session_id": MAIN_STORED,
                "running": False,
                "messages": [
                    {"role": "user", "text": "first", "timestamp": 100.0, "row_id": 10},
                    {"role": "assistant", "text": "a1", "timestamp": 101.0, "row_id": 11},
                    {"role": "user", "text": "second", "timestamp": 102.0, "row_id": 12},
                    {"role": "assistant", "text": "a2", "timestamp": 103.0, "row_id": 13},
                    {"role": "user", "text": "hidden", "display_kind": "hidden", "row_id": 14},
                ],
                "info": {"model": "claude-opus-5-5", "provider": "claude-proxy", "reasoning_effort": "high"},
                "revision": 7,
                "execution_generation": 3,
                "prompts": [],
            },
            "session.mutate": {
                "session_id": MAIN_RUNTIME,
                "operation": "rewind",
                "revision": 8,
                "execution_generation": 4,
                "rewound_count": 4,
            },
        }
        async with Env(answers=answers) as env:
            s = await self.open(env)
            await s.req("chat.open", bot="kami")
            c = env.clients["kami"]

            r = await s.req("chat.send", bot="kami", text="/undo 2")
            self.assertTrue(r["ok"], r)
            self.assertEqual(c.find("prompt.submit"), [])
            [mut] = [m for m in c.find("session.mutate") if m["operation"] == "rewind"]
            self.assertEqual(mut["payload"], {"target_message_id": 10})
            await s.until(lambda ev: any(e["event"] == "rewound" for e in ev))
            [ev] = [e for e in s.events if e["event"] == "rewound"]
            self.assertEqual(ev["turns"], 2)
            self.assertIn("Undid 2 turns (4 message(s)).", ev["text"])

            # Invalid count (including Unicode digits like '²' and multiline trailing input) prints usage and never hits prompt.submit
            for bad in ("/undo zero", "/undo ²", "/undo 2\nfoo"):
                with self.subTest(bad=bad):
                    r_bad = await s.req("chat.send", bot="kami", text=bad)
                    self.assertTrue(r_bad["ok"], r_bad)
                    self.assertTrue(r_bad["result"].get("rewound"))
                    self.assertEqual(c.find("prompt.submit"), [])
            await s.until(lambda ev: sum(1 for e in ev if e["event"] == "message" and "Usage: /undo [N]" in e["text"]) >= 3)

    async def test_undo_skips_compaction_handoffs_and_watch_rows(self):
        answers = {
            "session.resume": {
                "session_id": MAIN_RUNTIME,
                "stored_session_id": MAIN_STORED,
                "running": False,
                "messages": [
                    {"role": "user", "text": "[CONTEXT COMPACTION]: prior summary", "timestamp": 90.0, "row_id": 5},
                    {"role": "user", "text": "human turn", "timestamp": 100.0, "row_id": 10},
                    {"role": "assistant", "text": "a1", "timestamp": 101.0, "row_id": 11},
                    {"role": "user", "text": '[Cronjob "slack-watch" output — scheduled job, not the user.]\nmsg', "timestamp": 102.0, "row_id": 12},
                    {"role": "assistant", "text": "watch reply", "timestamp": 103.0, "row_id": 13},
                ],
                "info": {"model": "claude-opus-5-5", "provider": "claude-proxy", "reasoning_effort": "high"},
                "revision": 7,
                "execution_generation": 3,
                "prompts": [],
            },
            "session.mutate": {
                "session_id": MAIN_RUNTIME,
                "operation": "rewind",
                "revision": 8,
                "execution_generation": 4,
                "rewound_count": 4,
            },
        }
        async with Env(answers=answers) as env:
            s = await self.open(env)
            await s.req("chat.open", bot="kami")
            env.bridge.conns["kami"].watch_names = {"slack-watch"}
            c = env.clients["kami"]

            r = await s.req("chat.send", bot="kami", text="/undo")
            self.assertTrue(r["ok"], r)
            self.assertTrue(r["result"].get("rewound"))
            [mut] = [m for m in c.find("session.mutate") if m["operation"] == "rewind"]
            # Skips compaction handoff (5) and watch delivery (12); targets the real human turn (10)
            self.assertEqual(mut["payload"], {"target_message_id": 10})

    async def test_slash_confirm_keywords_never_receive_open_threads_hint(self):
        async with ThreadEnv(HermesStore()) as env:
            s = await self.open(env)
            ok(await s.req("chat.open", bot="kami"))
            ok(await s.req("thread.list", bot="kami"))
            c = env.clients["kami"]

            # Bare confirmation replies (en/ko/ja/zh and !-prefixed) stay exact-matchable without wrapper hints
            for reply in ("approve", "always", "cancel", "!always", "  Approve Once  ", "승인", "항상", "취소", "承認", "批准"):
                with self.subTest(reply=reply):
                    ok(await s.req("chat.send", bot="kami", text=reply))
                    sent = c.find("prompt.submit")[-1]["text"]
                    self.assertEqual(sent, reply)
                    self.assertNotIn("[omher] Open threads:", sent)

            # A normal multi-word reply still receives the full [omher] Open threads: note cleanly
            ok(await s.req("chat.send", bot="kami", text="yes, please inspect the logs"))
            sent = c.find("prompt.submit")[-1]["text"]
            self.assertIn("[omher] Open threads:", sent)
            self.assertIn(ob.THREAD_HINT_SPLIT, sent)


if __name__ == "__main__":
    unittest.main()
