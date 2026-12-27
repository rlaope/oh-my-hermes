"""The bot opens threads itself (`split`): the threads note on main-chat turns, the strict parser for ```omher-thread```
/ ```omher-thread-route``` blocks in a main-chat final answer, and what they do (thread made + task sent + link
event; route = an ask event only, never a thread). FakeGateway only; no Hermes, no model."""
from __future__ import annotations

import asyncio
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import omher_bridge as ob  # noqa: E402
from test_threads import HermesStore, ThreadEnv, ok  # noqa: E402
import test_bridge  # noqa: E402
from test_bridge import BridgeCase  # noqa: E402


def block(obj, kind="omher-thread") -> str:
    return f"```{kind}\n{json.dumps(obj, ensure_ascii=False)}\n```"


async def said(s, text="나눠서 해 줘"):
    """The person's own message in the main chat: the turn that answers it is theirs, so its blocks open threads."""
    return ok(await s.req("chat.send", bot="kami", text=text))


def to_threads(c) -> list[dict]:
    """The `prompt.submit` calls that went to threads (the person's own main-chat send left out)."""
    return [x for x in c.find("prompt.submit") if x["session_id"] != test_bridge.MAIN_RUNTIME]


def open_line(obj, kind="omher-thread") -> str:
    """The layout the real model writes: the JSON on the opening fence line, the closing fence on the next line."""
    return f"```{kind} {json.dumps(obj, ensure_ascii=False)}\n```"


A = {"title": "OG 502 원인", "task": "gateway 로그에서 502 원인 찾아줘"}
B = {"title": "릴리스 노트", "task": "v0.3 릴리스 노트 초안"}


class Parser(unittest.TestCase):
    def test_table(self):
        two = f"두 갈래로 나눠서 진행할게요.\n\n{block(A)}\n\n{block(B)}"
        cases = [
            # (name, text, thread blocks kept, route)
            ("plain block ok", f"나눌게요.\n\n{block(A)}", [A], None),
            ("inline one-line block ok", f'나눌게요.\n```omher-thread {json.dumps(A, ensure_ascii=False)}```', [A], None),
            ("two blocks", two, [A, B], None),
            ("inside a > quote ignored", "예시:\n> ```omher-thread\n> " + json.dumps(A) + "\n> ```", [], None),
            ("inside a ```md fence ignored", f"형식은 이래요:\n````md\n{block(A)}\n````", [], None),
            ("inside a ~~~ fence ignored", f"~~~\n{block(A)}\n~~~", [], None),
            # every valid block comes back; _split_answer opens SPLIT_MAX per turn and reports the rest (stage limit)
            ("4 blocks -> 4", "\n".join(block({"title": f"t{n}", "task": "x"}) for n in range(4)),
             [{"title": f"t{n}", "task": "x"} for n in range(4)], None),
            ("bad JSON dropped", "```omher-thread\n{\"title\": \"a\", \"task\": }\n```", [], None),
            ("extra key dropped", block({**A, "cwd": "/tmp"}), [], None),
            ("missing key dropped", block({"title": "a"}), [], None),
            ("non-string dropped", block({"title": "a", "task": 3}), [], None),
            ("long title dropped", block({"title": "x" * 81, "task": "y"}), [], None),
            ("80-char title ok", block({"title": "x" * 80, "task": "y"}), [{"title": "x" * 80, "task": "y"}], None),
            ("long task dropped", block({"title": "a", "task": "y" * 4001}), [], None),
            ("unclosed fence dropped", "```omher-thread\n" + json.dumps(A), [], None),
            ("route ok", "이건 그 스레드 이야기예요.\n" + block({"thread": "stored-th-1"}, "omher-thread-route"), [],
             {"thread": "stored-th-1"}),
            ("route extra key dropped", block({"thread": "x", "title": "y"}, "omher-thread-route"), [], None),
            ("second route ignored", block({"thread": "a"}, "omher-thread-route") + "\n" +
             block({"thread": "b"}, "omher-thread-route"), [], {"thread": "a"}),
            ("no block", "그냥 답이에요. `omher-thread` 라는 말만.", [], None),
            # the JSON on the opening fence line, closed on the next line (what the model writes under the hint)
            ("open-line block ok", f"나눌게요.\n\n{open_line(A)}\n\n{open_line(B)}\n\n한 줄 메모.", [A, B], None),
            ("open-line block with `code` in its task ok", open_line({"title": "t", "task": "run `git log`"}),
             [{"title": "t", "task": "run `git log`"}], None),
            ("open-line route ok", open_line({"thread": "stored-th-1"}, "omher-thread-route") + "\n이어서 할게요.", [],
             {"thread": "stored-th-1"}),
            ("open-line block inside a > quote ignored", "> " + open_line(A).replace("\n", "\n> "), [], None),
            ("open-line block inside a ````md fence ignored", f"````md\n{open_line(A)}\n````", [], None),
            ("open-line block inside a ~~~ fence ignored", f"~~~\n{open_line(A)}\n~~~", [], None),
            ("open-line block with a body ignored", f"```omher-thread {json.dumps(A)}\nmore\n```", [], None),
            ("open-line block never closed dropped", f"```omher-thread {json.dumps(A)}", [], None),
            ("open-line block extra key dropped", open_line({**A, "cwd": "/tmp"}), [], None),
            ("open-line long title dropped", open_line({"title": "x" * 81, "task": "y"}), [], None),
        ]
        for name, text, want, route in cases:
            with self.subTest(name):
                got, r, _ = ob.split_blocks(text)
                self.assertEqual(got, want)
                self.assertEqual(r, route)

    def test_blocks_are_hidden_from_the_shown_text(self):
        _, _, shown = ob.split_blocks(f"두 갈래로 나눠서 진행할게요.\n\n{block(A)}\n\n{block(B)}")
        self.assertEqual(shown, "두 갈래로 나눠서 진행할게요.")
        # a quoted / fenced example stays as written
        text = f"형식은 이래요:\n````md\n{block(A)}\n````"
        self.assertEqual(ob.split_blocks(text)[2], text)
        # an invalid block is not acted on, and its machine syntax is not shown either
        bad = block({**A, "cwd": "/tmp"})
        self.assertEqual(ob.split_blocks(bad)[2], "")
        # the open-line layout is hidden too; quoted it stays as written
        _, _, shown = ob.split_blocks(f"나눌게요.\n\n{open_line(A)}\n\n{open_line(B)}\n\n한 줄 메모.")
        self.assertEqual(shown, "나눌게요.\n\n한 줄 메모.")
        quoted = "> " + open_line(A).replace("\n", "\n> ")
        self.assertEqual(ob.split_blocks(quoted)[2], quoted)

    def test_hint_size_and_strip(self):
        rows = [{"thread": f"20261115_2{n:05d}_{'abcdef01'}", "title": "긴 스레드 제목 " * 6, "last": "마지막 줄 " * 30}
                for n in range(12)]
        note = ob.thread_hint(rows)
        self.assertLess(len(note), ob.THREAD_HINT_MAX)
        self.assertLess(len(ob.thread_hint([])), ob.THREAD_HINT_MAX)
        self.assertLessEqual(note.count("\n"), 8 + 3)  # head + at most 8 rows + two rules
        self.assertIn("```omher-thread {", note)
        self.assertIn("```omher-thread-route {", note)
        self.assertIn("written on one line as ```omher-thread {", ob.THREAD_HINT_SPLIT)
        self.assertIn("written on one line", ob.THREAD_HINT_ROUTE)
        self.assertLess(len(ob.thread_hint(rows[:1])), 700)  # one open thread, full last line: ~640
        sent = f"이거 해줘\n\n{note}"
        self.assertEqual(ob.split_thread_hint(sent), "이거 해줘")
        rows_out = ob.chat_messages([{"role": "user", "text": sent, "row_id": 1}])
        self.assertEqual(rows_out[0]["text"], "이거 해줘")
        # a person who types the head themselves keeps their words
        own = "[omher] Open threads: what is this?"
        self.assertEqual(ob.split_thread_hint(own), own)
        # THREAD_HINT_OFF strips cleanly on readback and _thread_hint_state reads the latest state
        sent_off = f"메인에서만 답해줘\n\n{ob.THREAD_HINT_OFF}"
        self.assertEqual(ob.split_thread_hint(sent_off), "메인에서만 답해줘")
        self.assertEqual(ob.chat_messages([{"role": "user", "text": sent_off, "row_id": 2}])[0]["text"], "메인에서만 답해줘")
        self.assertEqual(ob._thread_hint_state([{"role": "user", "text": sent}]), "on")
        self.assertEqual(ob._thread_hint_state([{"role": "user", "text": sent}, {"role": "user", "text": sent_off}]), "off")
        self.assertIsNone(ob._thread_hint_state([{"role": "user", "text": own}]))

    def test_reopened_main_chat_shows_answers_without_blocks(self):
        rows = [{"role": "user", "text": "둘 다 해줘", "row_id": 1},
                {"role": "assistant", "text": f"나눌게요.\n\n{block(A)}", "row_id": 2}]
        self.assertEqual(ob.chat_messages(rows, main=True)[1]["text"], "나눌게요.")
        self.assertIn("omher-thread", ob.chat_messages(rows)[1]["text"])  # a thread's own answer is left as is


class Effects(BridgeCase):
    async def opened(self, env):
        s = await self.open(env)
        ok(await s.req("chat.open", bot="kami"))
        return s

    async def test_no_note_until_the_app_shows_threads(self):
        async with ThreadEnv() as env:
            s = await self.opened(env)
            ok(await s.req("chat.send", bot="kami", text="hello"))
            self.assertEqual(env.clients["kami"].find("prompt.submit")[-1]["text"], "hello")
            ok(await s.req("thread.list", bot="kami"))
            ok(await s.req("chat.send", bot="kami", text="hello"))
            sent = env.clients["kami"].find("prompt.submit")[-1]["text"]
            self.assertTrue(sent.startswith("hello\n\n[omher] Open threads: none."), sent)
            self.assertEqual(ob.split_thread_hint(sent), "hello")

    async def test_a_slash_command_goes_bare_with_no_note(self):
        # Hermes reads everything after a slash command as its arguments: a note there turned `/usage` into
        # "Unknown /usage subcommand: [omher] Open threads: none. ..." (reported on Windows, any OS).
        async with ThreadEnv() as env:
            s = await self.opened(env)
            ok(await s.req("thread.list", bot="kami"))
            for cmd in ("/usage", "  /usage reset", "/model 맥미니 헤르메스 붙여줘", "/plan look at omher://terminal/abcdefgh23"):
                ok(await s.req("chat.send", bot="kami", text=cmd))
                self.assertEqual(env.clients["kami"].find("prompt.submit")[-1]["text"], cmd, cmd)
            ok(await s.req("chat.send", bot="kami", text="hello"))
            self.assertIn("[omher] Open threads:", env.clients["kami"].find("prompt.submit")[-1]["text"])

    async def test_a_slash_command_with_a_reply_target_is_refused_not_mangled(self):
        async with ThreadEnv() as env:
            s = await self.opened(env)
            before = len(env.clients["kami"].find("prompt.submit"))
            r = await s.req("chat.send", bot="kami", text="/usage", reply_to="s-any")
            self.assertFalse(r["ok"], r)
            self.assertEqual(len(env.clients["kami"].find("prompt.submit")), before)

    async def test_note_lists_open_threads_and_never_rides_a_thread_turn(self):
        async with ThreadEnv(HermesStore()) as env:
            s = await self.opened(env)
            ok(await s.req("thread.list", bot="kami"))
            tid = ok(await s.req("thread.create", bot="kami", title="Nightly 빌드"))["thread"]
            ok(await s.req("chat.send", bot="kami", session=tid, text="원인 찾아줘"))
            c = env.clients["kami"]
            self.assertEqual(c.find("prompt.submit")[-1]["text"], "원인 찾아줘")  # a thread turn: no note
            c.push("message.start", sid=f"rt-{tid}")
            c.push("message.complete", {"text": "원인은 캐시예요.\n\n고쳤어요: CI 캐시 키 갱신", "status": "complete"}, sid=f"rt-{tid}")
            await s.until(lambda ev: any(e["event"] == "turn.end" and e.get("session") == tid for e in ev))
            ok(await s.req("chat.send", bot="kami", text="상태 어때?"))
            sent = c.find("prompt.submit")[-1]["text"]
            self.assertIn(f'{tid} "Nightly 빌드" — 고쳤어요: CI 캐시 키 갱신', sent)
            self.assertLess(len(sent) - len("상태 어때?\n\n"), ob.THREAD_HINT_MAX)

    async def test_two_blocks_make_two_threads_with_their_tasks(self):
        async with ThreadEnv(HermesStore()) as env:
            s = await self.opened(env)
            ok(await s.req("thread.list", bot="kami"))
            c = env.clients["kami"]
            await said(s)
            c.push("message.start")
            c.push("message.complete", {"text": f"두 갈래로 나눠서 진행할게요.\n\n{block(A)}\n\n{block(B)}",
                                        "status": "complete", "persisted_turn": {"final_assistant_row_id": 77}})
            await s.until(lambda ev: sum(e["event"] == "thread.split" for e in ev) == 2
                          and len(to_threads(c)) == 2)
            msg = next(e for e in s.events if e["event"] == "message")
            self.assertEqual(msg["text"], "두 갈래로 나눠서 진행할게요.")  # no raw block in the bubble
            splits = [e for e in s.events if e["event"] == "thread.split"]
            self.assertEqual([e["title"] for e in splits], ["OG 502 원인", "릴리스 노트"])
            self.assertEqual({e["message"] for e in splits}, {"77"})
            subs = to_threads(c)
            self.assertEqual([x["session_id"] for x in subs], [f"rt-{e['thread']}" for e in splits])
            self.assertEqual([x["text"] for x in subs], [ob.split_task_text(A["task"], "나눠서 해 줘"), ob.split_task_text(B["task"], "나눠서 해 줘")])  # the task, without any note
            creates = [x for x in c.find("session.create") if x["title"].startswith(ob.THREAD_PREFIX)]
            self.assertEqual([env.store.rows[e["thread"]]["title"] for e in splits], ["omher · OG 502 원인", "omher · 릴리스 노트"])
            self.assertEqual(len(creates), 2)
            self.assertTrue(all(x.get("request_id", "").startswith("omher-thread:kami:split-") for x in creates))
            listed = ok(await s.req("thread.list", bot="kami"))["threads"]
            self.assertEqual(len(listed), 2)

    async def test_the_pictures_of_the_message_go_to_every_thread_with_the_task(self):
        """The person sent a picture with the request: each thread its answer opens gets that picture on its task, not
        only words about it. A later message without one hands over none."""
        import base64
        png = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16).decode()
        pic = {"path": "/h/cache/images/upload_1.png", "mime": "image/png"}
        async with ThreadEnv(HermesStore()) as env:
            s = await self.opened(env)
            ok(await s.req("thread.list", bot="kami"))
            c = env.clients["kami"]
            orig = c.rpc

            async def staging(method, **params):
                if method == "image.attach_bytes":
                    return {"attached": True, **pic, "text": "[User attached image: upload_1.png]"}
                return await orig(method, **params)

            c.rpc = staging
            aid = ok(await s.req("chat.attach", bot="kami", kind="image", name="a.png", data_base64=png))["attachment_id"]
            ok(await s.req("chat.send", bot="kami", text="나눠서 해 줘", attachment_ids=[aid]))
            c.push("message.start")
            c.push("message.complete", {"text": f"{block(A)}\n{block(B)}", "status": "complete"})
            await s.until(lambda ev: sum(e["event"] == "thread.split" for e in ev) == 2
                          and any(e["event"] == "turn.end" for e in ev))
            self.assertEqual([x.get("attachments") for x in to_threads(c)], [[pic], [pic]])
            self.assertEqual(env.bridge.conns["kami"].staged_attachments, {})
            await said(s, "이것도 따로")
            c.push("message.start")
            c.push("message.complete", {"text": block({"title": "새 일", "task": "해 줘"}), "status": "complete"})
            await s.until(lambda ev: sum(e["event"] == "thread.split" for e in ev) == 3)
            self.assertIsNone(to_threads(c)[-1]["attachments"])

    async def test_open_line_blocks_make_two_threads_too(self):
        """The real model's layout (JSON on the opening fence line, close on the next) opens threads the same way."""
        async with ThreadEnv(HermesStore()) as env:
            s = await self.opened(env)
            ok(await s.req("thread.list", bot="kami"))
            c = env.clients["kami"]
            await said(s)
            c.push("message.start")
            c.push("message.complete", {"text": f"{open_line(A)}\n\n{open_line(B)}\n\n두 작업이라 나눴어요.",
                                        "status": "complete", "persisted_turn": {"final_assistant_row_id": 78}})
            await s.until(lambda ev: sum(e["event"] == "thread.split" for e in ev) == 2
                          and len(to_threads(c)) == 2)
            msg = next(e for e in s.events if e["event"] == "message")
            self.assertEqual(msg["text"], "두 작업이라 나눴어요.")
            self.assertEqual([x["text"] for x in to_threads(c)], [ob.split_task_text(A["task"], "나눠서 해 줘"), ob.split_task_text(B["task"], "나눠서 해 줘")])

    async def test_four_blocks_make_three_and_a_thread_answer_makes_none(self):
        async with ThreadEnv(HermesStore()) as env:
            s = await self.opened(env)
            c = env.clients["kami"]
            text = "\n".join(block({"title": f"part {n}", "task": "do it"}) for n in range(4))
            await said(s)
            c.push("message.start")
            c.push("message.complete", {"text": text, "status": "complete"})
            await s.until(lambda ev: sum(e["event"] == "thread.split" for e in ev) == 3)
            await s.until(lambda ev: any(e["event"] == "turn.end" for e in ev))
            n = len(c.find("session.create"))
            # a thread's own answer with a block: never parsed (main chat only)
            tid = next(e for e in s.events if e["event"] == "thread.split")["thread"]
            c.push("message.start", sid=f"rt-{tid}")
            c.push("message.complete", {"text": block(A), "status": "complete"}, sid=f"rt-{tid}")
            await s.until(lambda ev: any(e["event"] == "message" and e.get("session") == tid for e in ev))
            self.assertEqual(len(c.find("session.create")), n)
            self.assertEqual(sum(e["event"] == "thread.split" for e in s.events), 3)

    async def test_block_in_a_tool_result_or_an_interrupted_turn_is_ignored(self):
        async with ThreadEnv(HermesStore()) as env:
            s = await self.opened(env)
            c = env.clients["kami"]
            n = len(c.find("session.create"))
            await said(s)
            c.push("message.start")
            c.push("tool.start", {"tool_id": "t1", "name": "read_file", "context": "README.md"})
            c.push("tool.complete", {"tool_id": "t1", "name": "read_file", "result": block(A), "summary": block(A)})
            c.push("tool.start", {"tool_id": "t2", "name": "read_file", "context": "NOTES.md"})
            c.push("tool.complete", {"tool_id": "t2", "name": "read_file", "result": open_line(A),
                                     "summary": open_line(A)})
            c.push("message.complete", {"text": "README를 읽었어요.", "status": "complete"})
            await s.until(lambda ev: sum(e["event"] == "turn.end" for e in ev) == 1)
            await said(s)
            c.push("message.start")
            c.push("message.complete", {"text": block(B), "status": "interrupted"})
            await s.until(lambda ev: sum(e["event"] == "turn.end" for e in ev) == 2)
            self.assertEqual(len(c.find("session.create")), n)
            self.assertNotIn("thread.split", s.kinds())
            self.assertNotIn("thread.split_failed", s.kinds())  # not a block the bot answered with: nothing to report

    async def test_route_to_an_open_thread_asks_and_never_creates(self):
        async with ThreadEnv(HermesStore()) as env:
            s = await self.opened(env)
            tid = ok(await s.req("thread.create", bot="kami", title="Nightly 빌드"))["thread"]
            c = env.clients["kami"]
            n = len(c.find("session.create"))
            c.push("message.start")
            c.push("message.complete", {"text": "이건 Nightly 빌드 스레드 이야기 같아요.\n" +
                                        block({"thread": tid}, "omher-thread-route"), "status": "complete"})
            await s.until(lambda ev: any(e["event"] == "thread.route" for e in ev))
            ask = next(e for e in s.events if e["event"] == "thread.route")
            self.assertEqual((ask["thread"], ask["title"]), (tid, "Nightly 빌드"))
            self.assertEqual(len(c.find("session.create")), n)  # never a thread
            self.assertEqual([x for x in c.find("prompt.submit")], [])  # nothing moved without the click
            msg = next(e for e in s.events if e["event"] == "message")
            self.assertEqual(msg["text"], "이건 Nightly 빌드 스레드 이야기 같아요.")

    def stream(self, c, text, turn="turn-1", segment=0, offset=0):
        """An answer as the canonical gateway streams it to a local viewer: stamped deltas (turn_id/segment/offset)."""
        for i in range(0, len(text), 40):
            c.push("message.delta", {"text": text[i:i + 40], "turn_id": turn, "segment": segment, "offset": offset + i})

    async def test_a_streamed_final_answer_with_null_text_opens_its_threads(self):
        """khope's case 2 (2026-11-30 11:10, row 230080): the turn's FINAL answer held two valid blocks, but Hermes'
        canonical gateway completes a turn it streamed to a local viewer with `text: null` (the stream was the
        delivery; gateway/session_settlement_recovery.completion_payload). The blocks are in the streamed answer."""
        async with ThreadEnv(HermesStore()) as env:
            s = await self.opened(env)
            ok(await s.req("thread.list", bot="kami"))
            c = env.clients["kami"]
            await said(s)
            c.push("message.start")
            self.stream(c, f"두 갈래로 나눌게요.\n\n{open_line(A)}\n\n{open_line(B)}\n\n한 줄 메모.")
            c.push("message.complete", {"text": None, "status": "complete", "admission_id": "adm-9",
                                        "persisted_turn": {"row_ids": [230079, 230080], "complete": True,
                                                           "final_assistant_row_id": 230080}})
            await s.until(lambda ev: sum(e["event"] == "thread.split" for e in ev) == 2
                          and len(to_threads(c)) == 2)
            splits = [e for e in s.events if e["event"] == "thread.split"]
            self.assertEqual([e["title"] for e in splits], [A["title"], B["title"]])
            self.assertEqual({e["message"] for e in splits}, {"230080"})
            self.assertEqual([x["text"] for x in to_threads(c)], [ob.split_task_text(A["task"], "나눠서 해 줘"), ob.split_task_text(B["task"], "나눠서 해 줘")])
            listed = ok(await s.req("thread.list", bot="kami"))["threads"]
            self.assertEqual(len(listed), 2)

    async def test_a_block_answer_that_a_steer_or_a_tool_continued_still_opens_its_thread(self):
        """A block in an earlier answer of the turn: the bot wrote it, then a steered message (or its own tool call)
        kept the turn going and the final answer has no block. Exactly one thread, once."""
        for boundary in ("steer", "tool"):
            with self.subTest(boundary):
                async with ThreadEnv(HermesStore()) as env:
                    s = await self.opened(env)
                    c = env.clients["kami"]
                    await said(s)
                    c.push("message.start")
                    first = f"스레드로 옮길게요.\n\n{open_line(A)}"
                    self.stream(c, first)
                    if boundary == "steer":
                        c.push("message.delta", {"text": None})  # the segment boundary before the steered input
                    c.push("tool.start", {"tool_id": "t1", "name": "terminal", "context": "git status"})
                    c.push("tool.complete", {"tool_id": "t1", "name": "terminal", "result": "{}"})
                    self.stream(c, "\n\n이어서 확인했어요.", offset=len(first))
                    c.push("message.complete", {"text": "이어서 확인했어요.", "status": "complete",
                                                "persisted_turn": {"final_assistant_row_id": 230025}})
                    await s.until(lambda ev: any(e["event"] == "thread.split" for e in ev)
                                  and any(e["event"] == "turn.end" for e in ev) and len(to_threads(c)) == 1)
                    await asyncio.sleep(0.05)
                    self.assertEqual(sum(e["event"] == "thread.split" for e in s.events), 1)
                    self.assertEqual([x["text"] for x in to_threads(c)], [ob.split_task_text(A["task"], "나눠서 해 줘")])

    async def test_a_replayed_answer_and_a_repeated_final_open_nothing_twice(self):
        """Hermes re-sends a turn's frames on a reconnect (same turn_id/segment/offset) and may repeat the streamed
        answer as the final text: one thread per block, per turn."""
        async with ThreadEnv(HermesStore()) as env:
            s = await self.opened(env)
            c = env.clients["kami"]
            await said(s)
            c.push("message.start")
            text = f"나눌게요.\n\n{open_line(A)}"
            self.stream(c, text)
            self.stream(c, text)  # the replay
            c.push("message.delta", {"text": None})
            c.push("message.complete", {"text": text, "status": "complete"})
            await s.until(lambda ev: any(e["event"] == "turn.end" for e in ev) and len(to_threads(c)) >= 1)
            await asyncio.sleep(0.1)
            self.assertEqual(sum(e["event"] == "thread.split" for e in s.events), 1)
            self.assertEqual(len(to_threads(c)), 1)

    async def test_split_max_and_route_rule_hold_across_the_answers_of_a_turn(self):
        async with ThreadEnv(HermesStore()) as env:
            s = await self.opened(env)
            tid = ok(await s.req("thread.create", bot="kami", title="Nightly 빌드"))["thread"]
            c = env.clients["kami"]
            await said(s)
            c.push("message.start")
            first = block({"thread": tid}, "omher-thread-route") + "\n" + \
                "\n".join(block({"title": f"part {n}", "task": "do it"}) for n in range(2))
            self.stream(c, first)
            c.push("tool.start", {"tool_id": "t1", "name": "terminal", "context": "ls"})
            c.push("tool.complete", {"tool_id": "t1", "name": "terminal", "result": "{}"})
            c.push("message.complete", {"text": "\n".join(block({"title": f"more {n}", "task": "x"}) for n in range(2)),
                                        "status": "complete"})
            await s.until(lambda ev: sum(e["event"] == "thread.split" for e in ev) == 3
                          and any(e["event"] == "turn.end" for e in ev))
            await asyncio.sleep(0.1)
            self.assertEqual(sum(e["event"] == "thread.split" for e in s.events), 3)  # SPLIT_MAX per turn
            self.assertNotIn("thread.route", s.kinds())  # a turn that opens threads does not also move the message

    async def test_a_route_in_an_earlier_answer_still_asks(self):
        async with ThreadEnv(HermesStore()) as env:
            s = await self.opened(env)
            tid = ok(await s.req("thread.create", bot="kami", title="Nightly 빌드"))["thread"]
            c = env.clients["kami"]
            n = len(c.find("session.create"))
            c.push("message.start")
            self.stream(c, "그 스레드 얘기 같아요.\n" + open_line({"thread": tid}, "omher-thread-route"))
            c.push("tool.start", {"tool_id": "t1", "name": "terminal", "context": "ls"})
            c.push("tool.complete", {"tool_id": "t1", "name": "terminal", "result": "{}"})
            c.push("message.complete", {"text": "확인했어요.", "status": "complete"})
            await s.until(lambda ev: any(e["event"] == "thread.route" for e in ev))
            self.assertEqual(next(e for e in s.events if e["event"] == "thread.route")["thread"], tid)
            self.assertEqual(len(c.find("session.create")), n)
            self.assertEqual(c.find("prompt.submit"), [])

    async def test_a_create_that_fails_is_told_to_the_person(self):
        """A refused create (or a task that could not be sent) is an event the main chat shows, not a log line only."""
        async with ThreadEnv(HermesStore()) as env:
            s = await self.opened(env)
            c = env.clients["kami"]
            real = c.rpc

            async def refuse(method, **params):
                if method == "session.create" and str(params.get("title", "")).startswith(ob.THREAD_PREFIX):
                    c.calls.append((method, params))
                    raise RuntimeError("gateway refused the create")
                return await real(method, **params)
            c.rpc = refuse
            await said(s)
            c.push("message.start")
            c.push("message.complete", {"text": block(A), "status": "complete",
                                        "persisted_turn": {"final_assistant_row_id": 5}})
            await s.until(lambda ev: any(e["event"] == "thread.split_failed" for e in ev))
            failed = next(e for e in s.events if e["event"] == "thread.split_failed")
            self.assertEqual((failed["title"], failed["message"], failed["stage"]), (A["title"], "5", "create"))
            self.assertIn("gateway refused the create", failed["error"])
            self.assertNotIn("thread.split", s.kinds())

    async def test_route_to_an_unknown_id_or_the_main_chat_is_ignored(self):
        async with ThreadEnv(HermesStore()) as env:
            s = await self.opened(env)
            c = env.clients["kami"]
            n = len(c.find("session.create"))
            for target in ("stored-th-404", ob_main()):
                c.push("message.start")
                c.push("message.complete", {"text": "이어서요.\n" + block({"thread": target}, "omher-thread-route"),
                                            "status": "complete"})
            await s.until(lambda ev: sum(e["event"] == "turn.end" for e in ev) == 2)
            self.assertNotIn("thread.route", s.kinds())
            self.assertEqual(len(c.find("session.create")), n)
            self.assertEqual(c.find("prompt.submit"), [])


def admitting():
    """Hermes naming each send's admission in its submit answer: adm-1, adm-2, ..."""
    seen: list[dict] = []

    def submit(params):
        seen.append(params)
        return {"status": "started" if len(seen) == 1 else "queued", "admission_id": f"adm-{len(seen)}",
                "execution_generation": 4}
    return submit


class RouteNamesItsMessage(BridgeCase):
    """`thread.route` names the message its turn answered (`input_id` and `admission_key`, as `chat.send` answered
    them), so the card never quotes one that only waits behind that turn."""

    async def opened(self, env):
        s = await self.open(env)
        ok(await s.req("chat.open", bot="kami"))
        return s, ok(await s.req("thread.create", bot="kami", title="Nightly 빌드"))["thread"], env.clients["kami"]

    async def test_a_bare_route_names_its_own_message_not_the_one_queued_behind_it(self):
        async with ThreadEnv(HermesStore(), answers={"prompt.submit": admitting()}) as env:
            s, tid, c = await self.opened(env)
            a = ok(await s.req("chat.send", bot="kami", text="이 그림 A 봐"))
            c.push("message.start", {}, admission_id="adm-1")
            await s.until(lambda ev: any(e["event"] == "turn.start" for e in ev))
            b = ok(await s.req("chat.send", bot="kami", text="그림 B도", queued=True))
            # B's turn starts in the same breath: the card is still about A
            c.push("message.complete", {"text": block({"thread": tid}, "omher-thread-route"), "status": "complete"},
                   admission_id="adm-1")
            c.push("message.start", {}, admission_id="adm-2")
            await s.until(lambda ev: any(e["event"] == "thread.route" for e in ev)
                          and sum(e["event"] == "turn.start" for e in ev) == 2)
            ask, = [e for e in s.events if e["event"] == "thread.route"]
            self.assertNotIn("message", s.kinds())  # the answer was the block alone
            self.assertNotEqual(a["input_id"], b["input_id"])
            self.assertEqual((ask["input_id"], ask["admission_key"]), (a["input_id"], a["admission_key"]))
            c.push("message.complete", {"text": block({"thread": tid}, "omher-thread-route"), "status": "complete"},
                   admission_id="adm-2")
            await s.until(lambda ev: sum(e["event"] == "thread.route" for e in ev) == 2)
            later = [e for e in s.events if e["event"] == "thread.route"][-1]
            self.assertEqual((later["input_id"], later["admission_key"]), (b["input_id"], b["admission_key"]))

    async def test_a_gateway_that_names_no_admission_still_names_the_input(self):
        async with ThreadEnv(HermesStore()) as env:
            s, tid, c = await self.opened(env)
            a = ok(await s.req("chat.send", bot="kami", text="이어서"))
            c.push("message.start")
            c.push("message.complete", {"text": block({"thread": tid}, "omher-thread-route"), "status": "complete"})
            await s.until(lambda ev: any(e["event"] == "thread.route" for e in ev))
            ask = next(e for e in s.events if e["event"] == "thread.route")
            self.assertEqual(ask["input_id"], a["input_id"])
            self.assertNotIn("admission_key", ask)

    async def steer(self, s, c, text):
        """A steer the turn reads with its next tool result."""
        ok(await s.req("chat.steer", bot="kami", text=text))
        c.push("tool.start", {"tool_id": f"t-{text}", "name": "terminal", "context": "ls"})
        c.push("tool.complete", {"tool_id": f"t-{text}", "name": "terminal", "result": "{}"})
        await s.until(lambda ev: any(e["event"] == "tool.end" and e["tool_id"] == f"t-{text}" for e in ev))

    async def test_a_route_names_the_steer_it_answers_not_one_that_came_after_the_block(self):
        async with ThreadEnv(HermesStore(), answers={"prompt.submit": admitting()}) as env:
            s, tid, c = await self.opened(env)
            c.answers["session.steer"] = {"status": "queued", "execution_generation": 4}
            a = ok(await s.req("chat.send", bot="kami", text="시작해"))
            c.push("message.start", {}, admission_id="adm-1")
            await s.until(lambda ev: any(e["event"] == "turn.start" for e in ev))
            await self.steer(s, c, "그 스레드로")
            c.push("message.interim", {"text": block({"thread": tid}, "omher-thread-route")})
            await s.until(lambda ev: any(e["event"] == "progress" for e in ev))
            await self.steer(s, c, "그리고 빨리")
            c.push("message.complete", {"text": "네.", "status": "complete"})
            await s.until(lambda ev: any(e["event"] == "thread.route" for e in ev))
            ask = next(e for e in s.events if e["event"] == "thread.route")
            self.assertEqual((ask["steer"], ask["admission_key"]), ("그 스레드로", a["admission_key"]))
            self.assertNotIn("input_id", ask)  # that would be the send which started the turn, another message

    async def test_two_steers_read_at_once_name_the_last_certain_one(self):
        for answers, want in ((["queued", "queued"], 1), (["queued", "odd"], 0)):
            with self.subTest(answers=answers):
                async with ThreadEnv(HermesStore(), answers={"prompt.submit": admitting()}) as env:
                    s, tid, c = await self.opened(env)
                    ok(await s.req("chat.send", bot="kami", text="시작해"))
                    c.push("message.start", {}, admission_id="adm-1")
                    await s.until(lambda ev: any(e["event"] == "turn.start" for e in ev))
                    for n, status in enumerate(answers):
                        c.answers["session.steer"] = {"status": status, "execution_generation": 4}
                        ok(await s.req("chat.steer", bot="kami", text=f"steer {n}"))
                    c.push("tool.start", {"tool_id": "t1", "name": "terminal", "context": "ls"})
                    c.push("tool.complete", {"tool_id": "t1", "name": "terminal", "result": "{}"})
                    c.push("message.complete", {"text": block({"thread": tid}, "omher-thread-route"), "status": "complete"})
                    await s.until(lambda ev: any(e["event"] == "thread.route" for e in ev))
                    ask = next(e for e in s.events if e["event"] == "thread.route")
                    self.assertEqual((ask["steer"], ask.get("input_id")), (f"steer {want}", None))

    async def test_a_steer_after_the_block_and_a_start_not_seen_keep_the_right_message(self):
        async with ThreadEnv(HermesStore(), answers={"prompt.submit": admitting()}) as env:
            s, tid, c = await self.opened(env)
            c.answers["session.steer"] = {"status": "queued", "execution_generation": 4}
            a = ok(await s.req("chat.send", bot="kami", text="이어서"))
            c.push("message.start", {}, admission_id="adm-1")
            c.push("message.interim", {"text": block({"thread": tid}, "omher-thread-route")})
            await s.until(lambda ev: any(e["event"] == "progress" for e in ev))
            await self.steer(s, c, "그리고 빨리")
            c.push("message.complete", {"text": "네.", "status": "complete"})
            await s.until(lambda ev: any(e["event"] == "thread.route" for e in ev))
            ask = next(e for e in s.events if e["event"] == "thread.route")
            self.assertEqual((ask["input_id"], ask["admission_key"]), (a["input_id"], a["admission_key"]))
            self.assertNotIn("steer", ask)
            s.events.clear()
            # the bridge joined a running turn: only its end names the admission
            c.push("message.complete", {"text": block({"thread": tid}, "omher-thread-route"), "status": "complete",
                                        "admission_id": "adm-9"})
            await s.until(lambda ev: any(e["event"] == "thread.route" for e in ev))
            ask = next(e for e in s.events if e["event"] == "thread.route")
            self.assertNotIn("input_id", ask)
            self.assertEqual(ask["admission_key"], ob._admission_key("adm-9")["admission_key"])

    async def test_a_background_turn_named_only_in_the_payload_never_takes_the_waiting_message(self):
        """`turn.start` reads the admission from the envelope, else from the payload. Whose turn it is reads the same
        one: a background turn that named itself in the payload took the person's queued send as its own."""
        async with ThreadEnv(HermesStore(), answers={"prompt.submit": admitting()}) as env:
            s, tid, c = await self.opened(env)
            a = ok(await s.req("chat.send", bot="kami", text="그림 A 봐"))
            route = {"text": block({"thread": tid}, "omher-thread-route"), "status": "complete"}
            for aid, want in (("cron-1", None), ("adm-1", a["input_id"])):
                s.events.clear()
                c.push("message.start", {"admission_id": aid})
                if want:
                    c.push("message.start", {"admission_id": aid})  # sent again on a reconnect: still one start
                c.push("message.complete", route)
                await s.until(lambda ev: any(e["event"] == "thread.route" for e in ev)
                              and any(e["event"] == "turn.end" for e in ev))
                start, = [e for e in s.events if e["event"] == "turn.start"]
                ask, = [e for e in s.events if e["event"] == "thread.route"]
                self.assertEqual(ask.get("input_id"), want)
                self.assertEqual(ask["admission_key"], start["admission_key"])
                self.assertEqual(start["admission_key"], ob._admission_key(aid)["admission_key"])


class NotAsked(BridgeCase):
    """A block opens threads only in a turn the person started (their chat.send) or steered. In any other main-chat
    turn (a background completion, an automation's delivery, a turn this bridge did not see start) it opens nothing,
    sends nothing, and the main chat names it (`thread.split_failed` stage unasked)."""

    async def opened(self, env):
        s = await self.open(env)
        ok(await s.req("chat.open", bot="kami"))
        return s

    async def nothing_opened(self, s, c, start: dict | None):
        n = len(c.find("session.create"))
        c.push("message.start", start)
        c.push("message.complete", {"text": f"두 갈래로 나눌게요.\n\n{block(A)}\n\n{open_line(B)}",
                                    "status": "complete", "persisted_turn": {"final_assistant_row_id": 61}})
        await s.until(lambda ev: sum(e["event"] == "thread.split_failed" for e in ev) == 2
                      and any(e["event"] == "turn.end" for e in ev))
        await asyncio.sleep(0.1)
        self.assertEqual(len(c.find("session.create")), n)  # no thread made
        self.assertEqual([x for x in c.find("session.create") if x["title"].startswith(ob.THREAD_PREFIX)], [])
        self.assertEqual(c.find("prompt.submit"), [])  # no task sent anywhere
        self.assertNotIn("thread.split", s.kinds())
        failed = [e for e in s.events if e["event"] == "thread.split_failed"]
        self.assertEqual([(e["title"], e["message"], e["stage"], e["error"]) for e in failed],
                         [(A["title"], "61", "unasked", ""), (B["title"], "61", "unasked", "")])
        msg = next(e for e in s.events if e["event"] == "message")
        self.assertEqual(msg["text"], "두 갈래로 나눌게요.")  # no raw block in the bubble
        self.assertNotIn("omher-thread", msg["text"])

    async def test_a_turn_with_no_send_opens_nothing_and_reports_each_block(self):
        async with ThreadEnv(HermesStore()) as env:
            s = await self.opened(env)
            ok(await s.req("thread.list", bot="kami"))
            await self.nothing_opened(s, env.clients["kami"], None)

    async def test_a_background_completion_turn_opens_nothing(self):
        async with ThreadEnv(HermesStore()) as env:
            s = await self.opened(env)
            ok(await s.req("thread.list", bot="kami"))
            await self.nothing_opened(s, env.clients["kami"], {"display_kind": "process_complete"})

    async def test_the_persons_earlier_turn_does_not_carry_into_the_next(self):
        """The person's turn ended; the next main-chat turn (an automation's) is not theirs."""
        async with ThreadEnv(HermesStore()) as env:
            s = await self.opened(env)
            c = env.clients["kami"]
            await said(s, "안녕")
            c.push("message.start")
            c.push("message.complete", {"text": "안녕하세요.", "status": "complete"})
            await s.until(lambda ev: any(e["event"] == "turn.end" for e in ev))
            s.events.clear()
            c.calls.clear()
            await self.nothing_opened(s, c, None)

    async def test_an_automation_turn_the_person_steered_opens_its_thread(self):
        async with ThreadEnv(HermesStore()) as env:
            s = await self.opened(env)
            c = env.clients["kami"]
            c.answers["session.steer"] = {"status": "queued", "execution_generation": 4}
            c.push("message.start")  # an automation's turn: no chat.send
            stream(c, "오늘 브리핑이에요.")
            await s.until(lambda ev: any(e["event"] == "turn.start" for e in ev))
            ok(await s.req("chat.steer", bot="kami", text="B는 따로 스레드에서 해 줘"))
            c.push("tool.start", {"tool_id": "t1", "name": "terminal", "context": "ls"})
            c.push("tool.complete", {"tool_id": "t1", "name": "terminal", "result": "{}"})
            stream(c, f"B는 스레드로 옮길게요.\n\n{open_line(B)}", segment=1)
            c.push("message.complete", {"text": None, "status": "complete"})
            await s.until(lambda ev: any(e["event"] == "thread.split" for e in ev)
                          and any(e["event"] == "turn.end" for e in ev))
            split = next(e for e in s.events if e["event"] == "thread.split")
            self.assertEqual((split["title"], split.get("asked")), (B["title"], "B는 따로 스레드에서 해 줘"))
            self.assertEqual([x["text"] for x in to_threads(c)], [ob.split_task_text(B["task"], "B는 따로 스레드에서 해 줘")])
            self.assertNotIn("thread.split_failed", s.kinds())


class HandedOver(BridgeCase):
    """A thread the bot opens is the bot's work: its task reaches the thread marked as the bot's (with the person's own
    words in the main chat), reads back as a `split_task` row (never the person's bubble, after a restart too), and the
    app hears `thread.split` only once that task is Hermes'. A block past SPLIT_MAX is reported, never dropped quietly."""

    async def opened(self, env):
        s = await self.open(env)
        ok(await s.req("chat.open", bot="kami"))
        return s

    async def test_the_task_is_sent_before_the_thread_is_announced(self):
        async with ThreadEnv(HermesStore()) as env:
            s = await self.opened(env)
            c = env.clients["kami"]
            seen = []
            emit = env.bridge.emit

            async def spy(event, bot, **kw):
                if event in ("thread.split", "thread.added"):
                    seen.append((event, kw.get("thread"), [x["session_id"] for x in c.find("prompt.submit")]))
                return await emit(event, bot, **kw)

            env.bridge.emit = spy
            ok(await s.req("chat.send", bot="kami", text="둘 다 해줘"))
            c.push("message.start")
            c.push("message.complete", {"text": f"나눌게요.\n\n{block(A)}\n\n{block(B)}", "status": "complete",
                                        "persisted_turn": {"final_assistant_row_id": 90}})
            await s.until(lambda ev: sum(e["event"] == "thread.split" for e in ev) == 2)
            self.assertEqual([x[0] for x in seen], ["thread.split", "thread.split"])  # no early thread.added
            for _, tid, sent in seen:
                self.assertIn(f"rt-{tid}", sent)  # its task already went to Hermes when the app hears of it
            splits = [e for e in s.events if e["event"] == "thread.split"]
            self.assertEqual([(e["task"], e["asked"]) for e in splits], [(A["task"], "둘 다 해줘"), (B["task"], "둘 다 해줘")])
            subs = [x["text"] for x in c.find("prompt.submit") if x["session_id"].startswith("rt-stored-th-")]
            self.assertEqual(subs, [ob.split_task_text(A["task"], "둘 다 해줘"), ob.split_task_text(B["task"], "둘 다 해줘")])
            listed = ok(await s.req("thread.list", bot="kami"))["threads"]
            self.assertEqual({t["split"] for t in listed}, {True})
            # a thread the person makes is not the bot's
            mine = ok(await s.req("thread.create", bot="kami", title="내 스레드"))
            self.assertFalse(mine["split"])

    async def test_a_fourth_block_is_reported_with_stage_limit(self):
        async with ThreadEnv(HermesStore()) as env:
            s = await self.opened(env)
            c = env.clients["kami"]
            text = "\n".join(block({"title": f"part {n}", "task": "do it"}) for n in range(5))
            await said(s)
            c.push("message.start")
            c.push("message.complete", {"text": text, "status": "complete"})
            await s.until(lambda ev: sum(e["event"] == "thread.split" for e in ev) == 3
                          and sum(e["event"] == "thread.split_failed" for e in ev) == 2)
            failed = [e for e in s.events if e["event"] == "thread.split_failed"]
            self.assertEqual([(e["title"], e["stage"]) for e in failed], [("part 3", "limit"), ("part 4", "limit")])
            self.assertEqual(len([x for x in c.find("session.create") if x["title"].startswith(ob.THREAD_PREFIX)]), 3)

    def test_a_task_row_reads_back_as_the_bots_after_a_restart(self):
        sent = ob.split_task_text("gateway 로그에서 502 원인을 찾는다. " * 3, "502 원인 찾아줘")
        rows = [{"role": "user", "text": sent, "row_id": 1, "timestamp": 5.0},
                {"role": "assistant", "text": "로그부터 볼게요.", "row_id": 2, "timestamp": 6.0},
                {"role": "user", "text": "로그 위치는 /var/log야", "row_id": 3, "timestamp": 7.0}]
        rec = {"profile": "kami", "stored": "stored-th-1", "input": "in-1"}  # omher's record of a thread the bot opened
        out = ob.chat_messages(rows, split=rec)
        self.assertEqual(out[0], {"id": "1", "role": "user", "text": "", "ts": 5.0, "kind": "split_task",
                                  "split_task": {"task": ("gateway 로그에서 502 원인을 찾는다. " * 3).strip(),
                                                 "asked": "502 원인 찾아줘"}})
        self.assertEqual([m.get("kind") for m in out], ["split_task", None, None])
        self.assertEqual(out[2]["text"], "로그 위치는 /var/log야")
        # without that record (a thread the person made) the same words stay the person's message
        self.assertNotIn("kind", ob.chat_messages(rows)[0])
        # no asked words known: the task alone; a person typing the head text keeps their words
        self.assertEqual(ob.split_task_shown(ob.split_task_text("t")), {"task": "t"})
        self.assertIsNone(ob.split_task_shown("[omher split] is what I typed"))
        # a task that went with the person's picture: Hermes' picture lines are no words of theirs, the picture shows
        pictured = ob.split_task_text("fix it", "look") + "\n\n[Image attached at: /p/cache/a.png]\n[screenshot]"
        want = {"task": "fix it", "asked": "look", "files": [{"name": "a.png", "kind": "image", "path": "/p/cache/a.png"}]}
        self.assertEqual(ob.split_task_shown(pictured), want)
        shown = ob.chat_messages([{"role": "user", "text": pictured, "row_id": 1}], split=rec)
        self.assertEqual(shown[0]["split_task"], want)
        # the main chat never has one
        self.assertNotIn("kind", ob.chat_messages(rows, main=True, split=rec)[0])
        # Hermes' queue before its first save (pending_turns), in a thread
        snap = {"messages": [], "pending": [{"admission_id": "a1", "status": "started", "text": sent, "sequence": 1,
                                             "input_id": "in-1"}]}
        _, _, queued = ob.pending_turns(snap, split=rec)
        self.assertEqual(queued[0]["kind"], "split_task")
        self.assertNotIn("files", queued[0]["split_task"])
        # the pictures that went with it are in the admission, not in its text: the card has them before the first save
        files = [{"name": "a.png", "kind": "image", "path": "/p/cache/a.png"}]
        self.assertEqual(ob.pending_turns(snap, split=rec, pictures={"a1": files})[2][0]["split_task"]["files"], files)
        # the admission is the task only under the input id the task went with
        self.assertNotIn("kind", ob.pending_turns(snap, split={**rec, "input": "other"})[2][0])
        self.assertEqual(ob.pending_turns(snap)[2][0]["text"], sent.strip())  # the main chat reads it as typed
        # Hermes' list preview (the first user row, clipped): the head comes off and marks the thread as the bot's
        self.assertEqual(ob.split_preview(sent[:60] + "..."), (sent[len(ob.SPLIT_TASK_HEAD):60].strip() + "...", True))
        self.assertEqual(ob.split_preview("내가 친 말"), ("내가 친 말", False))

    async def test_the_full_note_only_when_the_open_threads_changed(self):
        async with ThreadEnv(HermesStore()) as env:
            s = await self.opened(env)
            c = env.clients["kami"]
            ok(await s.req("thread.list", bot="kami"))
            ask = "이런것들 ui 개선안 도출좀 채팅 전반적으로 봇기능 전부"
            last = lambda: c.find("prompt.submit")[-1]["text"]  # noqa: E731
            ok(await s.req("chat.send", bot="kami", text=ask))
            first = last()
            self.assertIn(ob.THREAD_HINT_SPLIT, first)  # this run's first main-chat message: the whole note
            ok(await s.req("chat.send", bot="kami", text=ask))
            self.assertEqual(last(), f"{ask}\n\n{ob.THREAD_HINT_SHORT}")  # same open threads: one short line
            self.assertIn("```omher-thread {", ob.THREAD_HINT_SHORT)  # the block syntax is still in every message
            self.assertIn("```omher-thread-route {", ob.THREAD_HINT_SHORT)
            self.assertEqual(ob.split_thread_hint(last()), ask)
            self.assertEqual(ob.chat_messages([{"role": "user", "text": last(), "row_id": 1}])[0]["text"], ask)
            tid = ok(await s.req("thread.create", bot="kami", title="Nightly 빌드"))["thread"]
            ok(await s.req("chat.send", bot="kami", text=ask))
            self.assertIn(f'{tid} "Nightly 빌드"', last())  # a new open thread: the whole note again
            ok(await s.req("chat.send", bot="kami", text="/new"))
            ok(await s.req("chat.send", bot="kami", text=ask))
            self.assertIn(ob.THREAD_HINT_ROUTE, last())  # after a slash command (a new session): the whole note
            ok(await s.req("chat.send", bot="kami", text=ask))
            self.assertLess(len(last()) - len(ask), 220)


def stream(c, text, turn="turn-1", segment=0, offset=0):
    for i in range(0, len(text), 40):
        c.push("message.delta", {"text": text[i:i + 40], "turn_id": turn, "segment": segment, "offset": offset + i})


def resumed_with_task(c):
    """session.resume of a thread answers the rows Hermes saved: the text omher submitted there first."""
    real = c.rpc

    async def rpc(method, **params):
        res = await real(method, **params)
        sid = str(params.get("session_id") or "")
        if method == "session.resume" and sid.startswith("stored-th-"):
            sent = [x["text"] for x in c.find("prompt.submit") if x["session_id"] == f"rt-{sid}"]
            res = {**res, "messages": [{"role": "user", "text": sent[0], "row_id": 1, "timestamp": 5.0},
                                       {"role": "assistant", "text": "볼게요.", "row_id": 2, "timestamp": 6.0}]}
        return res
    c.rpc = rpc


class ReviewFixes(BridgeCase):
    """Review findings on the split threads: whose words a thread quotes, the threads note after a refused send,
    where a row's provenance comes from, and which main-chat message a card points at."""

    async def opened(self, env):
        s = await self.open(env)
        ok(await s.req("chat.open", bot="kami"))
        return s

    async def test_a_thread_opened_after_a_steer_quotes_the_steered_words(self):
        for answer, want in (({"status": "queued", "execution_generation": 4}, "B 작업도 별도 스레드에서 해 주세요"),
                             ({}, None)):  # uncertain: Hermes may or may not have read it, so no words are quoted
            with self.subTest(answer=answer):
                async with ThreadEnv(HermesStore()) as env:
                    s = await self.opened(env)
                    c = env.clients["kami"]
                    c.answers["session.steer"] = answer
                    ok(await s.req("chat.send", bot="kami", text="A 작업만 조사해 주세요"))
                    c.push("message.start")
                    stream(c, "A부터 볼게요.")
                    await s.until(lambda ev: any(e["event"] == "turn.start" for e in ev))
                    ok(await s.req("chat.steer", bot="kami", text="B 작업도 별도 스레드에서 해 주세요"))
                    c.push("tool.start", {"tool_id": "t1", "name": "terminal", "context": "ls"})
                    c.push("tool.complete", {"tool_id": "t1", "name": "terminal", "result": "{}"})
                    stream(c, f"B는 스레드로 옮길게요.\n\n{open_line(B)}", segment=1)
                    c.push("message.complete", {"text": None, "status": "complete"})
                    await s.until(lambda ev: any(e["event"] == "thread.split" for e in ev))
                    split = next(e for e in s.events if e["event"] == "thread.split")
                    self.assertEqual(split.get("asked"), want)
                    subs = [x["text"] for x in c.find("prompt.submit") if x["session_id"].startswith("rt-stored-th-")]
                    self.assertEqual(subs, [ob.split_task_text(B["task"], want or "")])

    async def test_a_refused_send_keeps_the_full_threads_note_for_the_retry(self):
        async with ThreadEnv(HermesStore()) as env:
            s = await self.opened(env)
            c = env.clients["kami"]
            ok(await s.req("thread.list", bot="kami"))
            tries = []

            def submit(params):
                tries.append(params["text"])
                if len(tries) == 1:
                    return test_bridge.GatewayRPCError("request_failed")
                return {"status": "started", "admission_id": f"adm{len(tries)}", "execution_generation": 4}
            c.answers["prompt.submit"] = submit
            r = await s.req("chat.send", bot="kami", text="hello")
            self.assertFalse(r["ok"], r)
            self.assertIn(ob.THREAD_HINT_SPLIT, tries[0])
            ok(await s.req("chat.send", bot="kami", text="hello"))
            self.assertIn(ob.THREAD_HINT_SPLIT, tries[1])  # the first note never reached Hermes: the whole note again
            ok(await s.req("chat.send", bot="kami", text="hello"))
            self.assertEqual(tries[2], f"hello\n\n{ob.THREAD_HINT_SHORT}")

    async def test_a_person_typing_the_split_head_keeps_their_own_message(self):
        typed = "[omher split]\n내가 직접 쓴 메모"
        out = ob.chat_messages([{"role": "user", "text": typed, "row_id": 1, "timestamp": 1.0}])
        self.assertEqual((out[0].get("kind"), out[0]["text"]), (None, typed))
        snap = {"messages": [], "pending": [{"admission_id": "a1", "status": "started", "text": typed, "sequence": 1,
                                             "input_id": "typed-by-me"}]}
        self.assertEqual(ob.pending_turns(snap)[2][0]["text"], typed)
        async with ThreadEnv(HermesStore()) as env:
            s = await self.opened(env)
            c = env.clients["kami"]
            tid = ok(await s.req("thread.create", bot="kami", title="내 스레드"))["thread"]
            ok(await s.req("chat.send", bot="kami", session=tid, text="[omher split] is a tag I use"))
            real = c.rpc

            async def rpc(method, **params):
                res = await real(method, **params)
                if method == "session.list":
                    for r in res.get("sessions") or []:
                        if r["id"] == tid:
                            r["preview"] = "[omher split] is a tag I use"
                if method == "session.resume" and params.get("session_id") == tid:
                    res = {**res, "messages": [{"role": "user", "text": typed, "row_id": 1, "timestamp": 5.0}]}
                return res
            c.rpc = rpc
            env.bridge.conns["kami"].folders.pop(tid)  # as after a restart: only what Hermes and omher saved
            [row] = ok(await s.req("thread.list", bot="kami"))["threads"]
            self.assertEqual((row["split"], row["preview"]), (False, "[omher split] is a tag I use"))
            opened = ok(await s.req("thread.open", bot="kami", thread=tid))
            self.assertEqual([(m.get("kind"), m["text"]) for m in opened["messages"]], [(None, typed)])
            self.assertFalse(opened["split"])

    async def test_the_card_names_the_exact_main_chat_message_it_quotes(self):
        """The same request twice opens two threads; each card points at its own message, never the newest
        one with the same words, and that survives a restart through omher's own record."""
        async with ThreadEnv(HermesStore()) as env:
            s = await self.opened(env)
            c = env.clients["kami"]
            resumed_with_task(c)
            ask = "같은 요청을 다시 보냄"
            made = []
            for n, (blk, row) in enumerate(((A, 41), (B, 42))):
                iid = ok(await s.req("chat.send", bot="kami", text=ask))["input_id"]
                c.push("message.start")
                c.push("message.complete", {"text": block(blk), "status": "complete", "persisted_turn": {
                    "user_row_id": row, "user_row_ids": [row], "final_assistant_row_id": 90 + n}})
                await s.until(lambda ev, n=n: sum(e["event"] == "thread.split" for e in ev) == n + 1
                              and sum(e["event"] == "turn.end" for e in ev) == n + 1)
                made.append((iid, str(row), [e for e in s.events if e["event"] == "thread.split"][-1]["thread"]))
            for iid, row, tid in made:
                task = ok(await s.req("thread.open", bot="kami", thread=tid))["messages"][0]
                self.assertEqual(task.get("kind"), "split_task")
                self.assertEqual((task["split_task"].get("asked_id"), task["split_task"].get("asked_input")), (row, iid))
            # a restarted bridge knows the threads only from Hermes and omher's record
            for _ in range(50):
                rec = {r["stored"]: r for r in ob.read_split_threads(env.bridge.omher_home)}
                if all(rec.get(tid, {}).get("asked_row") == row for _, row, tid in made):
                    break
                await asyncio.sleep(0.02)
            conn = env.bridge.conns["kami"]
            for _, _, tid in made:
                conn.folders.pop(tid)
            conn.split_threads.clear()
            conn.threads.clear()
            listed = ok(await s.req("thread.list", bot="kami"))["threads"]
            self.assertEqual({t["split"] for t in listed}, {True})
            for iid, row, tid in made:
                task = ok(await s.req("thread.open", bot="kami", thread=tid))["messages"][0]
                want = A["task"] if row == "41" else B["task"]
                self.assertEqual(task["split_task"], {"task": want, "asked": ask, "asked_id": row, "asked_input": iid,
                                                      "parent": test_bridge.MAIN_STORED})


class WhoseTurn(BridgeCase):
    """Which main-chat turn is the person's: a `/` command or a /goal's first turn is, a background turn Hermes admitted
    before the person's send is not, any certain steer is, and nothing carries across a dropped connection."""

    async def opened(self, env):
        s = await self.open(env)
        ok(await s.req("chat.open", bot="kami"))
        return s

    async def answer(self, s, c, aid=None, mid=71, blk=A):
        n = len([e for e in s.events if e["event"] == "turn.end"])
        c.push("message.start", {}, **({"admission_id": aid} if aid else {}))
        c.push("message.complete", {"text": f"나눌게요.\n\n{block(blk)}", "status": "complete",
                                    "persisted_turn": {"final_assistant_row_id": mid}})
        await s.until(lambda ev: any(e["event"] in ("thread.split", "thread.split_failed") for e in ev)
                      and sum(e["event"] == "turn.end" for e in ev) > n)
        await asyncio.sleep(0.05)
        out = [(e["event"], e.get("stage")) for e in s.events if e["event"].startswith("thread.split")]
        s.events.clear()
        return out

    async def test_a_skill_command_send_is_the_persons_turn_with_no_quote(self):
        async with ThreadEnv(HermesStore()) as env:
            s = await self.opened(env)
            c = env.clients["kami"]
            ok(await s.req("chat.send", bot="kami", text="/plan 이 두 일을 나눠서 해 줘"))
            self.assertEqual(await self.answer(s, c), [("thread.split", None)])
            self.assertEqual([x["text"] for x in to_threads(c)], [ob.split_task_text(A["task"], "")])

    async def test_a_goals_first_turn_is_the_persons(self):
        async with ThreadEnv(HermesStore(), answers={"slash.exec": test_bridge.GOAL_SET}) as env:
            s = await self.opened(env)
            c = env.clients["kami"]
            ok(await s.req("chat.send", bot="kami", text="/goal search spacex"))
            await s.until(lambda ev: any(e["event"] == "turn.end" for e in ev))  # the Goal-set note
            s.events.clear()
            self.assertEqual(await self.answer(s, c), [("thread.split", None)])

    async def test_a_background_turn_admitted_first_never_takes_the_persons_send(self):
        async with ThreadEnv(HermesStore(), answers={"prompt.submit": {"status": "queued", "admission_id": "adm-p",
                                                                       "execution_generation": 4}}) as env:
            s = await self.opened(env)
            c = env.clients["kami"]
            ok(await s.req("chat.send", bot="kami", text="나눠서 해 줘"))  # sent while the bridge saw no turn
            self.assertEqual(await self.answer(s, c, aid="bg-1", mid=81), [("thread.split_failed", "unasked")])
            self.assertEqual(to_threads(c), [])
            self.assertEqual(await self.answer(s, c, aid="adm-p", mid=82), [("thread.split", None)])
            split = [x["text"] for x in to_threads(c)]
            self.assertEqual(split, [ob.split_task_text(A["task"], "나눠서 해 줘")])

    async def test_a_start_that_beats_the_submit_answer_gets_the_send_once_hermes_names_it(self):
        async with ThreadEnv(HermesStore()) as env:
            s = await self.opened(env)
            c = env.clients["kami"]
            real = c.rpc

            async def rpc(method, **params):
                if method == "prompt.submit":  # the turn's start reaches the bridge before the submit answer
                    c.push("message.start", {}, admission_id="adm-p")
                    await s.until(lambda ev: any(e["event"] == "turn.start" for e in ev))
                    return {"status": "started", "admission_id": "adm-p", "execution_generation": 4}
                return await real(method, **params)
            c.rpc = rpc
            ok(await s.req("chat.send", bot="kami", text="나눠서 해 줘"))
            c.push("message.complete", {"text": block(A), "status": "complete"})
            await s.until(lambda ev: any(e["event"] == "thread.split" for e in ev))

    async def test_any_certain_steer_makes_the_turn_the_persons_and_an_uncertain_one_does_not(self):
        for answer, want in (({"status": "queued", "execution_generation": 4}, "thread.split"),
                             ({}, "thread.split_failed")):
            with self.subTest(answer=answer):
                async with ThreadEnv(HermesStore()) as env:
                    s = await self.opened(env)
                    c = env.clients["kami"]
                    c.answers["session.steer"] = answer
                    c.push("message.start", {}, admission_id="cron-1")
                    stream(c, "오늘 브리핑이에요.")
                    await s.until(lambda ev: any(e["event"] == "turn.start" for e in ev))
                    ok(await s.req("chat.steer", bot="kami", text="B는 따로 해 줘"))
                    ok(await s.req("chat.steer", bot="kami", text="스레드로 옮겨 줘"))
                    c.push("tool.start", {"tool_id": "t1", "name": "terminal", "context": "ls"})
                    c.push("tool.complete", {"tool_id": "t1", "name": "terminal", "result": "{}"})
                    stream(c, f"옮길게요.\n\n{block(B)}", segment=1)
                    c.push("message.complete", {"text": None, "status": "complete"})
                    await s.until(lambda ev: any(e["event"] in ("thread.split", "thread.split_failed") for e in ev)
                                  and any(e["event"] == "turn.end" for e in ev))
                    got = [e for e in s.events if e["event"].startswith("thread.split")]
                    self.assertEqual([e["event"] for e in got], [want])
                    if want == "thread.split":
                        self.assertIsNone(got[0].get("asked"))  # two steers at once: no words quoted

    async def test_a_dropped_connection_forgets_whose_turn_ran(self):
        async with ThreadEnv(HermesStore()) as env:
            s = await self.opened(env)
            c = env.clients["kami"]
            await said(s)
            c.push("message.start", {}, admission_id="adm1")
            await s.until(lambda ev: any(e["event"] == "turn.start" for e in ev))
            await said(s, "다음 것도")  # a send still waiting for its turn
            conn = env.bridge.conns["kami"]
            self.assertTrue(conn.split_mine)
            await env.bridge._drop(conn, emit=False)
            self.assertEqual((conn.split_turn, conn.split_asked, conn.split_sends, conn.split_mine),
                             ([], None, [], False))
            s.events.clear()
            # the answer of a turn whose start the bridge missed after the drop opens nothing
            env.bridge._split_answer(conn, "77", [A], None)
            await s.until(lambda ev: any(e["event"] == "thread.split_failed" for e in ev))
            self.assertEqual([e["stage"] for e in s.events if e["event"] == "thread.split_failed"], ["unasked"])

    async def test_a_block_refused_as_unasked_opens_when_the_person_steers_later_that_turn(self):
        async with ThreadEnv(HermesStore()) as env:
            s = await self.opened(env)
            c = env.clients["kami"]
            c.answers["session.steer"] = {"status": "queued", "execution_generation": 4}
            c.push("message.start", {}, admission_id="cron-1")
            stream(c, f"브리핑이에요.\n\n{block(A)}")
            c.push("tool.start", {"tool_id": "t1", "name": "terminal", "context": "ls"})  # that answer ends
            await s.until(lambda ev: any(e["event"] == "thread.split_failed" for e in ev))
            ok(await s.req("chat.steer", bot="kami", text="그건 스레드로 열어 줘"))
            c.push("tool.complete", {"tool_id": "t1", "name": "terminal", "result": "{}"})
            stream(c, f"열게요.\n\n{block(A)}", segment=1)
            c.push("message.complete", {"text": None, "status": "complete"})
            await s.until(lambda ev: any(e["event"] == "thread.split" for e in ev)
                          and any(e["event"] == "turn.end" for e in ev))
            self.assertEqual([(e["event"], e.get("stage")) for e in s.events if e["event"].startswith("thread.split")],
                             [("thread.split_failed", "unasked"), ("thread.split", None)])

    async def test_a_queued_send_on_a_gateway_that_names_no_admission_is_the_next_unnamed_turns(self):
        async with ThreadEnv(HermesStore(), answers={"prompt.submit": {"status": "queued"}}) as env:
            s = await self.opened(env)
            c = env.clients["kami"]
            c.push("message.start")  # an automation's turn runs
            await s.until(lambda ev: any(e["event"] == "turn.start" for e in ev))
            ok(await s.req("chat.send", bot="kami", text="나눠서 해 줘", queued=True))
            c.push("message.complete", {"text": "브리핑 끝.", "status": "complete"})
            await s.until(lambda ev: any(e["event"] == "turn.end" for e in ev))
            s.events.clear()
            self.assertEqual(await self.answer(s, c), [("thread.split", None)])
            # a later turn naming an admission no send has stays nobody's
            self.assertEqual(await self.answer(s, c, aid="cron-2", mid=72, blk=B), [("thread.split_failed", "unasked")])


class ThreadModeOff(BridgeCase):
    async def opened(self, env: ThreadEnv):
        s = await self.open(env)
        ok(await s.req("chat.open", bot="kami"))
        ok(await s.req("thread.list", bot="kami"))
        return s

    async def test_fresh_session_with_auto_thread_false_omits_hint_and_blocks_split_and_route(self):
        store = HermesStore()
        async with ThreadEnv(store) as env:
            s = await self.opened(env)
            c = env.clients["kami"]
            ok(await s.req("chat.send", bot="kami", text="메인에서만 해줘", auto_thread=False))
            submits = [x for x in c.find("prompt.submit") if x["session_id"] == test_bridge.MAIN_RUNTIME]
            self.assertEqual(submits[-1]["text"], "메인에서만 해줘")
            self.assertNotIn(ob.THREAD_HINT_HEAD, submits[-1]["text"])
            # even if the model hallucinates omher-thread / route blocks, nothing opens and no route/failure emits
            c.push("message.start")
            c.push("message.complete", {"id": "71", "text": f"처리할게요.\n\n{block(A)}", "status": "complete"})
            await s.until(lambda ev: any(e["event"] == "turn.end" for e in ev))
            self.assertEqual(to_threads(c), [])
            self.assertEqual([e["event"] for e in s.events if e["event"].startswith("thread.")], [])

    async def test_on_to_off_sends_off_note_once_then_none_and_re_enables_on_toggle(self):
        store = HermesStore()
        async with ThreadEnv(store) as env:
            s = await self.opened(env)
            c = env.clients["kami"]
            # Turn 1: Thread mode ON (default) -> appends full open-threads note
            ok(await s.req("chat.send", bot="kami", text="첫 요청"))
            submits = [x for x in c.find("prompt.submit") if x["session_id"] == test_bridge.MAIN_RUNTIME]
            self.assertIn(ob.THREAD_HINT_SPLIT, submits[-1]["text"])
            c.push("message.start")
            c.push("message.complete", {"id": "1", "text": "네", "status": "complete"})
            await s.until(lambda ev: any(e["event"] == "turn.end" for e in ev))
            s.events.clear()
            # Turn 2: switched OFF -> sends THREAD_HINT_OFF once and blocks split blocks
            ok(await s.req("chat.send", bot="kami", text="둘째 요청", auto_thread=False))
            submits = [x for x in c.find("prompt.submit") if x["session_id"] == test_bridge.MAIN_RUNTIME]
            self.assertTrue(submits[-1]["text"].endswith(ob.THREAD_HINT_OFF))
            c.push("message.start")
            c.push("message.complete", {"id": "2", "text": f"볼게요.\n\n{block(A)}", "status": "complete"})
            await s.until(lambda ev: any(e["event"] == "turn.end" for e in ev))
            self.assertEqual(to_threads(c), [])
            self.assertEqual([e["event"] for e in s.events if e["event"].startswith("thread.")], [])
            s.events.clear()
            # Turn 3: still OFF -> omits note completely (0 extra hint tokens)
            ok(await s.req("chat.send", bot="kami", text="셋째 요청", auto_thread=False))
            submits = [x for x in c.find("prompt.submit") if x["session_id"] == test_bridge.MAIN_RUNTIME]
            self.assertEqual(submits[-1]["text"], "셋째 요청")
            c.push("message.start")
            c.push("message.complete", {"id": "3", "text": "완료", "status": "complete"})
            await s.until(lambda ev: any(e["event"] == "turn.end" for e in ev))
            s.events.clear()
            # Turn 4: switched back ON -> sends full open-threads note again and allows split blocks
            ok(await s.req("chat.send", bot="kami", text="넷째 요청", auto_thread=True))
            submits = [x for x in c.find("prompt.submit") if x["session_id"] == test_bridge.MAIN_RUNTIME]
            self.assertIn(ob.THREAD_HINT_SPLIT, submits[-1]["text"])
            c.push("message.start")
            c.push("message.complete", {"id": "4", "text": f"나눌게요.\n\n{block(A)}", "status": "complete"})
            await s.until(lambda ev: any(e["event"] == "thread.split" for e in ev)
                          and any(e["event"] == "turn.end" for e in ev))
            self.assertEqual(len(to_threads(c)), 1)

    async def test_reopened_chat_with_prior_split_hint_sends_off_note_once(self):
        prior = f"이전 요청\n\n{ob.thread_hint([])}"
        store = HermesStore()
        async with ThreadEnv(store, answers={
            "session.resume": {"session_id": test_bridge.MAIN_RUNTIME, "stored_session_id": ob_main(),
                               "running": False, "messages": [{"role": "user", "text": prior, "row_id": 1}]},
        }) as env:
            s = await self.opened(env)
            c = env.clients["kami"]
            ok(await s.req("chat.send", bot="kami", text="이제 스레드 껐어", auto_thread=False))
            submits = [x for x in c.find("prompt.submit") if x["session_id"] == test_bridge.MAIN_RUNTIME]
            self.assertTrue(submits[-1]["text"].endswith(ob.THREAD_HINT_OFF))
            ok(await s.req("chat.send", bot="kami", text="다음 질문", auto_thread=False))
            submits = [x for x in c.find("prompt.submit") if x["session_id"] == test_bridge.MAIN_RUNTIME]
            self.assertEqual(submits[-1]["text"], "다음 질문")

    async def test_steer_with_auto_thread_false_blocks_split_and_earlier_route_for_rest_of_turn(self):
        async with ThreadEnv(HermesStore()) as env:
            s = await self.opened(env)
            c = env.clients["kami"]
            tid = ok(await s.req("thread.create", bot="kami", title="Alpha"))["thread"]
            s.events.clear()
            c.answers["session.steer"] = {"status": "queued", "execution_generation": 4}
            await said(s, "시작해")
            c.push("message.start", {}, admission_id="a-steer")
            # Earlier interim block captures a route before the person switches Thread mode OFF and steers
            route_block = f'```omher-thread-route {{"thread": "{tid}", "text": "계속해"}}\n```'
            c.push("message.interim", {"text": f"먼저 라우팅할게요.\n\n{route_block}", "already_streamed": False})
            c.push("tool.start", {"tool_id": "t1", "name": "terminal", "context": "ls"})
            ok(await s.req("chat.steer", bot="kami", text="메인에서 그냥 끝내줘", auto_thread=False))
            c.push("tool.complete", {"tool_id": "t1", "name": "terminal", "result": "{}"})
            c.push("message.complete", {"id": "90", "text": f"볼게요.\n\n{block(A)}", "status": "complete"})
            await s.until(lambda ev: any(e["event"] == "turn.end" for e in ev))
            self.assertEqual(to_threads(c), [])
            self.assertEqual([e["event"] for e in s.events if e["event"].startswith("thread.")], [])

    async def test_restart_emits_thread_hint_off_even_before_thread_list(self):
        prior = f"이전 질문\n\n{ob.thread_hint([])}"
        resume = {
            "session_id": test_bridge.MAIN_RUNTIME,
            "stored_session_id": ob_main(),
            "running": False,
            "messages": [{"role": "user", "text": prior, "row_id": 1, "timestamp": 1.0}],
            "info": {"model": "claude-opus-5-5", "provider": "claude-proxy", "reasoning_effort": "high"},
            "revision": 7,
            "execution_generation": 3,
            "prompts": [],
        }
        async with ThreadEnv(HermesStore(), answers={"session.resume": resume}) as env:
            s = await self.open(env)
            ok(await s.req("chat.open", bot="kami"))
            c = env.clients["kami"]
            # Deliberately do NOT call thread.list first (simulates resync() where chat.open finishes before thread.list)
            ok(await s.req("chat.send", bot="kami", text="이제 메인에서 답해줘", auto_thread=False))
            submits = [x for x in c.find("prompt.submit") if x["session_id"] == test_bridge.MAIN_RUNTIME]
            self.assertTrue(submits[-1]["text"].endswith(ob.THREAD_HINT_OFF))
            # Second message omits THREAD_HINT_OFF cleanly
            ok(await s.req("chat.send", bot="kami", text="다음 질문", auto_thread=False))
            submits = [x for x in c.find("prompt.submit") if x["session_id"] == test_bridge.MAIN_RUNTIME]
            self.assertEqual(submits[-1]["text"], "다음 질문")

    async def test_reset_and_undo_reconcile_hint_saw_split_and_confirm_reply_skips_hint_off(self):
        # 1) After canonical /new reset, turning Thread mode OFF on a fresh empty session sends NO THREAD_HINT_OFF
        async with ThreadEnv(HermesStore()) as env:
            s = await self.opened(env)
            c = env.clients["kami"]
            ok(await s.req("thread.list", bot="kami"))
            ok(await s.req("chat.send", bot="kami", text="첫 질문"))
            self.assertTrue(env.bridge.conns["kami"].hint_saw_split)
            ok(await s.req("chat.send", bot="kami", text="/new"))
            self.assertFalse(env.bridge.conns["kami"].hint_saw_split)
            ok(await s.req("chat.send", bot="kami", text="새 세션 질문", auto_thread=False))
            submits = [x for x in c.find("prompt.submit") if x["session_id"] == test_bridge.MAIN_RUNTIME]
            self.assertEqual(submits[-1]["text"], "새 세션 질문")

        # 2) Bare slash-confirm replies never receive THREAD_HINT_OFF; the next normal message still does
        async with ThreadEnv(HermesStore()) as env:
            s = await self.opened(env)
            c = env.clients["kami"]
            ok(await s.req("thread.list", bot="kami"))
            ok(await s.req("chat.send", bot="kami", text="첫 질문"))
            ok(await s.req("chat.send", bot="kami", text="always", auto_thread=False))
            submits = [x for x in c.find("prompt.submit") if x["session_id"] == test_bridge.MAIN_RUNTIME]
            self.assertEqual(submits[-1]["text"], "always")
            ok(await s.req("chat.send", bot="kami", text="이제 메인으로", auto_thread=False))
            submits = [x for x in c.find("prompt.submit") if x["session_id"] == test_bridge.MAIN_RUNTIME]
            self.assertTrue(submits[-1]["text"].endswith(ob.THREAD_HINT_OFF))

        # 3) /undo rewinding a THREAD_HINT_OFF turn restores hint_saw_split=True from Turn 1 so Turn 3 re-emits THREAD_HINT_OFF
        turn1 = f"첫 질문\n\n{ob.thread_hint([])}"
        turn2 = f"끄고 질문\n\n{ob.THREAD_HINT_OFF}"
        answers = {
            "session.resume": {
                "session_id": test_bridge.MAIN_RUNTIME,
                "stored_session_id": ob_main(),
                "running": False,
                "messages": [
                    {"role": "user", "text": turn1, "row_id": 10, "timestamp": 1.0},
                    {"role": "assistant", "text": "답 1", "row_id": 11, "timestamp": 2.0},
                    {"role": "user", "text": turn2, "row_id": 12, "timestamp": 3.0},
                    {"role": "assistant", "text": "답 2", "row_id": 13, "timestamp": 4.0},
                ],
                "info": {"model": "claude-opus-5-5", "provider": "claude-proxy", "reasoning_effort": "high"},
                "revision": 7,
                "execution_generation": 3,
                "prompts": [],
            },
            "session.mutate": {
                "session_id": test_bridge.MAIN_RUNTIME,
                "operation": "rewind",
                "revision": 8,
                "execution_generation": 4,
                "rewound_count": 2,
            },
        }
        async with ThreadEnv(HermesStore(), answers=answers) as env:
            s = await self.opened(env)
            c = env.clients["kami"]
            self.assertFalse(env.bridge.conns["kami"].hint_saw_split)
            ok(await s.req("chat.send", bot="kami", text="/undo"))
            self.assertTrue(env.bridge.conns["kami"].hint_saw_split)
            ok(await s.req("chat.send", bot="kami", text="다시 메인으로", auto_thread=False))
            submits = [x for x in c.find("prompt.submit") if x["session_id"] == test_bridge.MAIN_RUNTIME]
            self.assertTrue(submits[-1]["text"].endswith(ob.THREAD_HINT_OFF))

    async def test_non_boolean_auto_thread_is_refused(self):
        async with ThreadEnv(HermesStore()) as env:
            s = await self.opened(env)
            r1 = await s.req("chat.send", bot="kami", text="hi", auto_thread="no")
            self.assertFalse(r1.get("ok"))
            self.assertEqual(r1["error"]["code"], "bad_request")
            r2 = await s.req("chat.steer", bot="kami", text="hi", auto_thread=0)
            self.assertFalse(r2.get("ok"))
            self.assertEqual(r2["error"]["code"], "bad_request")


class NoteStates(BridgeCase):
    """The threads note says what each open thread does (waiting for the user, finished, failed, running), and goes out
    in full again once one of them ended, asked the person something or got its answer (#4111)."""

    ASK = {"prompt_id": "ap1", "command": "rm old-backup", "description": "Delete"}

    async def running(self, env, count=1):
        """``count`` threads "Task 1".. (1 the oldest), each in its first turn; the session, the client and their ids."""
        s = await self.open(env)
        ok(await s.req("chat.open", bot="kami"))
        ok(await s.req("thread.list", bot="kami"))
        c, tids = env.clients["kami"], []
        for n in range(1, count + 1):
            tids.append(ok(await s.req("thread.create", bot="kami", title=f"Task {n}"))["thread"])
            env.bridge.conns["kami"].folders[tids[-1]].started = float(n)  # no tie on a coarse clock
            ok(await s.req("chat.send", bot="kami", session=tids[-1], text="go"))
            c.push("message.start", sid=f"rt-{tids[-1]}")
        await s.until(lambda ev: sum(e["event"] == "turn.start" for e in ev) == count)
        return s, c, tids

    async def note(self, s, c) -> str:
        """The note the person's next main-chat message carries."""
        ok(await s.req("chat.send", bot="kami", text="What's new?"))
        return self.main(c)[-1].split("\n\n", 1)[1]

    @staticmethod
    def main(c) -> list[str]:
        return [x["text"] for x in c.find("prompt.submit") if x["session_id"] == test_bridge.MAIN_RUNTIME]

    @staticmethod
    def rows(note: str) -> list[str]:
        """Its thread rows, without the ids."""
        return [ln.split(" ", 1)[1] for ln in note.splitlines() if ln.startswith("stored-th-")]

    @staticmethod
    async def end(s, c, tid, text="All tests pass.", typ="message.complete", **payload):
        def ends(ev):
            return sum(e["event"] == "turn.end" and e.get("session") == tid for e in ev)
        n = ends(s.events)
        c.push(typ, {"text": text, "status": "complete", **payload}, sid=f"rt-{tid}")
        await s.until(lambda ev: ends(ev) > n)

    async def test_the_only_thread_finishing_renews_the_note_once(self):
        async with ThreadEnv(HermesStore()) as env:
            s, c, [tid] = await self.running(env)
            self.assertEqual(self.rows(await self.note(s, c)), ['"Task 1" [running]'])
            await self.end(s, c, tid)
            self.assertEqual(len(self.main(c)), 1)  # the thread itself sent nothing into the main chat
            self.assertEqual(self.rows(await self.note(s, c)), ['"Task 1" — All tests pass. [finished]'])
            self.assertEqual(await self.note(s, c), ob.THREAD_HINT_SHORT)

    async def test_the_newest_of_three_finishing_renews_the_note(self):
        async with ThreadEnv(HermesStore()) as env:
            s, c, tids = await self.running(env, 3)
            await self.note(s, c)
            await self.end(s, c, tids[2])
            self.assertEqual(self.rows(await self.note(s, c)),
                             ['"Task 3" — All tests pass. [finished]', '"Task 2" [running]', '"Task 1" [running]'])

    async def test_a_turn_that_ended_in_an_error_or_was_stopped_is_failed(self):
        for typ, payload in (("message.complete", {"text": "", "status": "error", "error": "overloaded"}),
                             ("message.complete", {"text": "", "status": "interrupted"}),
                             ("error", {"message": "provider down"})):
            with self.subTest(typ=typ, **payload):
                async with ThreadEnv(HermesStore()) as env:
                    s, c, [tid] = await self.running(env)
                    await self.note(s, c)
                    c.push(typ, payload, sid=f"rt-{tid}")
                    await s.until(lambda ev: any(e["event"] == "turn.end" for e in ev))
                    self.assertEqual(self.rows(await self.note(s, c)), ['"Task 1" [failed]'])

    async def test_an_approval_and_a_batch_question_wait_for_the_user(self):
        for kind in ("approval.request", "clarify.request"):
            with self.subTest(kind):
                async with ThreadEnv(HermesStore()) as env:
                    s, c, [tid] = await self.running(env)
                    await self.note(s, c)
                    if kind == "approval.request":
                        c.push(kind, self.ASK, sid=f"rt-{tid}")
                    else:
                        c.events.put_nowait({"jsonrpc": "2.0", "id": "srq-1", "method": "clarify", "params": {
                            "session_id": f"rt-{tid}", "questions": [{"qid": "q1", "question": "Which branch?"},
                                                                     {"qid": "q2", "question": "Which tag?"}]}})
                    await s.until(lambda ev, kind=kind: any(e["event"] == kind for e in ev))
                    self.assertEqual(self.rows(await self.note(s, c)), ['"Task 1" [waiting for the user]'])

    async def test_an_answered_prompt_and_the_next_one_each_renew_the_note(self):
        async with ThreadEnv(HermesStore()) as env:
            s, c, [tid] = await self.running(env)

            async def ask(pid):
                c.push("approval.request", {**self.ASK, "prompt_id": pid}, sid=f"rt-{tid}")
                await s.until(lambda ev: any(e.get("request_id") == pid for e in ev))

            async def answered(pid):
                c.push("approval.settled", {"prompt_id": pid}, sid=f"rt-{tid}")
                await s.until(lambda ev: any(e["event"] == "prompt.expired" and e["request_id"] == pid for e in ev))
            await ask("ap1")
            await self.note(s, c)
            await answered("ap1")
            self.assertEqual(self.rows(await self.note(s, c)), ['"Task 1" [running]'])
            await ask("ap2")
            await self.note(s, c)
            await answered("ap2")
            await ask("ap3")  # waits again, for something else
            self.assertEqual(self.rows(await self.note(s, c)), ['"Task 1" [waiting for the user]'])

    async def test_a_second_finish_of_the_same_thread_is_told_too(self):
        async with ThreadEnv(HermesStore()) as env:
            s, c, [tid] = await self.running(env)
            await self.end(s, c, tid)
            first = await self.note(s, c)
            c.push("message.start", sid=f"rt-{tid}")
            await self.end(s, c, tid)
            self.assertEqual(await self.note(s, c), first)  # the same words, in full again

    async def test_threads_that_only_run_on_or_change_places_keep_the_short_note(self):
        async with ThreadEnv(HermesStore()) as env:
            s, c, tids = await self.running(env, 3)
            conn = env.bridge.conns["kami"]
            await self.note(s, c)
            c.push("tool.start", {"tool_id": "t1", "name": "terminal", "context": "ls"}, sid=f"rt-{tids[0]}")
            await s.until(lambda ev: any(e["event"] == "tool.start" for e in ev))
            ok(await s.req("thread.list", bot="kami"))
            conn.threads[tids[0]]["last_active"] = 9e9
            self.assertEqual([r["thread"] for r in env.bridge._hint_rows(conn)], [tids[0], tids[2], tids[1]])
            self.assertEqual(await self.note(s, c), ob.THREAD_HINT_SHORT)

    async def test_the_order_of_ten_threads_and_how_many_are_left_out(self):
        async with ThreadEnv(HermesStore()) as env:
            s, c, tids = await self.running(env, 10)
            await self.end(s, c, tids[8], "Told already.")
            await self.note(s, c)
            await self.end(s, c, tids[4])
            c.push("approval.request", self.ASK, sid=f"rt-{tids[0]}")
            await s.until(lambda ev: any(e["event"] == "approval.request" for e in ev))
            note = await self.note(s, c)
            self.assertEqual(self.rows(note), [
                '"Task 1" [waiting for the user]', '"Task 5" — All tests pass. [finished]',
                *(f'"Task {n}" [running]' for n in (10, 8, 7, 6, 4, 3))])
            self.assertIn("\n(2 more not listed)\n", note)  # Task 2, and Task 9 whose end the last note told

    async def test_a_refused_send_told_nothing(self):
        async with ThreadEnv(HermesStore()) as env:
            s, c, tids = await self.running(env, 2)
            await self.note(s, c)
            await self.end(s, c, tids[0])
            c.answers["prompt.submit"] = test_bridge.GatewayRPCError("request_failed")
            self.assertFalse((await s.req("chat.send", bot="kami", text="What's new?"))["ok"])
            del c.answers["prompt.submit"]
            ended, runs = '"Task 1" — All tests pass. [finished]', '"Task 2" [running]'
            self.assertEqual(self.rows(await self.note(s, c)), [ended, runs])  # still news: before the running one
            ok(await s.req("chat.send", bot="kami", text="/usage"))  # the next note is a full one
            self.assertEqual(self.rows(await self.note(s, c)), [runs, ended])  # told by now

    async def test_a_thread_whose_last_turn_the_bridge_did_not_see_end_has_no_state(self):
        store = HermesStore()
        async with ThreadEnv(store) as env:
            s, c, [tid] = await self.running(env)
            await self.end(s, c, tid)
            c.push("message.start", sid=f"rt-{tid}")
            await s.until(lambda ev: sum(e["event"] == "turn.start" for e in ev) == 2)
            ok(await s.req("thread.open", bot="kami", thread=tid))  # Hermes: runs no more, and not how it ended
            self.assertEqual(self.rows(await self.note(s, c)), ['"Task 1" — All tests pass.'])
        async with ThreadEnv(store) as env:  # a restarted bridge
            s = await self.open(env)
            ok(await s.req("chat.open", bot="kami"))
            ok(await s.req("thread.list", bot="kami"))
            c = env.clients["kami"]
            self.assertEqual(self.rows(await self.note(s, c)), ['"Task 1"'])
            ok(await s.req("thread.open", bot="kami", thread=tid))
            self.assertEqual(await self.note(s, c), ob.THREAD_HINT_SHORT)

    COMMENTARY = (("message.delta", {"text": "Let me look."}),
                  ("tool.start", {"tool_id": "t1", "name": "terminal", "context": "ls"}),
                  ("tool.complete", {"tool_id": "t1", "name": "terminal", "result": "{}"}))

    async def second_turn(self, env, *frames, start=None, **end) -> str:
        """The row of a thread whose first turn said "First answer." and whose second one sent ``frames``."""
        s, c, [tid] = await self.running(env)
        await self.end(s, c, tid, "First answer.")
        ok(await s.req("thread.list", bot="kami"))
        env.bridge.conns["kami"].threads[tid]["preview"] = "go"  # Hermes' preview: the person's first words
        c.push("message.start", start, sid=f"rt-{tid}")
        for typ, payload in frames:
            c.push(typ, payload, sid=f"rt-{tid}")
        await self.end(s, c, tid, **end)
        [row] = self.rows(await self.note(s, c))
        return row

    async def test_a_streamed_turn_completed_with_null_text_shows_its_own_last_line(self):
        async with ThreadEnv(HermesStore()) as env:
            answer = [("message.delta", {"text": x}) for x in ("Fixed the lo", "gin page.\n\nAll 12 te", "sts pass.\n")]
            self.assertEqual(await self.second_turn(env, *self.COMMENTARY, *answer, text=None),
                             '"Task 1" — All 12 tests pass. [finished]')

    async def test_a_turn_that_ended_without_text_shows_no_earlier_line(self):
        for frames, end, state in (((), {"text": None}, "finished"),
                                   (self.COMMENTARY, {"text": None}, "finished"),
                                   ((), {"text": "", "status": "error", "error": "overloaded"}, "failed"),
                                   ((), {"text": None, "status": "interrupted"}, "failed"),
                                   ((), {"typ": "error", "message": "provider down"}, "failed")):
            with self.subTest(frames=len(frames), end=end):
                async with ThreadEnv(HermesStore()) as env:
                    self.assertEqual(await self.second_turn(env, *frames, **end), f'"Task 1" [{state}]')

    async def test_a_quiet_turn_keeps_the_line_the_thread_had(self):
        async with ThreadEnv(HermesStore()) as env:
            self.assertEqual(await self.second_turn(env, start={"display_kind": "process_complete"}, text=""),
                             '"Task 1" — First answer. [finished]')

    async def test_a_background_process_keeps_an_ended_turn_running(self):
        with mock.patch.object(ob, "BG_WATCH_POLL", 0.02):
            async with ThreadEnv(HermesStore()) as env:
                s, c, [tid] = await self.running(env)
                c.answers["process.list"] = {"processes": [{"session_id": "p1", "status": "running",
                                                            "notify_on_complete": True}]}
                await self.end(s, c, tid, "Waiting for CI.")
                self.assertEqual(self.rows(await self.note(s, c)), ['"Task 1" — Waiting for CI. [running]'])
                c.answers["process.list"] = {"processes": []}
                await s.until(lambda ev: any(e["event"] == "chat.bg" and e.get("session") == tid for e in ev))
                self.assertEqual(self.rows(await self.note(s, c)), ['"Task 1" — Waiting for CI. [finished]'])

    def test_ten_long_threads_stay_under_the_limit_with_states_and_rules(self):
        states = ("waiting for the user", "finished", "failed", "running")
        rows = [{"thread": f"20261222_2{n:05d}_abcdef01", "title": "A long thread title " * 6, "last": "Its last line. " * 30,
                 "state": states[min(n, 3)]} for n in range(10)]
        note = ob.thread_hint(rows)
        self.assertLess(len(note), ob.THREAD_HINT_MAX)
        self.assertTrue(note.endswith(f"\n{ob.THREAD_HINT_SPLIT}\n{ob.THREAD_HINT_ROUTE}"))
        listed = [ln for ln in note.splitlines() if ln.startswith("20261222_")]
        self.assertGreaterEqual(len(listed), 3)
        for r, ln in zip(rows, listed):
            self.assertTrue(ln.startswith(r["thread"]) and ln.endswith(f"[{r['state']}]"), ln)
        self.assertIn(f"\n({10 - len(listed)} more not listed)\n", note)

    def test_new_and_already_saved_notes_are_stripped(self):
        rows = [{"thread": f"th-{n}", "title": f"Task {n}", "last": "Done.", "state": "finished"} for n in range(10)]
        # the notes of earlier versions, word for word as main chats hold them
        split = ("If this request has several independent parts or is long work, reply with one fenced block per part, "
                 "written on one line as ```omher-thread {\"title\": \"...\", \"task\": \"...\"}``` (max 3) and a one-line "
                 "note, then end your turn with no tool call; omher opens a thread for each. Answer simple questions "
                 "directly, with no block.")
        route = ("If this message continues an open thread, reply only ```omher-thread-route {\"thread\": \"<id>\"}```, "
                 "written on one line, and one sentence; omher asks the user before moving it.")
        short = ("[omher] Open threads: as in the last note. Same rules: ```omher-thread {\"title\": \"...\", \"task\": "
                 "\"...\"}``` per independent part (max 3), ```omher-thread-route {\"thread\": \"<id>\"}``` for an open thread.")
        for name, note in (("new", ob.thread_hint(rows)), ("new none", ob.thread_hint([])),
                           ("new short", ob.THREAD_HINT_SHORT), ("old none", f"[omher] Open threads: none.\n{split}"),
                           ("old full", f"[omher] Open threads:\nth-1 \"Task 1\" — Done.\n{split}\n{route}"),
                           ("old short", short)):
            with self.subTest(name):
                body = f"What's new?\n\n{short}\nThat was a quote."
                history = [{"role": "user", "text": f"{body}\n\n{note}", "row_id": 1}]
                self.assertEqual(ob.chat_messages(history)[0]["text"], body)
                self.assertEqual(ob._thread_hint_state(history), "on")
                quote = f"Can you explain this? {note}"
                self.assertEqual(ob.split_thread_hint(quote), quote)
        self.assertIn('th-0 "Task 0" — Done. [finished]\n', ob.thread_hint(rows))


def ob_main() -> str:
    from test_bridge import MAIN_STORED
    return MAIN_STORED


class SpacesProjectsAndMove(BridgeCase):
    """#4112: `projects.list` (via Hermes `projects.tree`), optional `project` on `omher-thread`, and `thread.move`."""

    def test_explicit_project_in_full_and_short_split_hints(self):
        for kind, note in (("full", ob.thread_hint([])), ("short", ob.THREAD_HINT_SHORT)):
            with self.subTest(kind=kind):
                self.assertIn('"project":', note)
                self.assertIn("per independent part" if kind == "short" else "per part", note)
                self.assertIn("project: explicit target name only", note)
                self.assertIn("omit comparisons/quotes/paths", note)
                self.assertLess(len(note), ob.THREAD_HINT_MAX)

    def test_parser_accepts_optional_project_and_rejects_bad_project(self):
        good = {"title": "Weekly goals", "task": "Build the goal picker", "project": "Fitness App"}
        got, route, shown = ob.split_blocks(f"On it.\n\n{block(good)}")
        self.assertEqual(got, [good])
        self.assertIsNone(route)
        self.assertEqual(shown, "On it.")
        for bad in (
            {"title": "T", "task": "X", "project": ""},
            {"title": "T", "task": "X", "project": "bad\nline"},
            {"title": "T", "task": "X", "project": 123},
            {"title": "T", "task": "X", "project": "x" * 81},
            {"title": "T", "task": "X", "project": "Ok", "cwd": "/tmp"},
        ):
            with self.subTest(bad=bad):
                self.assertEqual(ob.split_blocks(block(bad))[0], [])

    async def test_projects_list_and_graceful_fallback_without_projects_rpc(self):
        async with ThreadEnv(HermesStore()) as env:
            s = await self.open(env)
            ok(await s.req("chat.open", bot="kami"))
            c = env.clients["kami"]
            fit_dir = env.home / "fitness-app"
            fit_dir.mkdir()
            c.answers["projects.tree"] = {
                "projects": [
                    {
                        "id": "prj-fit",
                        "label": "Fitness App",
                        "path": str(fit_dir),
                        "folders": [str(fit_dir)],
                        "isAuto": False,
                        "sessionIds": ["stored-th-1"],
                    },
                    {
                        "id": "__no_project__",
                        "label": "No project",
                        "isNoProject": True,
                        "sessionIds": ["stored-th-9"],
                    },
                ],
                "active_id": "prj-fit",
            }
            res = ok(await s.req("projects.list", bot="kami"))
            self.assertTrue(res["supported"])
            self.assertEqual([p["name"] for p in res["projects"]], ["Fitness App"])
            self.assertEqual(res["projects"][0]["path"], str(fit_dir))
            self.assertEqual(res["session_projects"], {"stored-th-1": "prj-fit"})

            # Older Hermes without `projects.tree` degrades cleanly to supported=False and empty list.
            c.answers.pop("projects.tree", None)
            c.lacks.add("projects.tree")
            fallback = ok(await s.req("projects.list", bot="kami"))
            self.assertEqual(fallback, {"supported": False, "projects": [], "session_projects": {}})

    async def test_split_block_with_project_starts_in_listed_folder_and_ignores_unknown(self):
        async with ThreadEnv(HermesStore()) as env:
            s = await self.open(env)
            ok(await s.req("chat.open", bot="kami"))
            c = env.clients["kami"]
            fit_dir = env.home / "fitness-app"
            other_dir = env.home / "secret-other"
            fit_dir.mkdir()
            other_dir.mkdir()
            c.answers["projects.tree"] = {
                "projects": [
                    {"id": "prj-fit", "label": "Fitness App", "path": str(fit_dir), "folders": [str(fit_dir)]},
                ],
            }
            await said(s, "Work on Fitness App and another task")
            answer = "\n\n".join([
                block({"title": "Goal picker", "task": "Build picker", "project": "Fitness App"}),
                block({"title": "Unknown proj", "task": "Run check", "project": "Not A Project"}),
                # Raw filesystem path in `project` must NEVER be treated as a cwd directly.
                block({"title": "Raw path", "task": "Try path", "project": str(other_dir)}),
            ])
            c.push("message.start")
            c.push("message.complete", {"text": answer, "status": "complete"})
            await s.until(lambda ev: sum(1 for e in ev if e["event"] == "thread.split") == 3)
            creates = [params for method, params in c.calls if method == "session.create"
                       and str(params.get("title", "")).startswith(ob.THREAD_PREFIX)]
            self.assertEqual(len(creates), 3)
            self.assertEqual(creates[0].get("cwd"), str(fit_dir))
            self.assertTrue(creates[0].get("cwd_explicit"))
            self.assertNotIn("cwd", creates[1])
            self.assertNotIn("cwd", creates[2])
            splits = [e for e in s.events if e["event"] == "thread.split"]
            self.assertEqual(splits[0].get("cwd"), str(fit_dir))

    async def test_split_never_picks_a_duplicate_path_or_other_profiles_project(self):
        async with ThreadEnv() as env:
            s = await self.open(env)
            for bot in ("default", "kami"):
                ok(await s.req("chat.open", bot=bot))
            folder = str(env.home)
            env.clients["default"].answers["projects.tree"] = {
                "projects": [{"id": "remote", "label": "Other", "path": folder}]}
            ok(await s.req("projects.list", bot="default"))
            c = env.clients["kami"]
            c.answers["projects.tree"] = {"projects": [
                {"id": "one", "label": "Atlas", "path": folder},
                {"id": "two", "label": "ATLAS", "path": str(env.home / "profiles")},
                {"id": "three", "label": "../Atlas", "path": folder},
            ]}
            await said(s, "Review the three reports")
            answer = "\n".join(block({"title": ref, "task": "Review", "project": ref})
                               for ref in ("Atlas", "../Atlas", "Other"))
            c.push("message.start")
            c.push("message.complete", {"text": answer, "status": "complete"})
            await s.until(lambda ev: sum(e["event"] == "thread.split" for e in ev) == 3)
            creates = [p for p in c.find("session.create") if p.get("title", "").startswith(ob.THREAD_PREFIX)]
            self.assertEqual([p.get("cwd") for p in creates], [None, None, None])

    async def test_split_without_projects_rpc_keeps_the_default(self):
        async with ThreadEnv() as env:
            s = await self.open(env)
            ok(await s.req("chat.open", bot="kami"))
            c = env.clients["kami"]
            c.lacks.add("projects.tree")
            await said(s, "Test Atlas")
            c.push("message.start")
            c.push("message.complete", {"text": block({"title": "Tests", "task": "Test", "project": "Atlas"}),
                                        "status": "complete"})
            await s.until(lambda ev: any(e["event"] == "thread.split" for e in ev))
            [create] = [p for p in c.find("session.create") if p.get("title", "").startswith(ob.THREAD_PREFIX)]
            self.assertNotIn("cwd", create)

    async def test_independent_targets_and_omission_survive_reconnect(self):
        store = HermesStore()
        async with ThreadEnv(store) as env:
            s = await self.open(env)
            ok(await s.req("chat.open", bot="kami"))
            c = env.clients["kami"]
            paths = {name: str(env.home / name) for name in ("Atlas", "Vale")}
            for path in paths.values():
                Path(path).mkdir()
            c.answers["projects.tree"] = {"projects": [
                {"id": name.lower(), "label": name, "path": path} for name, path in paths.items()]}
            await said(s, 'Test Atlas, build Vale, and explain the quote "Atlas vs Vale".')
            answer = "\n".join([block({"title": "Tests", "task": "Test Atlas", "project": "Atlas"}),
                                block({"title": "Build", "task": "Build Vale", "project": "Vale"}),
                                block({"title": "Quote", "task": "Explain Atlas vs Vale"})])
            c.push("message.start")
            c.push("message.complete", {"text": answer, "status": "complete"})
            await s.until(lambda ev: sum(e["event"] == "thread.split" for e in ev) == 3)
            creates = [p for p in c.find("session.create") if p.get("title", "").startswith(ob.THREAD_PREFIX)]
            self.assertEqual([p.get("cwd") for p in creates], [*paths.values(), None])
            # Simulate Hermes persisting the two explicit folders for session.list.
            ids = [e["thread"] for e in s.events if e["event"] == "thread.split"]
            for tid, create in zip(ids, creates):
                if "cwd" in create:
                    store.rows[tid]["cwd"] = create["cwd"]
        async with ThreadEnv(store) as reopened:
            s = await self.open(reopened)
            rows = ok(await s.req("thread.list", bot="kami"))["threads"]
            self.assertEqual({r["thread"]: r["cwd"] for r in rows}, dict(zip(ids, [*paths.values(), ""])))

    async def test_thread_move_is_a_workspace_mutation_and_refuses_unknown_sessions(self):
        async with ThreadEnv(HermesStore()) as env:
            s = await self.open(env)
            ok(await s.req("chat.open", bot="kami"))
            c = env.clients["kami"]
            target_dir = env.home / "shop-site"
            target_dir.mkdir()
            made = ok(await s.req("thread.create", bot="kami", title="Fix cart"))
            tid = made["thread"]
            moved = ok(await s.req("thread.move", bot="kami", thread=tid, cwd=str(target_dir)))
            self.assertEqual(moved["thread"], tid)
            self.assertEqual(moved["cwd"], str(target_dir))
            self.assertEqual(env.store.rows[tid]["cwd"], str(target_dir))
            self.assertEqual(c.find("session.workspace.move"), [])  # Hermes' gateway answers it with unknown_method
            [call] = [p for p in c.find("session.mutate") if p["operation"] == "workspace"]
            self.assertEqual((call["session_id"], call["payload"]), (f"rt-{tid}", {"cwd": str(target_dir)}))
            self.assertIn("expected_revision", call)
            self.assertIn("expected_generation", call)
            await s.until(lambda ev: any(e["event"] == "thread.moved" and e["thread"] == tid and e["cwd"] == str(target_dir) for e in ev))

            # Refuses unknown session id, main chat id, and non-existent folder.
            for bad in (
                {"bot": "kami", "thread": "not-a-thread", "cwd": str(target_dir)},
                {"bot": "kami", "thread": ob_main(), "cwd": str(target_dir)},
                {"bot": "kami", "thread": tid, "cwd": str(env.home / "missing-dir")},
            ):
                with self.subTest(bad=bad):
                    res = await s.req("thread.move", **bad)
                    self.assertFalse(res["ok"])

            # Hermes moves no thread while its turn runs: said in words, and the thread keeps its folder.
            c.running.add(f"rt-{tid}")
            busy = await s.req("thread.move", bot="kami", thread=tid, cwd=str(env.home))
            self.assertEqual(busy["error"]["code"], "busy")
            self.assertIn("when its turn ends", busy["error"]["message"])
            self.assertEqual(env.store.rows[tid]["cwd"], str(target_dir))

    async def test_a_thread_listed_but_not_opened_in_this_run_is_moved_too(self):
        store = HermesStore()
        async with ThreadEnv(store) as env:
            s = await self.open(env)
            ok(await s.req("chat.open", bot="kami"))
            tid = ok(await s.req("thread.create", bot="kami", title="Fix cart"))["thread"]
            ok(await s.req("chat.send", bot="kami", session=tid, text="hi"))  # saved: the next bridge lists it
        async with ThreadEnv(store) as env:
            s = await self.open(env)
            ok(await s.req("chat.open", bot="kami"))
            ok(await s.req("thread.list", bot="kami"))
            self.assertNotIn(tid, env.bridge.conns["kami"].folders)
            target_dir = env.home / "shop-site"
            target_dir.mkdir()
            ok(await s.req("thread.move", bot="kami", thread=tid, cwd=str(target_dir)))
            self.assertEqual(store.rows[tid]["cwd"], str(target_dir))


if __name__ == "__main__":
    unittest.main()
