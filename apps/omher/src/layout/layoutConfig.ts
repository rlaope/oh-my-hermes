// Shape by Asking: typed layout schema, pure validator/normalizer (mirroring src-tauri/src/layout.rs),
// and shared live React hook subscribing to Tauri's `omher-layout-changed` event.
import { useEffect, useSyncExternalStore } from "react";

export type LayoutView = "default" | "kanban" | "focus-terminals" | "lead";

export interface LeadConfig {
  pinnedBot?: string;
  multiBotScope: "all-tracked-local" | "lead-only";
  openTarget: "peek" | "replace";
  peekWidth: number;
  quietThreadToasts: boolean;
  untrackedSpaces: string[];
  untrackedBots: string[];
}

export const DEFAULT_LEAD: LeadConfig = {
  multiBotScope: "all-tracked-local", openTarget: "peek", peekWidth: 400,
  quietThreadToasts: true, untrackedSpaces: [], untrackedBots: [],
};

export function validLeadBot(id: string): boolean {
  return /^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}(?::[a-zA-Z0-9][a-zA-Z0-9_-]{0,63})?$/.test(id);
}

function leadPreferences(raw: unknown): LeadConfig | null {
  const rec = asRecord(raw);
  if (!rec || Object.keys(rec).some(k => k !== "pinnedBot" && !Object.hasOwn(DEFAULT_LEAD, k))) return null;
  const p = { ...DEFAULT_LEAD, ...rec };
  const validList = (list: unknown, cap: number, valid: (id: string) => boolean) =>
    Array.isArray(list) && list.length <= cap && list.every(id => typeof id === "string" && valid(id));
  if ((rec.pinnedBot != null && (typeof rec.pinnedBot !== "string" || !validLeadBot(rec.pinnedBot))) ||
      !["all-tracked-local", "lead-only"].includes(p.multiBotScope) || !["peek", "replace"].includes(p.openTarget) ||
      !Number.isInteger(p.peekWidth) || p.peekWidth < 320 || p.peekWidth > 640 || typeof p.quietThreadToasts !== "boolean" ||
      !validList(p.untrackedBots, 64, validLeadBot) ||
      !validList(p.untrackedSpaces, 128, id => /^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$/.test(id))) return null;
  if (rec.pinnedBot == null) delete p.pinnedBot;
  return p;
}
export type KanbanColumn = "working" | "needs_you" | "done";
export type SidebarMode = "classic" | "spaces-agents";

export interface QuickLink {
  label: string;
  url: string;
}

export interface TopBarConfig {
  enabled: boolean;
  showWorkingCount: boolean;
  showCpu: boolean;
  showDisk: boolean;
  title?: string;
  quickLinks: QuickLink[];
}

export interface SidebarConfig {
  hidden: boolean;
  compact: boolean;
  width?: number;
  mode: SidebarMode;
  rail: boolean;
}

export interface KanbanConfig {
  columns: KanbanColumn[];
}

export interface LayoutConfig {
  version: 1;
  view: LayoutView;
  lead?: LeadConfig;
  topBar: TopBarConfig;
  sidebar: SidebarConfig;
  kanban: KanbanConfig;
  accent?: string;
  zoom?: number;
}

export interface LayoutState {
  config: LayoutConfig;
  custom: boolean;
  path: string;
  error: string | null;
}

export const LAYOUT_EVENT = "omher-layout-changed";
export const SIDEBAR_MIN = 180;
export const SIDEBAR_MAX = 480;
export const LAYOUT_ZOOM_MIN = 0.75;
export const LAYOUT_ZOOM_MAX = 1.25;
export const MAX_QUICK_LINKS = 12;
export const MAX_LABEL_LEN = 48;
export const MAX_TITLE_LEN = 80;

const VALID_VIEWS = new Set<LayoutView>(["default", "kanban", "focus-terminals", "lead"]);
const VALID_COLUMNS = new Set<KanbanColumn>(["working", "needs_you", "done"]);
const VALID_SIDEBAR_MODES = new Set<SidebarMode>(["classic", "spaces-agents"]);
const DEFAULT_COLUMNS: readonly KanbanColumn[] = ["working", "needs_you", "done"];
const ACCENT_RE = /^#[0-9a-fA-F]{6}$/;

export function defaultLayoutConfig(): LayoutConfig {
  return {
    version: 1,
    view: "default",
    topBar: {
      enabled: false,
      showWorkingCount: true,
      showCpu: true,
      showDisk: true,
      quickLinks: [],
    },
    sidebar: {
      hidden: false,
      compact: false,
      mode: "classic",
      rail: false,
    },
    kanban: {
      columns: [...DEFAULT_COLUMNS],
    },
  };
}

export const DEFAULT_LAYOUT: LayoutConfig = defaultLayoutConfig();

export const DEFAULT_LAYOUT_STATE: LayoutState = {
  config: DEFAULT_LAYOUT,
  custom: false,
  path: "~/.omher/layout.json",
  error: null,
};

function cleanLine(raw: string, maxChars: number): string {
  // Replace ASCII control chars with spaces, collapse whitespace, trim, cap chars.
  // eslint-disable-next-line no-control-regex
  const collapsed = raw.replace(/[\u0000-\u001f\u007f]+/g, " ").replace(/\s+/g, " ").trim();
  return Array.from(collapsed).slice(0, maxChars).join("");
}

/** Validate a 6-digit hex color (`^#[0-9a-fA-F]{6}$`). */
export function isValidAccent(value: string): boolean {
  return ACCENT_RE.test(value);
}

/** Validate a quickLink URL: `http://`, `https://`, or `omher://` only, no whitespace/control chars or creds. */
export function isValidQuickLinkUrl(url: string): boolean {
  if (!url || url.length > 2048) return false;
  // eslint-disable-next-line no-control-regex
  if (/[\s\u0000-\u001f\u007f]/.test(url)) return false;
  if (url.startsWith("https://") || url.startsWith("http://")) {
    const rest = url.slice(url.indexOf("://") + 3);
    const host = rest.split(/[/?#]/, 1)[0] ?? "";
    return host.length > 0 && !host.includes("@") && !host.includes("\\");
  }
  if (url.startsWith("omher://")) {
    const rest = url.slice("omher://".length);
    const head = rest.split(/[/?#]/, 1)[0] ?? "";
    return head.length > 0 && !rest.includes("\\") && !rest.includes("..");
  }
  return false;
}

function asRecord(v: unknown): Record<string, unknown> | null {
  return v !== null && typeof v === "object" && !Array.isArray(v) ? (v as Record<string, unknown>) : null;
}

/**
 * Pure validator + normalizer mirroring `src-tauri/src/layout.rs`.
 * Always returns a usable `config` (falling back to defaults on error) plus `error: string | null`.
 */
export function normalizeLayoutConfig(raw: unknown): { config: LayoutConfig; error: string | null } {
  const obj = asRecord(raw);
  if (!obj) {
    return { config: defaultLayoutConfig(), error: "layout must be a JSON object" };
  }

  // version
  const versionRaw = obj.version === undefined ? 1 : obj.version;
  if (versionRaw !== 1) {
    return { config: defaultLayoutConfig(), error: `unsupported layout version ${String(versionRaw)} (expected 1)` };
  }

  // view
  let view: LayoutView = "default";
  if (obj.view !== undefined) {
    if (typeof obj.view !== "string" || !VALID_VIEWS.has(obj.view as LayoutView)) {
      return { config: defaultLayoutConfig(), error: `invalid view '${String(obj.view)}'` };
    }
    view = obj.view as LayoutView;
  }

  // accent
  let accent: string | undefined;
  if (obj.accent !== undefined && obj.accent !== null) {
    if (typeof obj.accent !== "string") {
      return { config: defaultLayoutConfig(), error: "accent must be a hex color string" };
    }
    const trimmed = obj.accent.trim();
    if (trimmed.length > 0) {
      if (!isValidAccent(trimmed)) {
        return { config: defaultLayoutConfig(), error: `invalid accent color '${trimmed}' (expected #RRGGBB)` };
      }
      accent = trimmed;
    }
  }

  // zoom
  let zoom: number | undefined;
  if (obj.zoom !== undefined && obj.zoom !== null) {
    if (typeof obj.zoom !== "number" || !Number.isFinite(obj.zoom)) {
      return { config: defaultLayoutConfig(), error: "zoom must be a finite number (0.75..1.25)" };
    }
    zoom = Math.round(Math.min(LAYOUT_ZOOM_MAX, Math.max(LAYOUT_ZOOM_MIN, obj.zoom)) * 100) / 100;
  }

  // topBar
  const topBarObj = obj.topBar === undefined ? {} : asRecord(obj.topBar);
  if (!topBarObj) {
    return { config: defaultLayoutConfig(), error: "topBar must be an object" };
  }
  const topBar: TopBarConfig = {
    enabled: typeof topBarObj.enabled === "boolean" ? topBarObj.enabled : false,
    showWorkingCount: typeof topBarObj.showWorkingCount === "boolean" ? topBarObj.showWorkingCount : true,
    showCpu: typeof topBarObj.showCpu === "boolean" ? topBarObj.showCpu : true,
    showDisk: typeof topBarObj.showDisk === "boolean" ? topBarObj.showDisk : true,
    quickLinks: [],
  };
  if (topBarObj.title !== undefined && topBarObj.title !== null) {
    if (typeof topBarObj.title !== "string") {
      return { config: defaultLayoutConfig(), error: "topBar.title must be a string" };
    }
    const cleaned = cleanLine(topBarObj.title, MAX_TITLE_LEN);
    if (cleaned) topBar.title = cleaned;
  }
  if (topBarObj.quickLinks !== undefined) {
    if (!Array.isArray(topBarObj.quickLinks)) {
      return { config: defaultLayoutConfig(), error: "topBar.quickLinks must be an array" };
    }
    if (topBarObj.quickLinks.length > MAX_QUICK_LINKS) {
      return { config: defaultLayoutConfig(), error: `too many quickLinks (max ${MAX_QUICK_LINKS})` };
    }
    for (const item of topBarObj.quickLinks) {
      const rec = asRecord(item);
      if (!rec || typeof rec.label !== "string" || typeof rec.url !== "string") {
        return { config: defaultLayoutConfig(), error: "each quickLink requires string label and url" };
      }
      const label = cleanLine(rec.label, MAX_LABEL_LEN);
      if (!label) {
        return { config: defaultLayoutConfig(), error: "quickLink label must not be empty" };
      }
      const url = rec.url.trim();
      if (!isValidQuickLinkUrl(url)) {
        return { config: defaultLayoutConfig(), error: `invalid quickLink url '${url}' (allowed: http://, https://, omher://)` };
      }
      topBar.quickLinks.push({ label, url });
    }
  }

  // sidebar
  const sideObj = obj.sidebar === undefined ? {} : asRecord(obj.sidebar);
  if (!sideObj) {
    return { config: defaultLayoutConfig(), error: "sidebar must be an object" };
  }
  let sidebarMode: SidebarMode = "classic";
  if (sideObj.mode !== undefined) {
    if (typeof sideObj.mode !== "string" || !VALID_SIDEBAR_MODES.has(sideObj.mode as SidebarMode)) {
      return { config: defaultLayoutConfig(), error: `invalid sidebar.mode '${String(sideObj.mode)}'` };
    }
    sidebarMode = sideObj.mode as SidebarMode;
  }
  const sidebar: SidebarConfig = {
    hidden: typeof sideObj.hidden === "boolean" ? sideObj.hidden : false,
    compact: typeof sideObj.compact === "boolean" ? sideObj.compact : false,
    mode: sidebarMode,
    rail: typeof sideObj.rail === "boolean" ? sideObj.rail : false,
  };
  if (sideObj.width !== undefined && sideObj.width !== null) {
    if (typeof sideObj.width !== "number" || !Number.isFinite(sideObj.width)) {
      return { config: defaultLayoutConfig(), error: "sidebar.width must be a finite number" };
    }
    sidebar.width = Math.min(SIDEBAR_MAX, Math.max(SIDEBAR_MIN, Math.round(sideObj.width)));
  }

  // kanban
  const kanbanObj = obj.kanban === undefined ? {} : asRecord(obj.kanban);
  if (!kanbanObj) {
    return { config: defaultLayoutConfig(), error: "kanban must be an object" };
  }
  let columns: KanbanColumn[] = [...DEFAULT_COLUMNS];
  if (kanbanObj.columns !== undefined) {
    if (!Array.isArray(kanbanObj.columns)) {
      return { config: defaultLayoutConfig(), error: "kanban.columns must be an array" };
    }
    const seen = new Set<KanbanColumn>();
    const deduped: KanbanColumn[] = [];
    for (const col of kanbanObj.columns) {
      if (typeof col !== "string" || !VALID_COLUMNS.has(col as KanbanColumn)) {
        return { config: defaultLayoutConfig(), error: `invalid kanban column '${String(col)}'` };
      }
      if (!seen.has(col as KanbanColumn)) {
        seen.add(col as KanbanColumn);
        deduped.push(col as KanbanColumn);
      }
    }
    if (deduped.length > 0) columns = deduped;
  }

  const lead = obj.lead == null ? undefined : leadPreferences(obj.lead);
  if (lead === null) return { config: defaultLayoutConfig(), error: "invalid lead preferences" };
  const config: LayoutConfig = {
    ...(lead ? { lead } : {}),
    version: 1,
    view,
    topBar,
    sidebar,
    kanban: { columns },
    ...(accent ? { accent } : {}),
    ...(zoom !== undefined ? { zoom } : {}),
  };
  return { config, error: null };
}

function normalizeStatePayload(raw: unknown): LayoutState {
  const rec = asRecord(raw);
  if (!rec) return DEFAULT_LAYOUT_STATE;
  const path = typeof rec.path === "string" && rec.path ? rec.path : DEFAULT_LAYOUT_STATE.path;
  const custom = Boolean(rec.custom);
  const incomingError = typeof rec.error === "string" && rec.error ? rec.error : null;
  const checked = normalizeLayoutConfig(rec.config);
  return {
    config: checked.config,
    custom,
    path,
    error: incomingError ?? checked.error,
  };
}

// ---------------------------------------------------------------------------------------------
// Shared external store + Tauri IPC bridge (graceful no-op in plain browser)
// ---------------------------------------------------------------------------------------------

function inTauri(): boolean {
  return typeof window !== "undefined" && Boolean((window as unknown as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__);
}

let state: LayoutState = DEFAULT_LAYOUT_STATE;
let started = false;
let stateVersion = 0;
const subs = new Set<() => void>();

function emitState(next: LayoutState): void {
  stateVersion += 1;
  state = next;
  for (const fn of subs) fn();
}

function subscribe(fn: () => void): () => void {
  subs.add(fn);
  return () => subs.delete(fn);
}

/** Start initial read + live event subscription. Optional loaders allow deterministic unit testing. */
export function ensureLayoutStarted(loaders?: {
  read?: () => Promise<LayoutState>;
  listen?: (cb: (payload: LayoutState) => void) => Promise<unknown>;
}): void {
  if (started) return;
  started = true;
  if (!loaders && !inTauri()) return;
  const readStartVersion = stateVersion;
  const startListen = loaders?.listen
    ? loaders.listen((payload) => emitState(normalizeStatePayload(payload)))
    : import("@tauri-apps/api/event").then(({ listen }) =>
        listen<LayoutState>(LAYOUT_EVENT, (ev) => {
          emitState(normalizeStatePayload(ev.payload));
        }),
      );
  void startListen.catch(() => {});
  const startRead = loaders?.read
    ? loaders.read()
    : import("@tauri-apps/api/core").then(({ invoke }) => invoke<LayoutState>("layout_read"));
  void startRead
    .then((res) => {
      // Never let a slow initial read overwrite a newer omher-layout-changed event or user write/reset.
      if (stateVersion !== readStartVersion) return;
      emitState(normalizeStatePayload(res));
    })
    .catch(() => {
      /* older shell without layout commands: keep default */
    });
}

/** Validate and save a new layout config (atomic write in Tauri; in-memory update in plain browser). */
export async function writeLayout(next: LayoutConfig): Promise<LayoutState> {
  if (state.error) return state; // A fallback is for display only. Reset is the explicit way to discard the file.
  const checked = normalizeLayoutConfig(next);
  if (checked.error) {
    throw new Error(checked.error);
  }
  if (inTauri()) {
    const { invoke } = await import("@tauri-apps/api/core");
    const res = await invoke<LayoutState>("layout_write", { config: checked.config });
    const normalized = normalizeStatePayload(res);
    emitState(normalized);
    return normalized;
  }
  const local: LayoutState = {
    config: checked.config,
    custom: true,
    path: state.path,
    error: null,
  };
  emitState(local);
  return local;
}

/** Remove `~/.omher/layout.json` and restore defaults. */
export async function resetLayout(): Promise<LayoutState> {
  if (inTauri()) {
    const { invoke } = await import("@tauri-apps/api/core");
    const res = await invoke<LayoutState>("layout_reset");
    const normalized = normalizeStatePayload(res);
    emitState(normalized);
    return normalized;
  }
  const local: LayoutState = {
    config: defaultLayoutConfig(),
    custom: false,
    path: state.path,
    error: null,
  };
  emitState(local);
  return local;
}

/** Write `~/.omher/LAYOUT_AGENTS.md` (returns written path, or fallback display path in plain browser). */
export async function writeLayoutGuide(): Promise<string> {
  if (inTauri()) {
    const { invoke } = await import("@tauri-apps/api/core");
    return invoke<string>("layout_write_guide");
  }
  return "~/.omher/LAYOUT_AGENTS.md";
}

/** Read current layout snapshot synchronously (useful for tests). */
export function getLayoutSnapshot(): LayoutState {
  return state;
}

/** Shared hook subscribing to live layout config changes from `~/.omher/layout.json`. */
export function useLayoutConfig() {
  const snap = useSyncExternalStore(subscribe, () => state, () => state);
  useEffect(() => {
    ensureLayoutStarted();
  }, []);
  return {
    ...snap,
    writeLayout,
    resetLayout,
    writeGuide: writeLayoutGuide,
  };
}

/** Tests: reset shared store state. */
export function resetLayoutStoreForTest(): void {
  state = DEFAULT_LAYOUT_STATE;
  started = false;
  stateVersion = 0;
  subs.clear();
}
