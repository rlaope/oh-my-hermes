import { createElement } from "react";
import { renderToString } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Bot } from "../../omher/src/lib/protocol";
import { initialState } from "../../omher/src/state/store";
import type { MobileStore, ServerView } from "./model";
import { createVoiceAdapter } from "./voiceAdapter";

const bot = (name: string) => ({ name, display_name: name, is_default: false, model: "m", provider: "p", description: "", status: "online", running: false }) as Bot;

function view(id: string, epoch: number, status: ServerView["status"], chats: Record<string, unknown>): ServerView {
  const turnState = { ...initialState(), bots: Object.keys(chats).map(bot), chats } as unknown as ServerView["turnState"];
  return { server: { id, kind: "manual", label: id.toUpperCase(), host: "h", port: 1 }, status, failure: null, turnState,
    opening: new Set(), sending: new Set(), answering: new Set(), epoch };
}

function fakeStore(views: Record<string, ServerView>) {
  const listeners = new Set<() => void>();
  const store = {
    views,
    generations: {} as Record<string, number>,
    botGeneration: vi.fn((serverId: string, name: string) => store.generations[JSON.stringify([serverId, name])] ?? 0),
    view: vi.fn((id: string) => store.views[id]),
    subscribe: vi.fn((listener: () => void) => { listeners.add(listener); return () => { listeners.delete(listener); }; }),
    voiceRequest: vi.fn(async () => ({})),
    onVoiceEvent: vi.fn(() => () => {}),
  };
  return store as typeof store & Pick<MobileStore, "view" | "subscribe" | "voiceRequest" | "onVoiceEvent" | "botGeneration">;
}

const key = (serverId: string, epoch: number, name: string, generation = 0) => JSON.stringify([serverId, epoch, name, generation]);

describe("mobile voice adapter", () => {
  afterEach(() => vi.restoreAllMocks());

  it("resolves one key's chat per read without building every server's chats or reparsing the key", () => {
    const north = { items: [], turn: null, tag: "north kami" };
    const south = { items: [], turn: null, tag: "south kami" };
    const store = fakeStore({
      north: view("north", 2, "online", { kami: north, ren: { items: [], turn: null } }),
      south: view("south", 1, "online", { kami: south }),
    });
    const adapter = createVoiceAdapter(store);
    const parse = vi.spyOn(JSON, "parse");
    const state = adapter.getStore().getState();
    expect(Object.keys(state.chats)).toEqual([]);
    for (let tick = 0; tick < 50; tick += 1) expect(state.chats[key("north", 2, "kami")]).toBe(north);
    expect(state.chats[key("south", 1, "kami")]).toBe(south);
    expect(parse).toHaveBeenCalledTimes(2);
    expect(store.view).not.toHaveBeenCalledWith("ren");
  });

  it("drops stale, foreign and malformed keys", () => {
    const store = fakeStore({ north: view("north", 3, "online", { kami: { items: [], turn: null } }) });
    const adapter = createVoiceAdapter(store);
    const { chats } = adapter.getStore().getState();
    expect(chats[key("north", 2, "kami")]).toBeUndefined();
    expect(chats[key("north", 3, "other:kami")]).toBeUndefined();
    expect(chats[key("north", 3, "gone")]).toBeUndefined();
    expect(chats[key("south", 3, "kami")]).toBeUndefined();
    expect(chats["kami"]).toBeUndefined();
    expect(chats['["north",3]']).toBeUndefined();
    expect(adapter.route(key("north", 3, "kami"))?.bot).toBe("kami");
    // A reconnect bumps the epoch: the old key stops resolving even though the server and bot are back.
    store.views.north = view("north", 4, "online", { kami: { items: [], turn: null } });
    expect(adapter.route(key("north", 3, "kami"))).toBeUndefined();
    expect(adapter.route(key("north", 4, "kami"))?.view.epoch).toBe(4);
    // A bot removed and listed again under the same name starts a new generation: only its new key resolves.
    store.views.north = view("north", 4, "online", { kami: { items: [], turn: null }, ren: { items: [], turn: null } });
    store.generations[JSON.stringify(["north", "kami"])] = 1;
    expect(chats[key("north", 4, "kami")]).toBeUndefined();
    expect(adapter.route(key("north", 4, "kami", 1))?.bot).toBe("kami");
    expect(adapter.route(key("north", 4, "ren"))?.bot).toBe("ren");
    expect(JSON.parse(key("north", 4, "kami", 1)).slice(1, 3)).toEqual([4, "kami"]);
    expect(adapter.route(JSON.stringify(["north", 4, "kami"]))).toBeUndefined();
  });

  it("forwards requests and voice events through the store with the key it was given", async () => {
    const store = fakeStore({ north: view("north", 1, "online", { kami: { items: [], turn: null } }) });
    const { actions } = createVoiceAdapter(store);
    await actions.voiceSttChunk(key("north", 1, "kami"), "s1", "AAAA");
    expect(store.voiceRequest).toHaveBeenCalledWith(key("north", 1, "kami"), "voice.stt.chunk", { stream_id: "s1", data_base64: "AAAA" });
    expect(actions.onBridgeEvent).toBe(store.onVoiceEvent);
  });

  it("reports the link down for an offline server, a stale epoch and a key of another bot", () => {
    const store = fakeStore({
      north: view("north", 1, "online", { kami: { items: [], turn: null } }),
      south: view("south", 1, "connecting", { kami: { items: [], turn: null } }),
    });
    const adapter = createVoiceAdapter(store);
    const target = (name?: string) => {
      let out: ReturnType<typeof adapter.useVoiceTarget> | undefined;
      renderToString(createElement(() => { out = adapter.useVoiceTarget(name === undefined ? undefined : bot(name)); return null; }));
      return out!;
    };
    expect(target(key("north", 1, "kami"))).toEqual({ scope: JSON.stringify(["mobile", "north", "kami"]), serverName: "NORTH", off: null, linkDown: false });
    expect(target(key("south", 1, "kami"))).toMatchObject({ serverName: "SOUTH", linkDown: true });
    expect(target(key("north", 0, "kami"))).toEqual({ scope: "", serverName: "", off: null, linkDown: true });
    expect(target(key("north", 1, "ren"))).toMatchObject({ scope: "", linkDown: true });
    expect(target()).toMatchObject({ scope: "", linkDown: false });
  });
});
