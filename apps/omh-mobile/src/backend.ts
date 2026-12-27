// The page's one door to the Rust side (src-tauri/src/lib.rs). In a plain browser (no Tauri) the page runs against
// the browser mock instead (mock.ts), so the screens can be looked at with `pnpm dev`.

import type { Code, ConfigView, Link, MobileStatus, Probe } from "./types";

export interface Backend {
  readonly kind: "tauri" | "mock";
  configGet(): Promise<ConfigView>;
  publicKey(): Promise<string>;
  /** The phone asks for the fingerprint or screen lock, under this title. */
  unlock(title: string): Promise<void>;
  /** Another key in place of one that is lost; one that opens stays. */
  renewKey(): Promise<string>;
  readCode(text: string): Promise<Code>;
  /** With a code, only a computer that shows one of its fingerprints is let through. */
  connectProbe(link: Link, code: string[] | null): Promise<Probe>;
  pinHostKey(link: Link, fingerprint: string): Promise<ConfigView>;
  status(): Promise<MobileStatus>;
  widgetSnapshotSave(status: MobileStatus): Promise<void>;
  forgetComputer(): Promise<ConfigView>;
}

class TauriBackend implements Backend {
  readonly kind = "tauri" as const;
  private core = () => import("@tauri-apps/api/core");
  private async call<T>(cmd: string, args?: Record<string, unknown>): Promise<T> {
    const { invoke } = await this.core();
    return invoke<T>(cmd, args);
  }
  configGet() {
    return this.call<ConfigView>("app_start");
  }
  unlock(title: string) {
    return this.call<void>("unlock", { title });
  }
  renewKey() {
    return this.call<string>("renew_key");
  }
  publicKey() {
    return this.call<string>("public_key");
  }
  readCode(text: string) {
    return this.call<Code>("read_code", { text });
  }
  connectProbe(link: Link, code: string[] | null) {
    return this.call<Probe>("connect_probe", { link, code });
  }
  pinHostKey(link: Link, fingerprint: string) {
    return this.call<ConfigView>("pin_host_key", { link, fingerprint });
  }
  status() {
    return this.call<MobileStatus>("status");
  }
  async widgetSnapshotSave(status: MobileStatus) {
    await this.call("widget_snapshot_save", { status });
  }
  forgetComputer() {
    return this.call<ConfigView>("forget_computer");
  }
}

export const inTauri = typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;

let chosen: Promise<Backend> | null = null;

export function backend(): Promise<Backend> {
  chosen ??= inTauri ? Promise.resolve(new TauriBackend()) : import("./mock").then((m) => m.mockBackend(new URLSearchParams(location.search)));
  return chosen;
}
