// One local check per component, regardless of the number of bots or surfaces showing it.
// Load cached results only after the bridge identifies this installation. Inspect never uses the network.
import { useEffect, useSyncExternalStore } from "react";
import { remoteOnly, useServerMode } from "../app/remote";
import type { ComponentUpdate, OpMap } from "../lib/protocol";
import { getStore } from "../state/store";

export const components = ["omh", "hermes"] as const;
export type ComponentId = (typeof components)[number];
type Request = OpMap["updates.component"]["params"];
type Mode = Request["mode"];
type Surface = "sidebar" | "settings";
type Success = ComponentUpdate & { checkedAt: number };
type Cache = { background: boolean; dismissed?: string; last?: Success; failed?: boolean };
export type ComponentRow = ComponentUpdate & {
  checkedAt: number | null;
  stale: boolean;
  checking: boolean;
  background: boolean;
  visible: boolean;
};
const empty: ComponentRow = {
  installed: null, available: null, status: "unchecked", source: "unknown",
  checkedAt: null, stale: false, checking: false, background: false, visible: false,
};
const initial = { omh: empty, hermes: empty };
const DAY = 24 * 60 * 60 * 1000;
const HOUR = 60 * 60 * 1000;
const key = (id: ComponentId) => "omher.components.v1." + id;

export function componentReleaseUrl(id: ComponentId, version: string | null): string {
  const repo = id === "omh" ? "rlaope/oh-my-hermes" : "NousResearch/hermes-agent";
  return "https://github.com/" + repo + "/releases" + (version ? "/tag/v" + encodeURIComponent(version) : "");
}

function read(storage: Storage | null, id: ComponentId): Cache {
  try {
    const data = JSON.parse(storage?.getItem(key(id)) ?? "null");
    const last = data?.last;
    const valid = last && (last.status === "available" || last.status === "current") &&
      typeof last.available === "string" && /^\d+\.\d+\.\d+$/.test(last.available) &&
      Number.isFinite(last.checkedAt) && last.checkedAt > 0;
    return {
      background: data?.background === true,
      dismissed: typeof data?.dismissed === "string" ? data.dismissed : undefined,
      last: valid ? last : undefined,
      failed: data?.failed === true,
    };
  } catch {
    return { background: false };
  }
}

export function createComponentUpdates(request: (params: Request) => Promise<ComponentUpdate>, storage: Storage | null, now = Date.now) {
  const cache = { omh: read(storage, "omh"), hermes: read(storage, "hermes") };
  const retryAt = { omh: 0, hermes: 0 };
  const listeners = new Set<() => void>();
  let rows = initial;
  const publish = (id: ComponentId, row: ComponentRow) => {
    const prefs = cache[id];
    rows = { ...rows, [id]: { ...row, background: prefs.background,
      visible: row.status === "available" && !row.stale && row.available !== prefs.dismissed } };
    try {
      storage?.setItem(key(id), JSON.stringify(prefs));
    } catch { /* Keep this session's choices if storage is unavailable. */ }
    for (const listener of listeners) listener();
  };

  const run = async (component: ComponentId, mode: Mode) => {
    if (rows[component].checking) return;
    const prefs = cache[component];
    if (mode === "background" && !prefs.background) return;
    publish(component, { ...rows[component], checking: true });
    let result: ComponentUpdate;
    try {
      result = await request({ component, mode });
    } catch {
      const row = rows[component];
      result = { status: "failed", installed: row.installed, source: row.source, available: null };
    }
    if (mode === "background" && !prefs.background) {
      publish(component, { ...rows[component], checking: false });
      return;
    }
    if (result.status === "available" || result.status === "current") {
      prefs.last = { ...result, checkedAt: now() };
      prefs.failed = false;
      retryAt[component] = 0;
    } else if (result.status === "missing") {
      delete prefs.last;
      prefs.failed = false;
    } else if (result.status === "failed") {
      prefs.failed = true;
      retryAt[component] = now() + HOUR;
    }
    const last = prefs.last;
    const same = last && last.installed === result.installed && last.source === result.source;
    const age = last ? now() - last.checkedAt : Infinity;
    const reuse = mode === "inspect" && result.status === "unchecked" && same && !prefs.failed && age >= 0 && age < DAY;
    const status = reuse ? last.status : result.status;
    const stale = !!last && status !== "available" && status !== "current";
    publish(component, {
      ...empty, ...result, status, available: result.available ?? last?.available ?? null,
      checkedAt: last?.checkedAt ?? null, stale,
    });
  };

  const tick = async (id: ComponentId) => {
    const row = rows[id];
    if (row.checking) return;
    const age = row.checkedAt == null ? Infinity : now() - row.checkedAt;
    if (age >= 0 && age < DAY && !row.stale) return;
    if (row.checkedAt && !row.stale) publish(id, { ...row, status: "unchecked", stale: true });
    if (cache[id].background && now() >= retryAt[id]) await run(id, "background");
  };

  return {
    subscribe(listener: () => void) {
      listeners.add(listener);
      return () => { listeners.delete(listener); };
    },
    get: () => rows,
    async inspect(id: ComponentId, surface: Surface = "settings") {
      // A fresh chat has no notice to restore. Defer even the local inspection until General is opened.
      if (surface === "sidebar" && !cache[id].background && !cache[id].last) return;
      await run(id, "inspect");
      await tick(id);
    },
    tick,
    check: (id: ComponentId) => run(id, "manual"),
    dismiss(id: ComponentId) {
      cache[id].dismissed = rows[id].available ?? undefined;
      publish(id, rows[id]);
    },
    async background(id: ComponentId, enabled: boolean) {
      cache[id].background = enabled;
      publish(id, rows[id]);
      if (enabled) await tick(id);
    },
  };
}

let one: ReturnType<typeof createComponentUpdates> | undefined;
function controller() {
  if (!one) {
    let storage: Storage | null = null;
    try { storage = window.localStorage; } catch { /* No persistence. */ }
    one = createComponentUpdates((params) => getStore().actions.componentUpdate(params), storage);
  }
  return one;
}

export const checkComponent = (id: ComponentId) => controller().check(id);
export const dismissComponent = (id: ComponentId) => controller().dismiss(id);
export const setBackground = (id: ComponentId, enabled: boolean) => controller().background(id, enabled);

export function useComponentUpdates(surface: Surface = "sidebar") {
  const local = useServerMode().mode === "local";
  const ctl = controller();
  const store = getStore();
  const connected = useSyncExternalStore(store.subscribe, () => store.getState().conn === "open", () => false);
  useEffect(() => {
    if (!local || !connected) return;
    for (const id of components) void ctl.inspect(id, surface);
    if (surface !== "sidebar") return;
    const timer = setInterval(() => {
      if (!remoteOnly()) for (const id of components) void ctl.tick(id);
    }, HOUR);
    return () => clearInterval(timer);
  }, [local, connected, ctl, surface]);
  const rows = useSyncExternalStore(ctl.subscribe, ctl.get, ctl.get);
  return local ? rows : initial;
}
