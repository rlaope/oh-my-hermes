// Ctrl+R right after sending: the bridge now lists the running turn's message (`s-<admission>`) until Hermes saves
// it. The reloaded page shows it once, read and running; the next read (Hermes saved it under its row id) replaces
// it instead of showing it twice.
import { expect, it } from "vitest";
import { initialState, reduce, type Action, type AppState } from "./store";

const T0 = 1_800_000_000_000;
type Msg = { id: string; role: "user" | "assistant"; text: string; ts: number; queued?: boolean };
const open = (s: AppState, messages: Msg[], running: boolean, now: number) =>
  reduce(s, {
    type: "chat.opened",
    bot: "kami",
    res: { session_id: "s", messages, running, model: "m", provider: "p", reasoning: "" },
    now,
  } as Action);
const users = (s: AppState) => (s.chats.kami?.items ?? []).filter((i) => i.kind === "user").map((i) => (i as { text: string }).text);

it("a reload mid-turn shows the message Hermes has not saved yet, once", () => {
  let s = reduce(initialState(), { type: "select", bot: "kami" });
  const before: Msg[] = [
    { id: "1", role: "user", text: "earlier", ts: 1 },
    { id: "2", role: "assistant", text: "answer", ts: 2 },
  ];
  // the reload: the transcript does not have it yet, the bridge lists it as the started turn's row
  s = open(s, [...before, { id: "s-a9", role: "user", text: "how did it go?", ts: T0 / 1000 }], true, T0 + 1000);
  expect(users(s)).toEqual(["earlier", "how did it go?"]);
  const row = s.chats.kami!.items.find((i) => i.id === "s-a9");
  expect(row && row.kind === "user" && (row as { waiting?: boolean }).waiting).toBeFalsy();
  expect(s.chats.kami!.turn).toBeTruthy();
  // Hermes flushed it: the next read has it under its row id, not the s- one
  s = open(s, [...before, { id: "3", role: "user", text: "how did it go?", ts: T0 / 1000 + 1 }], true, T0 + 5000);
  expect(users(s)).toEqual(["earlier", "how did it go?"]);
});

it("a started row read before an older transcript row is not kept beside its saved copy", () => {
  // Hermes' saved row carries the time the turn staged it, which can be before the bridge first saw the admission
  let s = reduce(initialState(), { type: "select", bot: "kami" });
  const before: Msg[] = [{ id: "1", role: "user", text: "earlier", ts: 1 }, { id: "2", role: "assistant", text: "answer", ts: 2 }];
  s = open(s, [...before, { id: "s-a9", role: "user", text: "how did it go?", ts: T0 / 1000 + 10 }], true, T0 + 11_000);
  s = open(s, [...before, { id: "3", role: "user", text: "how did it go?", ts: T0 / 1000 + 5 }], true, T0 + 15_000);
  expect(users(s)).toEqual(["earlier", "how did it go?"]);
});
