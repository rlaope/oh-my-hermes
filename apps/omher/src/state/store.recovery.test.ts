// Cold reads can cross live admissions, prompt actions and tools. The saved turn and its reply
// have to stay with the same owner even when identical words occur more than once.
import { expect, it } from "vitest";
import { lang, setLang, t } from "../i18n";
import type { BridgeEvent, Msg, WorkLog } from "../lib/protocol";
import { initialState, reduce, selectAsks, type AppState, type MessageItem } from "./store";
import { liveWorkStatus, openAskKind } from "./workStatus";

const bot = "kami";
const open = (state: AppState, messages: Msg[], active_work?: WorkLog) =>
  reduce(state, {
    type: "chat.opened", bot, now: 25_000, since: 22_000,
    res: { session_id: "s", model: "m", provider: "p", reasoning: "", running: !!active_work, messages, active_work },
  });
const emit = (s: AppState, ev: BridgeEvent, now = 23_000) => reduce(s, { type: "event", ev, now });
const users = (s: AppState) => s.chats[bot].items.filter((row): row is MessageItem => row.kind === "user");
const caption = "Check this";
const first: Msg = { id: "u1", role: "user", text: caption, ts: 10.1 };
const last: Msg = { id: "u2", role: "user", text: caption, ts: 20.1 };
const prior: Msg[] = [first, { id: "answer", role: "assistant", text: "Finished", ts: 12 }];
function send(s: AppState, n: number, admissionKey?: string, failed = false) {
  const id = "local-" + n;
  const name = n + ".png";
  const now = (n + 1) * 10_000;
  const local = reduce(s, { type: "local.user", bot, id, text: caption, now, files: [{ name, kind: "image", size: 9, url: "blob:" + n }] });
  if (failed) return reduce(local, { type: "send.failed", bot, id, error: "connection lost" });
  return reduce(local, { type: "send.ok", bot, id, inputId: "request-" + n, admissionKey, now: now + 50 });
}

it("a failed repeat keeps its error and picture off the prior read message, even after another answer", () => {
  const s = send(open(initialState(), prior), 1, undefined, true);
  const rows = users(open(s, [...prior, { id: "later", role: "assistant", text: "Notice", ts: 21 }]));
  expect(rows).toHaveLength(2);
  expect(rows[0]).toMatchObject({ id: "u1", readAt: 12_000 });
  expect(rows[0].files).toBeUndefined();
  expect(rows[1]).toMatchObject({ id: "local-1", error: "connection lost", files: [{ name: "1.png" }] });
  expect(rows[1].readAt).toBeUndefined();
});

it("older peers without admission keys consume equal captions once per user row and keep the pairing on every read", () => {
  let s = send(send(initialState(), 0), 1);
  for (let pass = 0; pass < 2; pass++) {
    s = open(s, [...prior, last]);
    expect(users(s)).toMatchObject([
      { id: "u1", files: [{ name: "0.png" }], inputId: "request-0" },
      { id: "u2", files: [{ name: "1.png" }], inputId: "request-1" },
    ]);
  }
});

it("an admission owns its file even if another row has the closer timestamp and same text", () => {
  let s = send(send(initialState(), 0, "first"), 1, "second");
  s = open(s, [{ ...first, admission_key: "second" }, { ...last, admission_key: "first" }]);
  expect(users(s)).toMatchObject([
    { id: "u1", files: [{ name: "1.png" }], inputId: "request-1", admissionKey: "second" },
    { id: "u2", files: [{ name: "0.png" }], inputId: "request-0", admissionKey: "first" },
  ]);
});

it("a caption cannot take another admission's row or an earlier message already in the conversation", () => {
  const s = send(open(initialState(), prior), 1, "mine");
  const rows = users(open(s, [...prior, { ...last, admission_key: "someone-else" }]));
  expect(rows).toHaveLength(3);
  expect(rows.filter((i) => i.files)).toMatchObject([{ id: "local-1", inputId: "request-1", files: [{ name: "1.png" }] }]);
});

it("a queue to started to stored transition preserves the send id and thumbnail after picture placeholders disappear", () => {
  let s = reduce(initialState(), { type: "local.user", bot, id: "local-a", text: caption, sent: "[User attached image: a.png]\n" + caption,
    files: [{ name: "a.png", size: 9, kind: "image", url: "blob:a" }], now: 10_000 });
  s = reduce(s, { type: "send.ok", bot, id: "local-a", paused: true, inputId: "input", admissionKey: "mine", now: 10_050 });
  for (const id of ["q-a", "s-a", "saved"]) {
    s = open(s, [{ ...first, id, queued: id === "q-a", admission_key: "mine", files: [{ name: "upload.png", kind: "image", path: "/cache/upload.png" }] }]);
    expect(users(s)).toMatchObject([{ id, text: caption, admissionKey: "mine", inputId: "input", files: [{ name: "a.png", url: "blob:a" }] }]);
  }
});

it("an older peer can match a saved image without the attach stand-in line", () => {
  const s = reduce(initialState(), { type: "local.user", bot, id: "local-a", text: caption, sent: "[User attached image: a.png]\n" + caption,
    files: [{ name: "a.png", size: 9, kind: "image", url: "blob:a" }], now: 10_000 });
  expect(users(open(s, [{ ...first, files: [{ name: "upload.png", kind: "image", path: "/cache/upload.png" }] }])))
    .toMatchObject([{ id: first.id, files: [{ name: "a.png", url: "blob:a" }] }]);
});

const ask: BridgeEvent = { bot, event: "approval.request", request_id: "a", title: "Allow?", command: "printf ok", choices: ["once", "deny"] };
const question: BridgeEvent = { bot, event: "clarify.request", request_id: "q", question: "Which?", choices: ["A", "B"] };
it("a language switch while answering mixed prompts keeps only the pending status in the new language", () => {
  const saved = lang();
  try {
    setLang("en");
    let s = open(initialState(), [first], { steps: [], approvals: [] });
    s = emit(emit(s, ask), question);
    setLang("ko");
    s = reduce(s, { type: "ui.lang", lang: "ko" });
    s = reduce(s, { type: "clarify.resolved", bot, request_id: "q", answer: "A" });
    expect(openAskKind(s.chats[bot])).toBe("approval");
    expect(liveWorkStatus(s.chats[bot].turn!)).toBe(t("live.waitApproval"));
    s = reduce(s, { type: "approval.resolved", bot, request_id: "a", choice: "once" });
    expect(selectAsks(s)).toEqual([]);
    expect(liveWorkStatus(s.chats[bot].turn!)).toBe(t("live.continuing"));
  } finally { setLang(saved); }
});

it("a prompt-owned status survives locale changes until resolved, without comparing a translated string", () => {
  const saved = lang();
  try {
    for (const ev of [ask, question]) {
      setLang("en");
      let s = emit(emit(initialState(), { bot, event: "turn.start" }), ev);
      setLang("ko");
      s = emit(s, { bot, event: "prompt.expired", request_id: ev.request_id, reason: "timeout" });
      expect(s.chats[bot].turn?.status).toBe("");
      expect(selectAsks(s)).toEqual([]);
    }
  } finally { setLang(saved); }
});

it("a gateway status with the same wording as an ask remains the gateway's", () => {
  let s = emit(emit(initialState(), { bot, event: "turn.start" }), ask);
  s = emit(s, { bot, event: "status", text: t("live.waitApproval") });
  s = reduce(s, { type: "approval.resolved", bot, request_id: "a", choice: "once" });
  expect(s.chats[bot].turn?.status).toBe(t("live.waitApproval"));
});

it("repeated commands keep their own verdicts when an early tool start overlaps saved active work", () => {
  const detail = "# Check npm test";
  let s = emit(initialState(), { bot, event: "tool.start", tool_id: "live-2", work_key: "two", name: "terminal", command_at: 8, detail });
  s = emit(s, { bot, event: "tool.end", tool_id: "live-2", name: "terminal", ok: true, ms: 10 }, 23_100);
  s = open(s, [first], { steps: [
    { id: "one", name: "terminal", detail, command_at: 8, ok: false },
    { id: "two", name: "terminal", detail, command_at: 8, ok: true },
  ], approvals: [] });
  expect(s.chats[bot].turn?.steps).toMatchObject([
    { id: "one", workKey: "one", ok: false, commandAt: 8 },
    { id: "live-2", workKey: "two", ok: true, commandAt: 8 },
  ]);
});
