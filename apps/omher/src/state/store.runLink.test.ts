import { expect, it } from "vitest";
import { initialState, reduce, type Action, type AppState } from "./store";

const on = (state: AppState, ...actions: Action[]) => actions.reduce(reduce, state);
const thread = (id: string | null): Action => ({ type: "ui.thread", bot: "kami", thread: id });
const main = { bot: "kami", thread: null };

it("a run opened in Plans keeps which conversation asked for it and which one was on screen", () => {
  const s1 = { bot: "kami", thread: "s1" };
  const chat = on(initialState(), thread("s1"));
  expect(on(chat, { type: "ui.run", run: "dag:s2/build" }).ui.runLink).toEqual({ from: s1, on: s1 });
  expect(on(chat, { type: "ui.run", run: "build", from: main }).ui.runLink).toEqual({ from: main, on: s1 });
  // a TERMINALS session's run is no bot chat's selection
  expect(on(chat, { type: "ui.session", id: "t1" }, { type: "ui.run", run: "claude:x" }).ui.runLink).toBeNull();
});

it("a run opened in a thread still being made follows it to its real id, on screen or not", () => {
  const row = { thread: "real", title: "", cwd: "", started_at: 1, running: false, needs: false, message_count: 0, last: 1 };
  const swap: Action = { type: "thread.swap", bot: "kami", from: "temp", row };
  const real = { bot: "kami", thread: "real" };
  const asked = on(initialState(), thread("temp"), { type: "ui.run", run: "dag:s2/build" });
  expect(on(asked, swap).ui).toMatchObject({ thread: "real", runLink: { from: real, on: real } });
  expect(on(asked, thread(null), swap).ui).toMatchObject({ thread: null, runLink: { from: real, on: real } });
});
