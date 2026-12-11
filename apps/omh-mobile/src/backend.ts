// The page's one door to the Rust side (src-tauri/src/lib.rs). In a plain browser (no Tauri) the page runs against
// the browser mock instead (mock.ts), so the screens can be looked at with `pnpm dev`.

import type { ConfigView, Link, MobileStatus, Probe } from "./types";

/** What the terminal opens: omh's mobile session, or the Hermes Agent TUI (lib.rs SessionKind). */
export type SessionKind = "omh" | "hermes";

export interface Backend {
  readonly kind: "tauri" | "mock";
  configGet(): Promise<ConfigView>;
  configSet(link: Link): Promise<ConfigView>;
  publicKey(): Promise<string>;
  connectProbe(): Promise<Probe>;
  pinHostKey(fingerprint: string): Promise<ConfigView>;
  status(): Promise<MobileStatus>;
  widgetSnapshotSave(status: MobileStatus): Promise<void>;
  sessionOpen(kind: SessionKind, cols: number, rows: number, onData: (bytes: Uint8Array) => void, onExit: (code: number | null) => void): Promise<number>;
  sessionWrite(id: number, data: Uint8Array): Promise<void>;
  sessionResize(id: number, cols: number, rows: number): Promise<void>;
  sessionClose(id: number): Promise<void>;
}

class TauriBackend implements Backend {
  readonly kind = "tauri" as const;
  private core = () => import("@tauri-apps/api/core");
  private async call<T>(cmd: string, args?: Record<string, unknown>): Promise<T> {
    const { invoke } = await this.core();
    return invoke<T>(cmd, args);
  }
  configGet() {
    return this.call<ConfigView>("config_get");
  }
  configSet(link: Link) {
    return this.call<ConfigView>("config_set", { link });
  }
  publicKey() {
    return this.call<string>("public_key");
  }
  connectProbe() {
    return this.call<Probe>("connect_probe");
  }
  pinHostKey(fingerprint: string) {
    return this.call<ConfigView>("pin_host_key", { fingerprint });
  }
  status() {
    return this.call<MobileStatus>("status");
  }
  async widgetSnapshotSave(status: MobileStatus) {
    await this.call("widget_snapshot_save", { status });
  }
  async sessionOpen(kind: SessionKind, cols: number, rows: number, onData: (b: Uint8Array) => void, onExit: (c: number | null) => void) {
    const { invoke, Channel } = await this.core();
    const data = new Channel<ArrayBuffer>();
    data.onmessage = (b) => onData(new Uint8Array(b));
    const exit = new Channel<number | null>();
    exit.onmessage = (c) => onExit(c);
    return invoke<number>("session_open", { kind, cols, rows, onData: data, onExit: exit });
  }
  async sessionWrite(id: number, data: Uint8Array) {
    await this.call("session_write", { id, data: Array.from(data) });
  }
  async sessionResize(id: number, cols: number, rows: number) {
    await this.call("session_resize", { id, cols, rows });
  }
  async sessionClose(id: number) {
    await this.call("session_close", { id });
  }
}

export const inTauri = typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;

let chosen: Promise<Backend> | null = null;

export function backend(): Promise<Backend> {
  chosen ??= inTauri ? Promise.resolve(new TauriBackend()) : import("./mock").then((m) => m.mockBackend(new URLSearchParams(location.search)));
  return chosen;
}
