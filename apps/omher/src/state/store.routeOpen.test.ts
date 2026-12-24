// "Send this to <thread>?" (#3280): the card's Send there must reach a thread that is only in the sidebar list, one
// never opened in this run (an idle thread after omher started again). The bridge sends only to a thread connected in
// this run and refused the card's chat.send with `not_found: no such folder chat`, so nothing moved. The card now opens
// the thread first (thread.open, as a click on the row does) and sends once that open landed; an open that fails sends
// nothing and says so on the card, whose button stays for another try.
import { expect, it } from "vitest";
import { createStore, type BridgeLike, type OutFile } from "./store";
import type { BridgeEvent } from "../lib/protocol";
import type { BridgeStatus } from "../lib/bridge";
import { threadKey } from "../threads/types";

const TH = "th-og";
const tick = () => new Promise((r) => setTimeout(r, 0));
const ticks = async (n = 10) => {
  for (let i = 0; i < n; i++) await tick();
};

function fixture(opts: { openFails?: number; saved?: unknown[]; media?: unknown; attachFails?: boolean } = {}) {
  const calls: { op: string; params: any }[] = [];
  let anyH: ((e: BridgeEvent) => void) | null = null;
  let openFails = opts.openFails ?? 0;
  // the bridge's rule: chat.send to a thread goes only to one connected in this run (thread.open)
  const connected = new Set<string>();
  const bridge: BridgeLike = {
    connect: async () => {},
    onAny: (h: (e: BridgeEvent) => void) => ((anyH = h), () => {}),
    onStatus: (_h: (s: BridgeStatus) => void) => () => {},
    request: (async (op: string, params: any) => {
      calls.push({ op, params });
      switch (op) {
        case "hello":
          return { bridge: "mock", version: "test", hermes: { home: "/scratch" } };
        case "bots.list":
          return { bots: [{ name: "kami", display_name: "Kami", is_default: true, model: "m", provider: "p", description: "", status: "online", running: false }] };
        case "chat.open":
          return { session_id: "s-kami", messages: opts.saved ?? [], running: false, lost: [], model: "m", provider: "p", reasoning: "high" };
        case "thread.list":
          return { threads: [{ thread: TH, title: "OG 502", cwd: "/w", started_at: 1, running: false, needs: false, message_count: 2, last: 1 }] };
        case "thread.open":
          await new Promise((r) => setTimeout(r, 15));
          if (openFails > 0) {
            openFails -= 1;
            throw { code: "failed", message: "gateway timeout" };
          }
          connected.add(params.thread);
          return { thread: params.thread, session_id: params.thread, title: "OG 502", cwd: "/w", running: false, messages: [{ id: "m1", role: "user", text: "502 again", ts: 1 }, { id: "m2", role: "assistant", text: "looking", ts: 2 }] };
        case "chat.attach":
          if (opts.attachFails) throw { code: "attach_failed", message: "unsupported image" };
          if (params.session && !connected.has(params.session)) throw { code: "not_found", message: "no such folder chat" };
          return params.kind === "image"
            ? { kind: "image", name: params.name, text: `[User attached image: ${params.name}]`, ref_text: "", attachment_id: `aid-${params.session ?? "main"}-${params.name}` }
            : { kind: params.kind, name: params.name, text: "", ref_text: `@file:attachments/${params.name}` };
        case "media.read":
          return opts.media ?? {};
        case "chat.send":
          if (params.session && !connected.has(params.session)) throw { code: "not_found", message: "no such folder chat" };
          return { input_id: "i" };
        default:
          return {};
      }
    }) as BridgeLike["request"],
  };
  const store = createStore(bridge);
  return {
    store,
    emit: (e: unknown) => anyH!(e as BridgeEvent),
    ops: () => calls.filter((c) => c.op === "thread.open" || (c.op === "chat.send" && c.params.session === TH)).map((c) => c.op),
    params: (op: string) => calls.filter((c) => c.op === op).map((c) => c.params),
    threadSends: () => calls.filter((c) => c.op === "chat.send" && c.params.session === TH).map((c) => c.params),
  };
}

const TEXT = "keep-alive resets pile up from 14:31";

/** Kami's main chat read, the thread only listed; the person said TEXT and the bot answered with a route block. */
async function routeCard(opts: { openFails?: number; open?: boolean } = {}) {
  const f = fixture(opts);
  await f.store.actions.init();
  await ticks();
  expect(f.store.getState().threads.kami?.map((r) => r.thread)).toEqual([TH]);
  if (opts.open) await f.store.actions.openThread("kami", TH);
  f.store.dispatch({ type: "local.user", bot: "kami", id: "local-u", text: TEXT, now: Date.now() });
  f.emit({ event: "thread.route", bot: "kami", thread: TH, title: "OG 502", message: "a1" });
  const card = () => f.store.getState().chats.kami.items.find((i) => i.kind === "threadRoute") as any;
  expect(card()).toBeTruthy();
  return { f, card };
}
const users = (f: ReturnType<typeof fixture>) =>
  (f.store.getState().chats[threadKey("kami", TH)]?.items ?? []).filter((i) => i.kind === "user").map((i) => (i as { text: string }).text);

it("Send there to a thread only in the list opens it first, then sends once", async () => {
  const { f, card } = await routeCard();
  expect(f.store.getState().chats[threadKey("kami", TH)]?.loaded).toBeFalsy();
  await f.store.actions.answerRoute("kami", card().id, "send");
  expect(f.ops()).toEqual(["thread.open", "chat.send"]);
  expect(f.threadSends()).toEqual([{ bot: "kami", session: TH, text: TEXT }]);
  expect(card().done).toBe("sent");
  expect(card().error).toBeFalsy();
  // the thread holds its history and the moved message once
  expect(users(f)).toEqual(["502 again", TEXT]);
});

it("a thread already open is not opened again: one chat.send", async () => {
  const { f, card } = await routeCard({ open: true });
  expect(f.ops()).toEqual(["thread.open"]);
  await f.store.actions.answerRoute("kami", card().id, "send");
  expect(f.ops()).toEqual(["thread.open", "chat.send"]);
  expect(card().done).toBe("sent");
  expect(users(f)).toEqual(["502 again", TEXT]);
});

it("an open that fails sends nothing and says so on the card; pressing again opens and sends", async () => {
  const { f, card } = await routeCard({ openFails: 1 });
  await f.store.actions.answerRoute("kami", card().id, "send");
  expect(f.ops()).toEqual(["thread.open"]);
  expect(card().done).toBeUndefined();
  expect(card().openError).toBe("gateway timeout");
  expect(users(f).filter((t) => t === TEXT)).toEqual([]);
  // the button is still there: the second press opens again and sends
  await f.store.actions.answerRoute("kami", card().id, "send");
  expect(f.ops()).toEqual(["thread.open", "thread.open", "chat.send"]);
  expect(card().done).toBe("sent");
  expect(card().openError).toBeFalsy();
  expect(users(f)).toEqual(["502 again", TEXT]);
});

it("pressing Send there several times while it opens sends once", async () => {
  const { f, card } = await routeCard();
  const id = card().id;
  await Promise.all([f.store.actions.answerRoute("kami", id, "send"), f.store.actions.answerRoute("kami", id, "send"), f.store.actions.answerRoute("kami", id, "send")]);
  await f.store.actions.answerRoute("kami", id, "send");
  expect(f.ops()).toEqual(["thread.open", "chat.send"]);
  expect(card().done).toBe("sent");
  expect(users(f).filter((t) => t === TEXT)).toHaveLength(1);
});

// The person's message had files: Send there moved its words only, so the thread's bot was asked about a picture it
// never got. The files go with the words, attached again in that thread (an attachment id is good for one chat only).
const png: OutFile = { name: "shot.png", size: 24, kind: "image", attach: "image", url: null, read: async () => "iVBORw0KGgo=" };
const csv: OutFile = { name: "rows.csv", size: 5, kind: "file", attach: "file", url: null, read: async () => "YSxiCg==" };

async function fileCard(text: string, files: OutFile[], opts: Parameters<typeof fixture>[0] = {}) {
  const f = fixture(opts);
  await f.store.actions.init();
  await ticks();
  if (files.length) await f.store.actions.sendWithFiles(text, files);
  f.emit({ event: "thread.route", bot: "kami", thread: TH, title: "OG 502", message: "a1" });
  const card = () => f.store.getState().chats.kami.items.find((i) => i.kind === "threadRoute") as any;
  expect(card()).toBeTruthy();
  return { f, card };
}
const moved = (f: ReturnType<typeof fixture>) =>
  (f.store.getState().chats[threadKey("kami", TH)]?.items ?? []).filter((i) => i.kind === "user").at(-1) as any;

it("Send there takes the message's picture and file along: attached in that thread, then sent with its words", async () => {
  const { f, card } = await fileCard("can this line go?", [png, csv]);
  expect(card().files.map((x: { name: string }) => x.name)).toEqual(["shot.png", "rows.csv"]);
  await f.store.actions.answerRoute("kami", card().id, "send");
  expect(f.params("chat.attach").filter((p) => p.session === TH)).toEqual([
    { bot: "kami", session: TH, kind: "image", name: "shot.png", data_base64: "iVBORw0KGgo=" },
    { bot: "kami", session: TH, kind: "file", name: "rows.csv", data_base64: "YSxiCg==" },
  ]);
  // queued: a thread at work takes files after its turn, never as a steer
  expect(f.threadSends()).toEqual([
    { bot: "kami", session: TH, text: "@file:attachments/rows.csv\n\ncan this line go?", attachment_ids: [`aid-${TH}-shot.png`], queued: true },
  ]);
  expect(card().done).toBe("sent");
  expect(moved(f)).toMatchObject({ text: "can this line go?", files: [{ name: "shot.png" }, { name: "rows.csv" }] });
});

it("a picture sent with no words can be moved too", async () => {
  const { f, card } = await fileCard("", [png]);
  await f.store.actions.answerRoute("kami", card().id, "send");
  expect(f.threadSends()).toEqual([
    { bot: "kami", session: TH, text: "[User attached image: shot.png]", attachment_ids: [`aid-${TH}-shot.png`], queued: true },
  ]);
  expect(card().done).toBe("sent");
});

const SAVED = [{ id: "7", role: "user", text: "can this line go?", ts: 1, files: [{ name: "upload_7.png", kind: "image", path: "/h/cache/upload_7.png" }] }];

it("after a reload the picture is read back from the one Hermes saved", async () => {
  const { f, card } = await fileCard("", [], { saved: SAVED, media: { path: "/h/cache/upload_7.png", name: "upload_7.png", mime: "image/png", size: 8, data_base64: "iVBORw0KGgo=" } });
  await f.store.actions.answerRoute("kami", card().id, "send");
  expect(f.params("media.read")).toEqual([{ bot: "kami", path: "/h/cache/upload_7.png" }]);
  expect(f.params("chat.attach")).toEqual([{ bot: "kami", session: TH, kind: "image", name: "upload_7.png", data_base64: "iVBORw0KGgo=" }]);
  expect(f.threadSends()).toEqual([{ bot: "kami", session: TH, text: "can this line go?", attachment_ids: [`aid-${TH}-upload_7.png`], queued: true }]);
});

it("a picture that cannot be read or attached sends nothing and the card names it", async () => {
  for (const opts of [{ saved: SAVED, media: { too_big: true } }, { saved: SAVED, media: { data_base64: "AA==" }, attachFails: true }]) {
    const { f, card } = await fileCard("", [], opts);
    await f.store.actions.answerRoute("kami", card().id, "send");
    expect(f.threadSends()).toEqual([]);
    expect(card().done).toBeUndefined();
    expect(card().error).toContain("upload_7.png");
  }
});
