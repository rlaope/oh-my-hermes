// Bridge reconnect recovery and Stop error visibility in the store (issue #4224).
import { describe, expect, it } from "vitest";
import type { BridgeStatus } from "../lib/bridge";
import type { Bot, BridgeEvent } from "../lib/protocol";
import { t } from "../i18n";
import { createStore, type BridgeLike, type StoreOptions } from "./store";

const T0 = 1_800_000_000_000;
const tick = () => new Promise((r) => setTimeout(r, 0));

const botRow = (name: string, is_default = false): Bot => ({
  name,
  display_name: name,
  is_default,
  model: "m",
  provider: "p",
  description: "",
  status: "online",
  running: false,
});

function fixture(opts: {
  bots?: Bot[];
  resume?: StoreOptions["resume"];
  startAtHome?: boolean;
  failHello?: number;
  failBots?: number;
  failInterrupt?: string | null;
} = {}) {
  let statusCb!: (s: BridgeStatus) => void;
  let eventCb!: (ev: BridgeEvent) => void;
  let bots = opts.bots ?? [botRow("helper", false), botRow("kami", true)];
  let failHello = opts.failHello ?? 0;
  let failBots = opts.failBots ?? 0;
  let failInterrupt = opts.failInterrupt ?? null;
  const calls: { op: string; params: Record<string, unknown> }[] = [];

  const bridge: BridgeLike = {
    connect: async () => {
      statusCb?.("open");
    },
    onStatus: (h) => {
      statusCb = h;
      return () => {};
    },
    onAny: (h) => {
      eventCb = h;
      return () => {};
    },
    request: (async (op: string, params: Record<string, unknown> = {}) => {
      calls.push({ op, params });
      if (op === "hello") {
        if (failHello > 0) {
          failHello -= 1;
          throw { code: "disconnected", message: "bridge connection lost" };
        }
        return { bridge: "mock", version: "test", hermes: { home: "/tmp/demo" } };
      }
      if (op === "bots.list") {
        if (failBots > 0) {
          failBots -= 1;
          throw { code: "disconnected", message: "bridge connection lost" };
        }
        return { bots };
      }
      if (op === "chat.open") return { session_id: `s-${params.bot}`, messages: [], running: false, lost: [], model: "m", provider: "p", reasoning: "" };
      if (op === "thread.list") return { threads: [] };
      if (op === "elsewhere.list") return { sessions: [] };
      if (op === "routines.list") return { routines: [] };
      if (op === "automations.list") return { automations: [] };
      if (op === "models.options") return { providers: [], current: { model: "m", provider: "p", reasoning: "" }, reasoning_levels: [] };
      if (op === "chat.interrupt" && failInterrupt !== null) throw { code: "disconnected", message: failInterrupt };
      return {};
    }) as BridgeLike["request"],
  };

  const store = createStore(bridge, {
    now: () => T0,
    startAtHome: opts.startAtHome,
    resume: opts.resume,
  });
  return {
    store,
    calls,
    setBots: (next: Bot[]) => {
      bots = next;
    },
    setFailInterrupt: (msg: string | null) => {
      failInterrupt = msg;
    },
    status: (s: BridgeStatus) => statusCb(s),
    emit: (ev: BridgeEvent) => eventCb(ev),
  };
}

describe("reconnect bot selection recovery (#4224)", () => {
  it("selects the default bot once bots.list succeeds after a link drop during init()", async () => {
    const f = fixture({ failBots: 1 });
    await f.store.actions.init();
    expect(f.store.getState().selectedBot).toBeNull();
    expect(f.store.getState().botsRead).toBe(false);

    f.status("closed");
    f.status("open");
    await tick();
    await tick();

    const s = f.store.getState();
    expect(s.botsRead).toBe(true);
    expect(s.selectedBot).toBe("kami");
    expect(s.chats.kami?.loaded).toBe(true);
    // Does not read kami's chat twice during the initial recovery resync
    expect(f.calls.filter((c) => c.op === "chat.open" && c.params.bot === "kami")).toHaveLength(1);
    f.store.dispose();
  });

  it("restores the saved resume bot when the first bots.list failed during init()", async () => {
    const f = fixture({
      failBots: 1,
      resume: () => ({
        v: 1,
        at: T0,
        view: "chat",
        bot: "helper",
        thread: null,
        session: null,
        panelOpen: false,
        panelTab: "details",
        runsFull: false,
        runId: null,
        drafts: {},
        sessions: [],
      }),
    });
    await f.store.actions.init();
    expect(f.store.getState().selectedBot).toBeNull();

    f.status("closed");
    f.status("open");
    await tick();
    await tick();

    expect(f.store.getState().selectedBot).toBe("helper");
    expect(f.store.getState().chats.helper?.loaded).toBe(true);
    f.store.dispose();
  });

  it("recovers hello, bots.list, and default bot when hello failed during init()", async () => {
    const f = fixture({ failHello: 1 });
    await f.store.actions.init();
    expect(f.store.getState().hello).toBeNull();
    expect(f.store.getState().selectedBot).toBeNull();

    f.status("closed");
    f.status("open");
    await tick();
    await tick();

    expect(f.store.getState().hello).toMatchObject({ bridge: "mock" });
    expect(f.store.getState().selectedBot).toBe("kami");
    f.store.dispose();
  });

  it("preserves an existing user bot selection across reconnect and reloadBots()", async () => {
    const f = fixture();
    await f.store.actions.init();
    await f.store.actions.selectBot("helper");
    expect(f.store.getState().selectedBot).toBe("helper");

    f.status("closed");
    f.status("open");
    await tick();
    await tick();
    expect(f.store.getState().selectedBot).toBe("helper");

    await f.store.actions.reloadBots();
    expect(f.store.getState().selectedBot).toBe("helper");
    f.store.dispose();
  });

  it("respects startAtHome and keeps selectedBot null after reconnect when first bots.list failed", async () => {
    const f = fixture({ failBots: 1, startAtHome: true });
    await f.store.actions.init();
    expect(f.store.getState().selectedBot).toBeNull();

    f.status("closed");
    f.status("open");
    await tick();
    await tick();

    expect(f.store.getState().botsRead).toBe(true);
    expect(f.store.getState().selectedBot).toBeNull();
    f.store.dispose();
  });

  it("selects the first bot on reloadBots() when initial bots.list was empty and preserves non-chat view", async () => {
    const f = fixture({ bots: [] });
    await f.store.actions.init();
    expect(f.store.getState().selectedBot).toBeNull();
    f.store.actions.openSettings("general");
    const view = f.store.getState().ui.view;

    f.setBots([botRow("kami", true)]);
    await f.store.actions.reloadBots();
    await tick();

    expect(f.store.getState().selectedBot).toBe("kami");
    expect(f.store.getState().ui.view).toBe(view);
    f.store.dispose();
  });

  it("re-reads a previously loaded fallback bot marked stale when the selected bot disappears before reconnect", async () => {
    const f = fixture();
    await f.store.actions.init();
    expect(f.store.getState().selectedBot).toBe("kami");
    expect(f.store.getState().chats.kami?.loaded).toBe(true);

    await f.store.actions.selectBot("helper");
    expect(f.store.getState().selectedBot).toBe("helper");

    const opensBeforeDrop = f.calls.filter((c) => c.op === "chat.open" && c.params.bot === "kami").length;
    f.status("closed");
    expect(f.store.getState().chats.kami?.stale).toBe(true);

    f.setBots([botRow("kami", true)]);
    f.status("open");
    await tick();
    await tick();

    const s = f.store.getState();
    expect(s.selectedBot).toBe("kami");
    expect(s.chats.kami?.stale).toBe(false);
    expect(f.calls.filter((c) => c.op === "chat.open" && c.params.bot === "kami").length).toBe(opensBeforeDrop + 1);
    f.store.dispose();
  });
});

describe("main chat interrupt() failure visibility (#4224)", () => {
  it("sets lastError and appends a visible system note in the main chat when Stop fails", async () => {
    const f = fixture({ failInterrupt: "bridge is not connected" });
    await f.store.actions.init();
    expect(f.store.getState().selectedBot).toBe("kami");

    await f.store.actions.interrupt();
    const s = f.store.getState();
    expect(s.lastError).toBe("bridge is not connected");
    const notes = (s.chats.kami?.items ?? []).filter((i) => i.kind === "system").map((i) => i.text);
    expect(notes).toContain(t("chat.stopFailed", { error: "bridge is not connected" }));
    f.store.dispose();
  });

  it("writes the failure note to the interrupted bot's main chat without hijacking navigation", async () => {
    const f = fixture({ failInterrupt: "gateway down" });
    await f.store.actions.init();
    const stop = f.store.actions.interrupt();
    await f.store.actions.selectBot("helper");
    await stop;

    const s = f.store.getState();
    expect(s.selectedBot).toBe("helper");
    const kamiNotes = (s.chats.kami?.items ?? []).filter((i) => i.kind === "system").map((i) => i.text);
    expect(kamiNotes).toContain(t("chat.stopFailed", { error: "gateway down" }));
    expect((s.chats.helper?.items ?? []).filter((i) => i.kind === "system")).toHaveLength(0);
    f.store.dispose();
  });
});
