// The shapes the Rust side returns (src-tauri/src): `omh_mobile_status/v1` with every unobservable field null.

export interface Link {
  label: string;
  host: string;
  port: number;
  user: string;
}

export interface ConfigView {
  link: Link | null;
  pinned_fingerprint: string | null;
  data_dir: string;
}

export type HostKeyState = "new" | "pinned" | "mismatch";

export interface Probe {
  fingerprint: string;
  state: HostKeyState;
  pinned_fingerprint: string | null;
}

export type LinkErrorKind =
  | "not_configured"
  | "not_pinned"
  | "host_key_mismatch"
  | "unreachable"
  | "auth_rejected"
  | "timeout"
  | "ssh"
  | "omh_missing"
  | "command_failed"
  | "bad_payload"
  | "invalid_link"
  | "storage"
  | "no_session";

export interface LinkError {
  kind: LinkErrorKind;
  message: string;
}

export function isLinkError(e: unknown): e is LinkError {
  return typeof e === "object" && e !== null && typeof (e as LinkError).kind === "string" && typeof (e as LinkError).message === "string";
}

export function asLinkError(e: unknown): LinkError {
  if (isLinkError(e)) return e;
  return { kind: "ssh", message: e instanceof Error ? e.message : String(e) };
}

type N<T> = T | null;

export interface MobileStatus {
  schema_version: string;
  generated_at: N<string>;
  host: N<{ name: N<string>; os: N<string>; os_version: N<string>; arch: N<string>; uptime_seconds: N<number> }>;
  system: N<{
    cpu: N<{ cores: N<number>; load_1m: N<number>; load_5m: N<number>; load_15m: N<number> }>;
    memory: N<{ total_bytes: N<number>; used_bytes: N<number> }>;
    disk: N<{ path: N<string>; total_bytes: N<number>; used_bytes: N<number> }>;
    battery: N<{ percent: N<number>; charging: N<boolean>; source: N<string> }>;
  }>;
  omh: N<{
    version: N<string>;
    plugin: N<string>;
    active: N<boolean>;
    live: N<boolean>;
    open_call_count: N<number>;
    todo: N<{
      title: N<string>;
      done: N<number>;
      total: N<number>;
      status: N<string>;
      /** The plan's rows, at most 12 (absent from computers on an older omh). */
      items?: { text: N<string>; state: N<string>; phase: N<string> }[];
      updated_at?: N<string>;
    }>;
    hud_line: N<string>;
    hud_schema: N<string>;
    evidence_boundary: N<string>;
  }>;
  runs: N<{
    menubar_schema: N<string>;
    headline: N<string>;
    summary: N<string>;
    hermes_sessions: N<{ live: N<number>; open: N<number>; total: N<number> }>;
    coding_run: N<{ run_id: N<string>; name: N<string>; status: N<string>; status_label: N<string> }>;
    evidence_boundary: N<string>;
  }>;
  session: N<{ name: N<string>; tmux_available: N<boolean>; exists: N<boolean>; attached_clients: N<number>; created_at: N<string> }>;
  /** The newest omh_dag runs, at most 3 (absent from computers on an older omh, null when there are none). */
  dag?: N<{
    runs: {
      run: N<string>;
      title: N<string>;
      state: N<string>;
      verdict: N<string>;
      counts: { total: N<number>; done: N<number>; running: N<number>; failed: N<number>; waiting: N<number> };
      updated_at: N<string>;
    }[];
    claim_boundary: N<string>;
  }>;
}
