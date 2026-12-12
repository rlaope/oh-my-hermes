// The browser mock: what the page gets when it runs outside Tauri (`pnpm dev` in a browser), so the screens and the
// splash can be checked without a phone or a computer to link to. Never part of the app's Tauri build path.
// `?mock=` picks the state: home (default), nulls, error, setup, mismatch. `?land=<ms>` sets when the mock
// terminal's first screen arrives (default 2600), `?art=torus|ripples` pins the splash art.

import type { Backend, SessionKind } from "./backend";
import type { ConfigView, Link, MobileStatus, Probe } from "./types";

export const SAMPLE_STATUS: MobileStatus = {
  schema_version: "omh_mobile_status/v1",
  generated_at: "2026-12-09T03:00:00Z",
  host: { name: "Studio-Mac-mini.local", os: "darwin", os_version: "25.6.0", arch: "arm64", uptime_seconds: 3 * 86400 + 5 * 3600 },
  system: {
    cpu: { cores: 12, load_1m: 2.1, load_5m: 1.8, load_15m: 1.5 },
    memory: { total_bytes: 34_359_738_368, used_bytes: 20_000_000_000 },
    disk: { path: "/", total_bytes: 994_662_584_320, used_bytes: 500_000_000_000 },
    battery: { percent: 87, charging: true, source: "ac" },
  },
  omh: {
    version: "5.0.4",
    plugin: "ready",
    active: true,
    live: true,
    open_call_count: 2,
    todo: { title: "dh-cli QA hardening", done: 5, total: 7, status: "active" },
    hud_line: "[omh] v5.0.4 | plugin:ready | target:single | coding-agent:not-selected | cache:56%",
    hud_schema: "omh_hud/v1",
    evidence_boundary: "HUD is metadata-only.",
  },
  runs: {
    menubar_schema: "menubar_status/v2",
    headline: "OMH ready",
    summary: "sessions live 1 / total 197",
    hermes_sessions: { live: 1, open: 2, total: 197 },
    coding_run: null,
    evidence_boundary: "menubar_status/v2 is read-only.",
  },
  session: { name: "omh-mobile", tmux_available: true, exists: true, attached_clients: 1, created_at: "2026-12-09T02:40:00Z" },
};

export const NULL_STATUS: MobileStatus = {
  schema_version: "omh_mobile_status/v1",
  generated_at: null,
  host: { name: "pi-box", os: "linux", os_version: null, arch: null, uptime_seconds: null },
  system: { cpu: { cores: null, load_1m: null, load_5m: null, load_15m: null }, memory: { total_bytes: null, used_bytes: null }, disk: null, battery: null },
  omh: { version: null, plugin: null, active: null, live: null, open_call_count: null, todo: null, hud_line: null, hud_schema: null, evidence_boundary: null },
  runs: null,
  session: { name: "omh-mobile", tmux_available: false, exists: null, attached_clients: null, created_at: null },
};

const KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIM0ck3dBr0wserM0ckKeyN0tRealN0tUsedAnywhere0000 omh-mobile";
const FP = "SHA256:q2V0dGhlbW9ja2ZpbmdlcnByaW50bm90cmVhbDA";
const FP_NEW = "SHA256:YW5vdGhlcm1vY2tmaW5nZXJwcmludG5vdHJlYWw";

const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));

// The mock terminal's first screen: plain lines, enough glyphs for the splash to land on.
function mockScreen(cols: number, kind: SessionKind): string {
  const w = Math.max(20, Math.min(cols, 60)) - 2;
  const bar = "─".repeat(w);
  const row = (s: string) => `│${s.padEnd(w).slice(0, w)}│\r\n`;
  return [
    "\x1b[2J\x1b[H",
    kind === "hermes" ? `\x1b[38;5;220m╭${bar}╮\r\n` : `\x1b[38;5;141m╭${bar}╮\r\n`,
    row(" browser mock (no Tauri)"),
    row(kind === "hermes" ? " omh mobile session --hermes" : " omh mobile session"),
    `╰${bar}╯\x1b[0m\r\n`,
    "\r\n",
    "\x1b[1mtodo\x1b[0m  dh-cli QA hardening  \x1b[32m5/7\x1b[0m\r\n",
    "\x1b[2mplugin ready · 2 open calls\x1b[0m\r\n",
    "\r\n",
    "\x1b[35m›\x1b[0m ",
  ].join("");
}

export function mockBackend(q: URLSearchParams): Backend {
  const mode = q.get("mock") ?? "home";
  const landMs = Number(q.get("land") ?? 2600);
  const link: Link = { label: "studio", host: "studio.local", port: 22, user: "me" };
  let cfg: ConfigView =
    mode === "setup"
      ? { link: null, pinned_fingerprint: null, data_dir: "(browser mock)" }
      : { link, pinned_fingerprint: FP, data_dir: "(browser mock)" };
  let session = 0;
  let onData: ((b: Uint8Array) => void) | null = null;
  const enc = new TextEncoder();
  return {
    kind: "mock",
    async configGet() {
      return cfg;
    },
    async configSet(l: Link) {
      cfg = { ...cfg, link: { ...l, label: l.label.trim() || l.host }, pinned_fingerprint: mode === "mismatch" ? FP : null };
      return cfg;
    },
    async publicKey() {
      return KEY;
    },
    async connectProbe(): Promise<Probe> {
      await wait(400);
      if (mode === "mismatch") return { fingerprint: FP_NEW, state: "mismatch", pinned_fingerprint: FP };
      return cfg.pinned_fingerprint ? { fingerprint: FP, state: "pinned", pinned_fingerprint: FP } : { fingerprint: FP, state: "new", pinned_fingerprint: null };
    },
    async pinHostKey(fp: string) {
      cfg = { ...cfg, pinned_fingerprint: fp };
      return cfg;
    },
    async status() {
      await wait(300);
      if (mode === "error") throw { kind: "unreachable", message: "Could not reach studio.local:22: Connection refused (os error 61)" };
      if (mode === "mismatch")
        throw { kind: "host_key_mismatch", message: `The computer's host key changed. Pinned ${FP}, the computer now shows ${FP_NEW}. The app will not connect until you check this on the setup screen.` };
      return mode === "nulls" ? NULL_STATUS : SAMPLE_STATUS;
    },
    async widgetSnapshotSave() {},
    async sessionOpen(kind, cols, _rows, data) {
      session += 1;
      onData = data;
      const id = session;
      setTimeout(() => {
        if (session === id) onData?.(enc.encode(mockScreen(cols, kind)));
      }, landMs);
      return id;
    },
    async sessionWrite(id, data) {
      if (id !== session) return;
      // echo, as a shell would
      const s = new TextDecoder().decode(data).replace(/\r/g, "\r\n");
      onData?.(enc.encode(s));
    },
    async sessionResize() {},
    async sessionClose(id) {
      if (id === session) onData = null;
    },
  };
}
