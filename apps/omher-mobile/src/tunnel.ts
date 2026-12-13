export type ManualServer = { kind: "manual"; id: string; label: string; host: string; port: number };
export type SshServer = { kind: "ssh"; id: string; label: string; host: string; port: number; user: string; pinned: string };
export type Server = ManualServer | SshServer;
export type Forward = { port: number; token: string };

export interface SshTunnels {
  publicKey(): Promise<string>;
  fingerprint(host: string, port: number): Promise<string>;
  connect(server: SshServer): Promise<Forward>;
  disconnect(id: string): Promise<void>;
}

declare global {
  interface Window {
    __OMHER_MOBILE_TUNNELS__?: SshTunnels;
  }
}

const native: SshTunnels = {
  async publicKey() {
    const { invoke } = await import("@tauri-apps/api/core");
    return invoke("mobile_public_key");
  },
  async fingerprint(host, port) {
    const { invoke } = await import("@tauri-apps/api/core");
    return invoke("mobile_fingerprint", { host, port });
  },
  async connect({ id, host, port, user, pinned }) {
    const { invoke } = await import("@tauri-apps/api/core");
    return invoke("mobile_connect", { id, host, port, user, pinned });
  },
  async disconnect(id) {
    const { invoke } = await import("@tauri-apps/api/core");
    return invoke("mobile_disconnect", { id });
  },
};

export function sshTunnels(): SshTunnels | undefined {
  if (typeof window === "undefined") return;
  if (import.meta.env.VITE_OMHER_MOBILE_TEST === "1" && window.__OMHER_MOBILE_TUNNELS__) {
    return window.__OMHER_MOBILE_TUNNELS__;
  }
  if ("__TAURI_INTERNALS__" in window) return native;
}

export function validPort(port: number): boolean {
  return Number.isInteger(port) && port > 0 && port <= 65535;
}

export function validToken(token: string): boolean {
  return /^[\da-f]{32}$/i.test(token);
}

export function validFingerprint(value: string): boolean {
  return /^SHA256:[A-Za-z0-9+/]{43}=?$/.test(value);
}

export function forwardedUrl({ port, token }: Forward): string {
  if (!validPort(port) || typeof token !== "string" || !validToken(token)) throw new Error("Invalid bridge forward");
  return `ws://127.0.0.1:${port}/?token=${token}`;
}

export function newServerId(): string {
  if (typeof crypto.randomUUID === "function") return crypto.randomUUID();
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 15) | 64;
  bytes[8] = (bytes[8] & 63) | 128;
  const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
  return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join("-");
}

export type ConnectionFailure =
  | "connectionFailed" | "hostKeyChanged" | "publicKeyRefused" | "localNetworkDenied" | "localNetworkHint";

/** Failures that only the person can resolve: automatic recovery must not retry them. */
export function needsAttention(failure: ConnectionFailure): boolean {
  return failure === "hostKeyChanged" || failure === "publicKeyRefused" || failure === "localNetworkDenied";
}

function ipv4(host: string): number[] | null {
  const parts = host.split(".");
  if (parts.length !== 4 || !parts.every((part) => /^\d{1,3}$/.test(part))) return null;
  const octets = parts.map(Number);
  return octets.every((octet) => octet <= 255) ? octets : null;
}

function privateIpv4([a, b]: number[]): boolean {
  return a === 10 || (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168) || (a === 169 && b === 254);
}

/**
 * Whether the host could sit on the local network, so iOS Local Network access may matter. Only a literal
 * address can rule that out. A DNS name may resolve to a LAN address (split-horizon DNS, mDNS).
 */
export function maybeLocalNetwork(host: string): boolean {
  const name = host.trim().replace(/^\[(.*)\]$/, "$1").replace(/\.$/, "").toLowerCase();
  if (!name || name === "localhost") return false;
  const v4 = ipv4(name);
  if (v4) return privateIpv4(v4);
  if (name.includes(":")) {
    const mapped = /^::ffff:(\d+\.\d+\.\d+\.\d+)$/.exec(name);
    if (mapped) return !!ipv4(mapped[1]) && privateIpv4(ipv4(mapped[1])!);
    return /^f[cd][\da-f]{2}:/.test(name) || /^fe[89ab][\da-f]:/.test(name);
  }
  return true;
}

function iosShell(): boolean {
  if (typeof navigator === "undefined") return false;
  const ua = navigator.userAgent ?? "";
  return /iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && (navigator.maxTouchPoints ?? 0) > 1);
}

// Exact refusal text from the Android shell (src-tauri/src/phone/identity.rs) after the person declines access.
const ANDROID_LAN_REFUSED = "Allow local network access for omher in Android Settings";
// Transport failures from the SSH crate that iOS also reports when Local Network access is off.
const UNREACHABLE = ["Could not reach the SSH server.", "The SSH handshake timed out."];

/**
 * Map a native connection error to the message shown to the person. Only Android's explicit refusal becomes
 * `localNetworkDenied`. iOS never says why a socket failed, so an unreachable SSH host that may be on the
 * local network gets a conditional hint (`localNetworkHint`) when the caller supplies its host.
 */
export function connectionFailure(error: unknown, host?: string, ios: boolean = iosShell()): ConnectionFailure {
  const message = typeof error === "string" ? error :
    typeof error === "object" && error && "message" in error ? String(error.message) : "";
  if (message.startsWith("The SSH host key changed.") || message === "SSH host key changed") return "hostKeyChanged";
  if (message.startsWith("The server refused the SSH key.")) return "publicKeyRefused";
  if (message.startsWith(ANDROID_LAN_REFUSED)) return "localNetworkDenied";
  if (ios && host !== undefined && UNREACHABLE.includes(message) && maybeLocalNetwork(host)) return "localNetworkHint";
  return "connectionFailed";
}
