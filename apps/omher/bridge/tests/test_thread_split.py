"""The bot opens threads itself (`split`): the threads note on main-chat turns, the strict parser for ```omher-thread```
/ ```omher-thread-route``` blocks in a main-chat final answer, and what they do (thread made + task sent + link
event; route = an ask event only, never a thread). FakeGateway only; no Hermes, no model."""
from __future__ import annotations

import asyncio
import json
import sys
import unittest
from pathlib import Path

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
            self.assertNotIn("attachments", to_threads(c)[-1])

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


def ob_main() -> str:
    from test_bridge import MAIN_STORED
    return MAIN_STORED


if __name__ == "__main__":
    unittest.main()
