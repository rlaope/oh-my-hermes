// The boot's "a waiting answer was not sent" line (rule 58) when the bot list is not there yet at the boot.
import { afterEach, describe, expect, it, vi } from "vitest";
import type { BridgeLike, Store } from "../state/store";
import { en } from "../i18n/en";

const h = vi.hoisted(() => ({ store: null as Store | null }));
vi.mock("../state/store", async (orig) => ({ ...(await orig<typeof import("../state/store")>()), getStore: () => h.store! }));
vi.mock("../sessions/sessions", () => ({
  getSessions: () => ({ restore: () => {}, subscribe: () => () => {}, getState: () => ({ list: [] }), chatKey: () => null }),
}));

const { createStore } = await import("../state/store");
const { bootResume } = await import("./resumeBoot");
const { buildResume, parseResume, RESUME_KEY } = await import("./resume");

const T0 = 1_800_000_000_000;
const tick = () => new Promise((r) => setTimeout(r, 0));
const BOTS = ["kami", "friren"].map((name) => ({ name, display_name: name === "kami" ? "Kami" : "Friren", is_default: false, model: "m", provider: "p", description: "", status: "online" as const, running: false }));

afterEach(() => vi.unstubAllGlobals());

describe("bootResume", () => {
  it("a bot list that comes after the boot still gets the line, once, and the saved record keeps it until then", async () => {
    const saved = new Map<string, string>();
    vi.stubGlobal("localStorage", { getItem: (k: string) => saved.get(k) ?? null, setItem: (k: string, v: string) => saved.set(k, v), removeItem: (k: string) => saved.delete(k) });
    vi.stubGlobal("window", { addEventListener: () => {} });
    const snap = buildResume(
      { bot: "kami", bots: ["kami"], view: "chat", session: null, panelOpen: false, panelTab: "details", runsFull: false, runId: null, drafts: {}, given: { kami: "Friren" }, sessions: [], messages: () => undefined },
      T0,
    );
    saved.set(RESUME_KEY, JSON.stringify(snap));
    // bots.list fails at the boot: the store is resumed with no bot list
    const bridge: BridgeLike = {
      connect: async () => {},
      onAny: () => () => {},
      onStatus: () => () => {},
      request: (async (op: string) => {
        if (op === "hello") return { bridge: "mock", version: "0", hermes: { home: "/h" } };
        throw { code: "timeout", message: "no answer" };
      }) as BridgeLike["request"],
    };
    const store = (h.store = createStore(bridge));
    bootResume();
    await store.actions.init();
    await tick();
    const lines = () => store.getState().chats.kami?.items.filter((i) => i.kind === "system").map((i) => (i.kind === "system" ? i.text : "")) ?? [];
    expect(store.getState().bots).toEqual([]);
    expect(lines()).toEqual([]);
    expect(parseResume(saved.get(RESUME_KEY))?.given).toEqual({ kami: "Friren" });
    // the bots arrive (a later bots.list): the line, once
    store.dispatch({ type: "bots", bots: BOTS });
    expect(lines()).toEqual([en["handoff.dropped"].replaceAll("{bot}", "Friren")]);
    store.dispatch({ type: "bots", bots: [...BOTS] });
    expect(lines()).toHaveLength(1);
  });
});
