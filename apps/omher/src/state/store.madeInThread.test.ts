// A plugin or automation a bot made from a thread (the bridge tags `plugin.added`/`routine.added` with that thread's
// `session`) is a card in that thread, not in the bot's main chat; without `session` it stays the main chat's card.
import { expect, it } from "vitest";
import { initialState, reduce, type Action, type AppState } from "./store";
import { threadKey } from "../threads/types";
import type { BridgeEvent } from "../lib/protocol";

const T0 = 1_800_000_000_000;
const ev = (s: AppState, e: BridgeEvent) => reduce(s, { type: "event", ev: e, now: T0 } as Action);
const kinds = (s: AppState, key: string) => (s.chats[key]?.items ?? []).map((i) => i.kind);
const plugin = (session?: string) =>
  ({ event: "plugin.added", bot: "kami", name: "catalog-cache", title: "", tools: 1, hooks: 0, ts: 1, ...(session ? { session } : {}) }) as BridgeEvent;
const routine = (session?: string) =>
  ({
    event: "routine.added",
    bot: "kami",
    routine_id: "j1",
    name: "nightly",
    schedule: "every 1d",
    next_run_at: null,
    deliver: "local",
    origin: null,
    ts: 1,
    ...(session ? { session } : {}),
  }) as unknown as BridgeEvent;

it("a plugin installed from a thread is that thread's card, not the main chat's", () => {
  let s = reduce(initialState(), { type: "select", bot: "kami" });
  s = ev(s, plugin("th-1"));
  expect(kinds(s, threadKey("kami", "th-1"))).toEqual(["pluginAdded"]);
  expect(kinds(s, "kami")).not.toContain("pluginAdded");
});

it("an automation made from a thread is that thread's card", () => {
  let s = reduce(initialState(), { type: "select", bot: "kami" });
  s = ev(s, routine("th-1"));
  expect(kinds(s, threadKey("kami", "th-1"))).toEqual(["routineAdded"]);
  expect(kinds(s, "kami")).not.toContain("routineAdded");
});

it("without a session they stay the main chat's cards", () => {
  let s = reduce(initialState(), { type: "select", bot: "kami" });
  s = ev(s, plugin());
  s = ev(s, routine());
  expect(kinds(s, "kami")).toContain("pluginAdded");
  expect(kinds(s, "kami")).toContain("routineAdded");
});
