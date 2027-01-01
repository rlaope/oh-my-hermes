// The desktop shell's side of SSH peers (src-tauri/src/peers.rs): the remote machines, each link's state, Check,
// Connect and Remove. In a plain browser (dev, e2e) a mock host plays the shell with fixed answers, so the whole flow
// runs against the mock bridge; it never starts anything.
import type { BridgeEvent } from "../lib/protocol";

/** Why a link failed, as the shell sorts `ssh`'s own words (peers.rs `FailKind`). */
export type FailKind = "auth" | "host_key" | "unreachable" | "timeout" | "no_hermes" | "hermes_path" | "no_sh" | "bad_copy" | "bridge" | "port" | "dropped" | "no_ssh";

/** Whether a remote machine runs Hermes (`hermes`, default) or is terminal-only (`ssh`). */
export type Bootstrap = "posix" | "windows";
export type PeerMode = "hermes" | "ssh";

export interface PeerStatus {
  id: string;
  label: string;
  host: string;
  port?: number;
  mode?: PeerMode;
  bootstrap?: Bootstrap;
  state: "connecting" | "connected" | "ready" | "reconnecting" | "failed" | "removed";
  /** The forwarded loopback address while connected. */
  url?: string;
  kind?: FailKind;
  /** The last line ssh or the remote printed. */
  reason?: string;
  attempt: number;
  /** When the link last came up (ms since the epoch); kept across drops. */
  connected_at?: number;
  /** While reconnecting: when the next try starts (ms since the epoch). */
  retry_at?: number;
  /** The link's recent history, oldest first, at most 8 (the shell keeps it in memory only). */
  events?: LinkEvent[];
}

/** One thing that happened to a link (peers.rs `LinkEvent`). */
export interface LinkEvent {
  at: number;
  what: "connected" | "dropped" | "retrying" | "failed";
  kind?: FailKind;
  reason?: string;
  /** retrying: the wait in seconds */
  wait?: number;
}

/** What Check found: the exact command omher runs, and the remote Hermes' Python. */
export interface Found {
  python: string;
  pyver: string;
  command: string;
  script: string;
}

export interface CheckResult {
  check: string;
  url: string;
  found: Found;
}

export interface Failure {
  kind: FailKind;
  line: string;
}

export interface PeerRemoteProbe {
  home: string;
  os: string;
  arch: string;
  has_tmux: boolean;
  agents: string[];
}

export interface PeersHost {
  list(): Promise<PeerStatus[]>;
  watch(fn: (st: PeerStatus) => void): Promise<void>;
  hosts(): Promise<string[]>;
  check(host: string, port?: number, bootstrap?: Bootstrap): Promise<CheckResult>;
  checkClose(check: string): Promise<void>;
  probeHost?(host: string, port?: number): Promise<PeerRemoteProbe>;
  add(label: string, host: string, port: number | undefined, check: string | undefined, mode?: PeerMode, bootstrap?: Bootstrap): Promise<PeerStatus>;
  remove(id: string): Promise<void>;
  retry(id: string): Promise<void>;
  /** This computer's name (`host_name`, empty when the system gives none), for the card's "this computer" warning. */
  thisName(): Promise<string>;
}

const inTauri = () => typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;

class TauriPeers implements PeersHost {
  private async call<T>(cmd: string, args?: Record<string, unknown>): Promise<T> {
    const { invoke } = await import("@tauri-apps/api/core");
    return invoke<T>(cmd, args);
  }
  list() {
    return this.call<PeerStatus[]>("peers_list");
  }
  async watch(fn: (st: PeerStatus) => void) {
    const { Channel } = await import("@tauri-apps/api/core");
    const ch = new Channel<PeerStatus>();
    ch.onmessage = fn;
    await this.call("peers_watch", { onEvent: ch });
  }
  hosts() {
    return this.call<string[]>("peers_hosts");
  }
  check(host: string, port?: number, bootstrap?: Bootstrap) {
    return this.call<CheckResult>("peers_check", { host, port: port ?? null, bootstrap: bootstrap ?? "posix" });
  }
  checkClose(check: string) {
    return this.call<void>("peers_check_close", { check });
  }
  probeHost(host: string, port?: number) {
    return this.call<PeerRemoteProbe>("rterm_probe_host", { host, port: port ?? null });
  }
  add(label: string, host: string, port: number | undefined, check: string | undefined, mode?: PeerMode, bootstrap?: Bootstrap) {
    return this.call<PeerStatus>("peers_add", { label, host, port: port ?? null, check: check ?? null, mode: mode ?? null, bootstrap: bootstrap ?? "posix" });
  }
  remove(id: string) {
    return this.call<void>("peers_remove", { id });
  }
  retry(id: string) {
    return this.call<void>("peers_retry", { id });
  }
  thisName() {
    return this.call<string>("host_name");
  }
}

/** The mock bridge's own peer: `mock.peerUrl` names a loopback URL whose bridge answers `hello` and `bots.list`
 *  (the mock serves both on its own port). Hosts that end in a failure word fail the way ssh would. */
const MOCK_HOSTS = ["mini", "build-box", "studio"];
const MOCK_FAIL: Record<string, Failure> = {
  "denied": { kind: "auth", line: "demo@denied: Permission denied (publickey,password)." },
  "nowhere": { kind: "unreachable", line: "ssh: Could not resolve hostname nowhere: nodename nor servname provided, or not known" },
  "slow": { kind: "timeout", line: "ssh: connect to host slow port 22: Operation timed out" },
  "bare": { kind: "no_hermes", line: "" },
  "broken": { kind: "bridge", line: "ModuleNotFoundError: No module named 'websockets'" },
};

export function mockPeerUrl(): string {
  const env = (import.meta.env?.VITE_OMHER_BRIDGE as string | undefined) || "ws://127.0.0.1:5308/?token=e2e";
  return env.replace(/\?token=.*$/, `?token=${"ab".repeat(16)}`);
}

class MockPeers implements PeersHost {
  private peers: PeerStatus[] = [];
  private fns: ((st: PeerStatus) => void)[] = [];
  private seq = 0;
  private checks = new Map<string, { host: string; port?: number; bootstrap: Bootstrap }>();
  constructor() {
    try {
      const saved = JSON.parse(localStorage.getItem("omher.mockPeers") || "[]") as PeerStatus[];
      this.peers = saved.map((p) => (p.mode === "ssh" ? { ...p, mode: "ssh", state: "ready", attempt: 0 } : { ...p, state: "connected", url: mockPeerUrl(), attempt: 0 }));
    } catch {
      this.peers = [];
    }
  }
  private save() {
    localStorage.setItem("omher.mockPeers", JSON.stringify(this.peers.map(({ id, label, host, port, mode, bootstrap }) => ({ id, label, host, port, bootstrap, ...(mode === "ssh" ? { mode } : {}) }))));
  }
  private tell(st: PeerStatus) {
    for (const f of this.fns) f(st);
  }
  async list() {
    return this.peers.map((p) => ({ ...p }));
  }
  async watch(fn: (st: PeerStatus) => void) {
    this.fns.push(fn);
  }
  async hosts() {
    return [...MOCK_HOSTS];
  }
  async check(host: string, port?: number, bootstrap: Bootstrap = "posix"): Promise<CheckResult> {
    await new Promise((r) => setTimeout(r, 120));
    const word = host.split("@").pop() ?? host;
    const fail = MOCK_FAIL[word];
    if (fail) throw { ...fail, line: fail.line.replace("demo@denied", host) };
    const check = `c${++this.seq}`;
    this.checks.set(check, { host, port, bootstrap });
    return {
      check,
      url: mockPeerUrl(),
      found: {
        python: "/home/demo/.hermes/tools/python-3.14.9/bin/python3",
        pyver: "3.14.9",
        command: `ssh -o BatchMode=yes -o ConnectTimeout=10 -o ExitOnForwardFailure=yes -o ServerAliveInterval=5 -o ServerAliveCountMax=3 -o ControlMaster=no -o ControlPath=none -T -L 127.0.0.1:53005:127.0.0.1:41873${port ? ` -p ${port}` : ""} -- ${host} ${bootstrap === "windows" ? "powershell.exe -EncodedCommand <script>" : "sh -c '<remote script>'"}`,
        script: bootstrap === "windows" ? "OMHER_PEER_BOOT" : "",
      },
    };
  }
  async checkClose(check: string) {
    this.checks.delete(check);
  }
  async probeHost(host: string): Promise<PeerRemoteProbe> {
    await new Promise((r) => setTimeout(r, 80));
    const word = host.split("@").pop() ?? host;
    if (word === "denied" || word === "nowhere" || word === "slow") throw new Error(MOCK_FAIL[word]?.line || "unreachable");
    return { home: "/Users/demo", os: "Darwin", arch: "arm64", has_tmux: true, agents: ["claude", "codex", "omo", "agy"] };
  }
  async add(label: string, host: string, port: number | undefined, check?: string, mode?: PeerMode, bootstrap: Bootstrap = "posix") {
    if (mode === "ssh" && bootstrap === "windows") throw new Error("unsupported terminal mode");
    if (check) {
      const target = this.checks.get(check);
      if (!target || target.host !== host || target.port !== port || target.bootstrap !== bootstrap) throw new Error("mismatched Check");
      this.checks.delete(check);
    }
    if (this.peers.some((p) => p.host === host)) throw new Error("that computer is already connected");
    const base = label.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 24) || "peer";
    let id = base;
    for (let n = 2; this.peers.some((p) => p.id === id); n++) id = `${base}-${n}`;
    if (mode === "ssh") {
      const st: PeerStatus = { id, label, host, ...(port ? { port } : {}), mode: "ssh", state: "ready", attempt: 0 };
      this.peers.push(st);
      this.save();
      this.tell(st);
      return st;
    }
    const st: PeerStatus = { id, label, host, bootstrap, ...(port ? { port } : {}), state: "connecting", attempt: 0 };
    this.peers.push(st);
    this.save();
    setTimeout(() => {
      const up = { ...st, state: "connected" as const, url: mockPeerUrl() };
      this.peers = this.peers.map((p) => (p.id === id ? up : p));
      this.tell(up);
    }, 80);
    return st;
  }
  async remove(id: string) {
    const p = this.peers.find((x) => x.id === id);
    this.peers = this.peers.filter((x) => x.id !== id);
    this.save();
    if (p) this.tell({ ...p, state: "removed" });
  }
  async retry(id: string) {
    const p = this.peers.find((x) => x.id === id);
    if (p) this.tell({ ...p, state: "connected", url: mockPeerUrl() });
  }
  /** The mock computer's name, as the terminal host's mock reports it (macOS, with `.local`). */
  async thisName() {
    return (globalThis as { __omherShellHost?: string }).__omherShellHost ?? "mybox.local";
  }
  /** e2e: a link changes state (`mock.peerState` in the page). */
  set(id: string, patch: Partial<PeerStatus>) {
    const p = this.peers.find((x) => x.id === id);
    if (!p) return;
    const next = { ...p, ...patch };
    this.peers = this.peers.map((x) => (x.id === id ? next : x));
    this.tell(next);
  }
}

let host: PeersHost | null = null;
export function getPeersHost(): PeersHost {
  if (!host) {
    host = inTauri() ? new TauriPeers() : new MockPeers();
    if (!inTauri() && typeof window !== "undefined") (window as unknown as { __omherPeers?: PeersHost }).__omherPeers = host;
  }
  return host;
}

/** The failure's sentence, from its kind (the card and Settings show it in the person's language). */
export const failKey = (kind: FailKind | undefined, windows = false) => windows && kind === "auth" ? "peer.windowsAuth" : `peer.fail.${kind ?? "bridge"}` as const;

export function sshCommand(host: string, port?: number, program: "ssh" | "ssh-copy-id" = "ssh") {
  return `${program}${port ? ` -p ${port}` : ""} ${host}`;
}

export const failArgs = (host: string, port?: number) => ({ host, command: sshCommand(host, port) });

export type PeerEvent = BridgeEvent;
