import { expect, it } from "vitest";
import { createStore, initialState, reduce, type BridgeLike } from "./store";
import type { BridgeEvent, ModelOptions } from "../lib/protocol";

const OPTS_V1: ModelOptions = {
  providers: [{ slug: "openrouter", name: "OpenRouter", models: ["m1"] }],
  current: { model: "m1", provider: "openrouter", reasoning: "high" },
  reasoning_levels: ["low", "high"],
};

const OPTS_V2: ModelOptions = {
  providers: [
    { slug: "openrouter", name: "OpenRouter", models: ["m1"] },
    { slug: "openai-api", name: "OpenAI", models: ["gpt-5"] },
  ],
  current: { model: "gpt-5", provider: "openai-api", reasoning: "high" },
  reasoning_levels: ["low", "high"],
};

it("reducer drops cached models[bot] on bot.restarted(ok: true) and keeps it on ok: false", () => {
  const s0 = { ...initialState(), models: { kami: OPTS_V1, friren: OPTS_V1 } };
  const sFail = reduce(s0, { type: "event", ev: { event: "bot.restarted", bot: "kami", ok: false } as BridgeEvent, now: 1 });
  expect(sFail.models.kami).toEqual(OPTS_V1);

  const sOk = reduce(s0, { type: "event", ev: { event: "bot.restarted", bot: "kami", ok: true } as BridgeEvent, now: 2 });
  expect(sOk.models.kami).toBeUndefined();
  expect(sOk.models.friren).toEqual(OPTS_V1);
});

it("reducer preserves referential identity when models refresh returns identical options", () => {
  const s0 = reduce(initialState(), { type: "models", bot: "kami", options: OPTS_V1 });
  const copy: ModelOptions = JSON.parse(JSON.stringify(OPTS_V1));
  const s1 = reduce(s0, { type: "models", bot: "kami", options: copy });
  expect(s1).toBe(s0);
  expect(s1.models.kami).toBe(s0.models.kami);

  const s2 = reduce(s1, { type: "models", bot: "kami", options: OPTS_V2 });
  expect(s2).not.toBe(s1);
  expect(s2.models.kami).toBe(OPTS_V2);
});

it("refreshes models.options for the selected bot after bot.restarted(ok: true)", async () => {
  let emit!: (e: BridgeEvent) => void;
  let version = 1;
  const bridge: BridgeLike = {
    connect: async () => {},
    onAny: (h) => {
      emit = h;
      return () => {};
    },
    onStatus: () => () => {},
    request: (async (op: string) => {
      if (op === "hello") return { bridge: "mock", version: "test", hermes: { home: "/scratch" } };
      if (op === "bots.list")
        return {
          bots: [
            { name: "kami", display_name: "Kami", is_default: false, model: "m1", provider: "openrouter", description: "", status: "online", running: false },
            { name: "friren", display_name: "Friren", is_default: false, model: "m1", provider: "openrouter", description: "", status: "online", running: false },
          ],
        };
      if (op === "chat.open") return { session_id: "s1", messages: [], running: false, model: "m1", provider: "openrouter", reasoning: "high" };
      if (op === "elsewhere.list") return { sessions: [] };
      if (op === "routines.list") return { routines: [] };
      if (op === "automations.list") return { automations: [] };
      if (op === "thread.list") return { threads: [] };
      if (op === "models.options") return version === 1 ? OPTS_V1 : OPTS_V2;
      return {};
    }) as BridgeLike["request"],
  };

  const store = createStore(bridge);
  await store.actions.init();
  await new Promise((r) => setTimeout(r, 30));
  expect(store.getState().models.kami?.providers.map((p) => p.slug)).toEqual(["openrouter"]);

  version = 2;
  emit({ event: "bot.restarted", bot: "kami", ok: true } as BridgeEvent);
  await new Promise((r) => setTimeout(r, 30));
  expect(store.getState().models.kami?.providers.map((p) => p.slug)).toEqual(["openrouter", "openai-api"]);
});

it("drops stale out-of-order loadModels replies and pre-restart in-flight replies", async () => {
  let emit!: (e: BridgeEvent) => void;
  const pending: Array<(v: ModelOptions) => void> = [];
  const bridge: BridgeLike = {
    connect: async () => {},
    onAny: (h) => {
      emit = h;
      return () => {};
    },
    onStatus: () => () => {},
    request: (async (op: string) => {
      if (op === "hello") return { bridge: "mock", version: "test", hermes: { home: "/scratch" } };
      if (op === "bots.list")
        return {
          bots: [
            { name: "kami", display_name: "Kami", is_default: false, model: "m1", provider: "openrouter", description: "", status: "online", running: false },
            { name: "friren", display_name: "Friren", is_default: false, model: "m1", provider: "openrouter", description: "", status: "online", running: false },
          ],
        };
      if (op === "chat.open") return { session_id: "s1", messages: [], running: false, model: "m1", provider: "openrouter", reasoning: "high" };
      if (op === "elsewhere.list") return { sessions: [] };
      if (op === "routines.list") return { routines: [] };
      if (op === "automations.list") return { automations: [] };
      if (op === "thread.list") return { threads: [] };
      if (op === "models.options")
        return await new Promise<ModelOptions>((resolve) => {
          pending.push(resolve);
        });
      return {};
    }) as BridgeLike["request"],
  };

  const store = createStore(bridge);
  const initP = store.actions.init();
  await new Promise((r) => setTimeout(r, 20));
  // Resolve initial loadModels for kami
  pending.shift()!(OPTS_V1);
  await initP;

  // Start two overlapping loads; second resolves first with V2, first resolves later with stale V1
  const req1 = store.actions.loadModels("kami");
  const req2 = store.actions.loadModels("kami");
  expect(pending.length).toBe(2);
  const [resolve1, resolve2] = [pending.shift()!, pending.shift()!];
  resolve2(OPTS_V2);
  await req2;
  expect(store.getState().models.kami).toEqual(OPTS_V2);

  resolve1(OPTS_V1);
  await req1;
  expect(store.getState().models.kami).toEqual(OPTS_V2);

  // An in-flight loadModels for a non-selected bot must be dropped if bot.restarted(ok: true) arrives before it resolves
  const reqFriren = store.actions.loadModels("friren");
  expect(pending.length).toBe(1);
  const resolveFriren = pending.shift()!;
  emit({ event: "bot.restarted", bot: "friren", ok: true } as BridgeEvent);
  resolveFriren(OPTS_V1);
  await reqFriren;
  expect(store.getState().models.friren).toBeUndefined();
});

it("loadModels with maxAgeMs skips fresh fetches, coalesces in-flight, and invalidates on bot.restarted", async () => {
  let emit!: (e: BridgeEvent) => void;
  let calls = 0;
  let clock = 1_000;
  const bridge: BridgeLike = {
    connect: async () => {},
    onAny: (h) => {
      emit = h;
      return () => {};
    },
    onStatus: () => () => {},
    request: (async (op: string) => {
      if (op === "hello") return { bridge: "mock", version: "test", hermes: { home: "/scratch" } };
      if (op === "bots.list")
        return {
          bots: [{ name: "kami", display_name: "Kami", is_default: false, model: "m1", provider: "openrouter", description: "", status: "online", running: false }],
        };
      if (op === "chat.open") return { session_id: "s1", messages: [], running: false, model: "m1", provider: "openrouter", reasoning: "high" };
      if (op === "elsewhere.list") return { sessions: [] };
      if (op === "routines.list") return { routines: [] };
      if (op === "automations.list") return { automations: [] };
      if (op === "thread.list") return { threads: [] };
      if (op === "models.options") {
        calls += 1;
        return calls === 1 ? OPTS_V1 : OPTS_V2;
      }
      return {};
    }) as BridgeLike["request"],
  };

  const store = createStore(bridge, { now: () => clock });
  await store.actions.init();
  expect(calls).toBe(1);

  // Within maxAgeMs: picker reopen must not queue another models.options onto Hermes' serial lane
  clock += 5_000;
  await store.actions.loadModels("kami", { maxAgeMs: 60_000 });
  expect(calls).toBe(1);

  // Past maxAgeMs: stale cache refreshes
  clock += 60_000;
  await store.actions.loadModels("kami", { maxAgeMs: 60_000 });
  expect(calls).toBe(2);
  expect(store.getState().models.kami).toEqual(OPTS_V2);

  // bot.restarted(ok: true) clears freshness and immediately refreshes selected bot
  emit({ event: "bot.restarted", bot: "kami", ok: true } as BridgeEvent);
  await new Promise((r) => setTimeout(r, 20));
  expect(calls).toBe(3);
});
