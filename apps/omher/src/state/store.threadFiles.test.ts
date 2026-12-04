// A thread's composer takes files (paste, +, drop) as the main chat's does: each is attached in that thread
// (`chat.attach` with the thread's session), then sent there with its attachment ids; a failed attach sends nothing.
import { expect, it } from "vitest";
import { createStore, type BridgeLike, type OutFile } from "./store";
import type { BridgeEvent } from "../lib/protocol";
import type { BridgeStatus } from "../lib/bridge";
import { threadKey } from "../threads/types";

function fixture(opts: { failAttach?: boolean } = {}) {
  const calls: { op: string; params: any }[] = [];
  let status: ((s: BridgeStatus) => void) | null = null;
  let emit: (e: BridgeEvent) => void = () => {};
  const bridge: BridgeLike = {
    connect: async () => status?.("open"),
    onAny: (h: (e: BridgeEvent) => void) => ((emit = h), () => {}),
    onStatus: (h: (s: BridgeStatus) => void) => ((status = h), () => {}),
    request: (async (op: string, params: any) => {
      calls.push({ op, params });
      if (op === "hello") return { bridge: "mock", version: "test", hermes: { home: "/scratch" } };
      if (op === "bots.list")
        return { bots: [{ name: "kami", display_name: "Kami", is_default: false, model: "m", provider: "p", description: "", status: "online", running: false }] };
      if (op === "chat.open") return { session_id: "s-kami", messages: [], running: false, lost: [], model: "m", provider: "p", reasoning: "high" };
      if (op === "thread.create")
        return { thread: "th1", title: "", cwd: "/w", started_at: 1, running: false, needs: false, message_count: 0, model: "m", provider: "p", reasoning: "" };
      if (op === "skills.list") return { skills: [{ name: "plan", description: "" }] };
      if (op === "chat.attach") {
        if (opts.failAttach) throw { code: "attach_failed", message: "unsupported image" };
        return { kind: params.kind, name: params.name, text: "[User attached image: upload_1.png]", ref_text: "", attachment_id: "aid-1" };
      }
      return {};
    }) as BridgeLike["request"],
  };
  const store = createStore(bridge);
  return { store, emit: (e: BridgeEvent) => emit(e), calls: (op: string) => calls.filter((c) => c.op === op).map((c) => c.params) };
}
const settle = (ms = 60) => new Promise((r) => setTimeout(r, ms));
const png: OutFile = { name: "pasted", size: 24, kind: "image", attach: "image", url: null, read: async () => "iVBORw0KGgo=" };

it("an image pasted in a thread is attached in that thread and sent there", async () => {
  const f = fixture();
  await f.store.actions.init();
  await settle();
  await f.store.actions.newThread("kami");
  await f.store.actions.threadSendWithFiles("kami", "th1", "what is in this picture?", [png]);
  expect(f.calls("chat.attach")).toEqual([{ bot: "kami", session: "th1", kind: "image", name: "pasted", data_base64: "iVBORw0KGgo=" }]);
  const sent = f.calls("chat.send").at(-1);
  expect(sent).toMatchObject({ bot: "kami", session: "th1", attachment_ids: ["aid-1"], text: "what is in this picture?" });
  // the row is the thread's, with the image shown on it; the main chat got nothing
  const row = f.store.getState().chats[threadKey("kami", "th1")]?.items.find((i) => i.kind === "user");
  expect(row && row.kind === "user" && row.files?.map((x) => x.name)).toEqual(["pasted"]);
  expect((f.store.getState().chats.kami?.items ?? []).some((i) => i.kind === "user")).toBe(false);
});

it("an image alone (no text) still goes: the attach's own line is the prompt", async () => {
  const f = fixture();
  await f.store.actions.init();
  await settle();
  await f.store.actions.newThread("kami");
  await f.store.actions.threadSendWithFiles("kami", "th1", "", [png]);
  expect(f.calls("chat.send").at(-1)).toMatchObject({ session: "th1", text: "[User attached image: upload_1.png]", attachment_ids: ["aid-1"] });
});

it("a failed attach in a thread sends nothing and says why", async () => {
  const f = fixture({ failAttach: true });
  await f.store.actions.init();
  await settle();
  await f.store.actions.newThread("kami");
  await expect(f.store.actions.threadSendWithFiles("kami", "th1", "look", [png])).rejects.toThrow(/unsupported image/);
  expect(f.calls("chat.send")).toEqual([]);
});

it("no files is a plain thread send", async () => {
  const f = fixture();
  await f.store.actions.init();
  await settle();
  await f.store.actions.newThread("kami");
  await f.store.actions.threadSendWithFiles("kami", "th1", "hi", []);
  expect(f.calls("chat.attach")).toEqual([]);
  expect(f.calls("chat.send").at(-1)).toEqual({ bot: "kami", session: "th1", text: "hi" });
});

it("a $skill typed in a thread goes out as /skill to that thread's session, the bubble as typed", async () => {
  const f = fixture();
  await f.store.actions.init();
  await settle();
  await f.store.actions.newThread("kami");
  await f.store.actions.skills("kami"); // the composer reads the bot's skills when a `$` is typed
  await f.store.actions.threadSend("kami", "th1", "fix this $plan now");
  expect(f.calls("chat.send").at(-1)).toEqual({ bot: "kami", session: "th1", text: "/plan fix this now" });
  const row = f.store.getState().chats[threadKey("kami", "th1")]?.items.find((i) => i.kind === "user");
  expect(row && row.kind === "user" && [row.text, row.sent, row.skills]).toEqual(["fix this $plan now", "/plan fix this now", ["plan"]]);
});

it("a $skill held behind a thread's running turn, with a file, goes out as /skill like the row records it", async () => {
  const f = fixture();
  await f.store.actions.init();
  await settle();
  await f.store.actions.newThread("kami");
  await f.store.actions.skills("kami");
  f.emit({ event: "turn.start", bot: "kami", session: "th1" } as BridgeEvent);
  await settle();
  await f.store.actions.threadSendWithFiles("kami", "th1", "fix this $plan now", [png]);
  expect(f.calls("chat.send")).toEqual([]); // held behind the turn
  f.emit({ event: "turn.end", bot: "kami", session: "th1", outcome: "done" } as BridgeEvent);
  await settle();
  const sent = f.calls("chat.send").at(-1);
  const row = f.store.getState().chats[threadKey("kami", "th1")]?.items.find((i) => i.kind === "user");
  expect(sent).toMatchObject({ bot: "kami", session: "th1", attachment_ids: ["aid-1"] });
  expect(row && row.kind === "user" && row.sent).toBe(sent.text);
  expect(sent.text.startsWith("/plan fix this now")).toBe(true);
});
