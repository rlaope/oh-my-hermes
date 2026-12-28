// Hermes' secure prompts in the store (docs/OMHER-BOUNDARY.md rule 121): the card's state, one hand-over, and never the
// value.
import { afterEach, describe, expect, it, vi } from "vitest";
import { askOpen, askText, createStore, notifySessionEvent, selectAsks, type BridgeLike, type SecureItem } from "./store";
import type { Bot, BridgeEvent } from "../lib/protocol";
import type { BridgeStatus } from "../lib/bridge";
import { noteFor, showNote } from "../lib/notify";
import { openAskKind } from "./workStatus";

vi.mock("../lib/notify", async (original) => ({ ...(await original<typeof import("../lib/notify")>()), showNote: vi.fn() }));

const T0 = 1_800_000_000_000;
const CANARY = "c4nary-Pa55 w0rd";
const LOGIN: BridgeEvent = {
  event: "secure.request", bot: "kami", request_id: "srq-1", kind: "vault.save_login",
  origin: "https://login.example.test", host: "login.example.test", left_s: 180,
};

async function open(answer: () => Promise<unknown> = async () => ({ status: "taken" }), ready: () => Promise<unknown> = async () => ({})) {
  let anyH: ((ev: BridgeEvent) => void) | null = null;
  let statusH: ((s: BridgeStatus) => void) | null = null;
  const calls: { op: string; params: Record<string, unknown>; options: unknown }[] = [];
  const bridge: BridgeLike = {
    connect: async () => statusH?.("open"),
    onAny: (h) => ((anyH = h), () => {}),
    onStatus: (h) => ((statusH = h), () => {}),
    request: (async (op: string, params: Record<string, unknown>, options: unknown) => {
      calls.push({ op, params, options });
      if (op === "secure.respond") return answer();
      if (op === "secure.ready") return ready();
      if (op === "hello") return { bridge: "mock", version: "0", hermes: { home: "/h" } };
      if (op === "bots.list")
        return { bots: [{ name: "kami", display_name: "kami", is_default: false, model: "m", provider: "p", description: "", status: "online", running: false }] };
      if (op === "chat.open") return { session_id: "s", messages: [], running: false, model: "m", provider: "p", reasoning: "high" };
      if (op === "elsewhere.list") return { sessions: [] };
      if (op === "routines.list") return { routines: [] };
      return {};
    }) as BridgeLike["request"],
  };
  const store = createStore(bridge, { now: () => T0 });
  const seen: string[] = [];
  store.subscribe(() => seen.push(JSON.stringify(store.getState())));
  await store.actions.init();
  const emit = (ev: BridgeEvent) => anyH!(ev);
  emit({ event: "turn.start", bot: "kami" });
  const card = () => store.getState().chats.kami!.items.find((i): i is SecureItem => i.kind === "secure")!;
  return { store, emit, calls, seen, card, status: (s: BridgeStatus) => statusH!(s), sent: () => calls.filter((c) => c.op === "secure.respond") };
}

afterEach(() => vi.unstubAllGlobals());

describe("a secure prompt", () => {
  it("waits on the person with the site in its line, and closes when Hermes says so", async () => {
    const { store, emit, card } = await open();
    emit(LOGIN);
    expect(selectAsks(store.getState()).map((a) => askText(a.item))).toEqual(["Log in to login.example.test"]);
    expect(openAskKind(store.getState().chats.kami!)).toBe("secure");
    expect(store.getState().chats.kami!.turn).toMatchObject({ waitingFor: "secure", status: "Waiting for you to enter it" });
    expect(card().until).toBe(T0 + 180_000);
    emit({ event: "prompt.expired", bot: "kami", request_id: "srq-1", reason: "timeout" });
    expect(selectAsks(store.getState())).toEqual([]);
    expect(store.getState().chats.kami!.turn!.waitingFor).toBeUndefined();
  });

  it("reopens when the bridge raises it again, and closes when the link drops", async () => {
    const { emit, card, status } = await open();
    emit(LOGIN);
    status("connecting");
    expect(card().expired).toBe("cancelled");
    status("open");
    emit({ ...LOGIN, left_s: undefined });
    expect(card()).toMatchObject({ kind: "secure", request_id: "srq-1" });
    expect(askOpen([], card())).toBe(true);
    expect(card().until).toBeUndefined();
  });

  it("is handed over once, at once or not at all, and no state ever holds the value", async () => {
    let done!: (v: unknown) => void;
    const { store, emit, card, seen, sent } = await open(() => new Promise((r) => (done = r)));
    emit(LOGIN);
    const answer = { identifier: "person@example.test", password: CANARY };
    const first = store.actions.respondSecure("srq-1", answer, "kami");
    expect(card().sending).toBe(true);
    expect(await store.actions.respondSecure("srq-1", answer, "kami")).toBeNull();
    emit({ event: "prompt.expired", bot: "kami", request_id: "srq-1", reason: "resolved" });
    done({ status: "taken" });
    expect(await first).toBeNull();
    expect(card()).toMatchObject({ outcome: "taken", sending: undefined, expired: undefined });
    expect(await store.actions.respondSecure("srq-1", answer, "kami")).toBeNull();
    expect(sent()).toEqual([{
      op: "secure.respond",
      params: { bot: "kami", request_id: "srq-1", kind: "vault.save_login", ...answer },
      options: { immediate: true, timeoutMs: 15_000 },
    }]);
    expect(seen.length).toBeGreaterThan(3);
    for (const s of [...seen, JSON.stringify(store.getState())]) {
      expect(s).not.toContain("c4nary");
      expect(s).not.toContain("person@example.test");
    }
  });

  it("says it is not known when the link drops on an answer, whichever is heard first, and reopens if Hermes still waits", async () => {
    for (const dropFirst of [true, false]) {
      let fail!: (e: unknown) => void;
      const { store, emit, card, status } = await open(() => new Promise((_, rej) => (fail = rej)));
      emit(LOGIN);
      const answer = store.actions.respondSecure("srq-1", { value: CANARY }, "kami");
      if (dropFirst) status("connecting");
      fail({ code: "disconnected", message: "bridge connection lost" });
      expect(await answer).toBe("lost");
      if (!dropFirst) status("connecting");
      expect(card()).toMatchObject({ outcome: "unconfirmed", sending: undefined });
      expect(card().expired).toBeUndefined();
      status("open");
      emit({ event: "prompt.expired", bot: "kami", request_id: "srq-1", reason: "resolved" });
      expect(card().expired).toBeUndefined();
      emit(LOGIN);
      expect(askOpen([], card())).toBe(true);
    }
  });

  it("says it did not reach Hermes when the socket was already down", async () => {
    const { store, emit, card } = await open(async () => { throw { code: "disconnected", message: "bridge is not connected", sent: false }; });
    emit(LOGIN);
    expect(await store.actions.respondSecure("srq-1", { value: CANARY }, "kami")).toBe("notSent");
    expect(card().outcome).toBeUndefined();
  });

  it("answers a thread's prompt in that thread", async () => {
    const { store, emit, sent } = await open();
    emit({ ...LOGIN, session: "t-1" } as BridgeEvent);
    const [a] = selectAsks(store.getState());
    await store.actions.respondSecure("srq-1", { decline: true }, a.bot);
    expect(sent()[0].params).toEqual({ bot: "kami", session: "t-1", request_id: "srq-1", kind: "vault.save_login", decline: true });
  });

  it("says why in a fixed word, never with what the error carries", async () => {
    for (const [code, why] of [["not_sent", "notSent"], ["bad_value", "refused"], ["forbidden", "refused"], ["expired", "late"],
      ["not_open", "late"], ["internal", "lost"], [undefined, "lost"]] as const) {
      const { store, emit, card } = await open(async () => { throw Object.assign(new Error(`bad: ${CANARY}`), { code }); });
      emit(LOGIN);
      expect(await store.actions.respondSecure("srq-1", { value: CANARY }, "kami")).toBe(why);
      expect(card().sending).toBeUndefined();
      expect(askOpen([], card())).toBe(true);
      expect(JSON.stringify(store.getState())).not.toContain("c4nary");
    }
  });

  it("tells the bridge it can take one only from a secure context, before any chat is opened", async () => {
    expect((await open()).calls.map((c) => c.op)).not.toContain("secure.ready");
    vi.stubGlobal("isSecureContext", true);
    expect((await open()).calls[0].op).toBe("secure.ready");
    vi.stubGlobal("window", { __OMHER_RELAY__: 1 });
    const phone = await open();
    expect(phone.calls[0].op).toBe("secure.ready");
    expect(phone.store.getState().secureWay).toBeNull();
    vi.stubGlobal("isSecureContext", false);
    const plain = await open();
    expect(plain.calls.map((c) => c.op)).not.toContain("secure.ready");
    expect(plain.store.getState().secureWay).toBe("insecure");
  });

  it("knows why the bridge takes no login or code from this phone", async () => {
    vi.stubGlobal("isSecureContext", true);
    for (const [code, way] of [["way_cloudflare", "cloudflare"], ["way_unknown", "unknown"], ["unknown_op", null], ["forbidden", null], ["disconnected", null], [undefined, null]])
      expect((await open(undefined, () => Promise.reject({ code }))).store.getState().secureWay, String(code)).toBe(way);
  });

  it("on a phone that may not answer: says that a bot waits and for which kind, and takes nothing", async () => {
    const { store, emit, card, sent } = await open();
    emit({ event: "secure.waiting", bot: "kami", request_id: "srq-1", kind: "vault.save_login", left_s: 60 });
    expect(card()).toMatchObject({ waiting: true, ask: { kind: "vault.save_login" }, until: T0 + 60_000 });
    expect(selectAsks(store.getState()).map((a) => askText(a.item))).toEqual(["Log in to a site"]);
    emit({ event: "secure.waiting", bot: "kami", request_id: "srq-1", kind: "vault.save_login", left_s: 50 }); // raised again
    expect(selectAsks(store.getState())).toHaveLength(1);
    await store.actions.respondSecure("srq-1", { value: CANARY }, "kami");
    expect(sent()).toEqual([]);
    emit({ event: "prompt.expired", bot: "kami", request_id: "srq-1", reason: "resolved" });
    expect(selectAsks(store.getState())).toEqual([]);
  });

  it("notifies without the site or the command", () => {
    const ctx = { name: () => "Kami", watching: () => false };
    expect(noteFor(LOGIN, ctx)).toEqual({ title: "Kami needs you to enter something", body: "It is waiting for you.", bot: "kami", tag: "kami:secure" });
    expect(JSON.stringify(noteFor({ event: "secure.request", bot: "kami", request_id: "x", kind: "sudo", command: "sudo cat /private" }, ctx))).not.toContain("private");
  });

  it("notifies with the bot's name for a chat no list named yet", async () => {
    const { store } = await open();
    const kami = { name: "kami", display_name: "Weekend planner" } as Bot;
    notifySessionEvent({ ...LOGIN, bot: "fold:kami:f1" }, { ...store.getState(), bots: [kami] });
    expect(showNote).toHaveBeenCalledWith(expect.objectContaining({ title: "Weekend planner needs you to enter something" }), expect.anything(), false);
  });
});
