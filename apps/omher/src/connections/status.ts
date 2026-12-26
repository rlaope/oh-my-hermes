// The one place that decides what Settings › Connections says of a service (BOUNDARY rule 121): a fact as its source
// gave it in, one of five states and the reason out. What a source cannot tell is `unchecked`, never a guess: a saved
// key that nothing tried is not `connected`, and a used-up limit is a note beside the state, not a state.
import type {
  ConnectionApp,
  ConnectionManager,
  ConnectionMessenger,
  ConnectionModel,
  ConnectionPlugin,
  ConnectionWhy,
} from "../lib/protocol";
import type { Key } from "../i18n";
import type { LoginStatus } from "../settings/accounts/native";

export type ConnState = "connected" | "signin" | "expired" | "error" | "unchecked";

export type Fact =
  | ({ kind: "messenger" } & ConnectionMessenger)
  | ({ kind: "app" } & ConnectionApp)
  | ({ kind: "model" } & ConnectionModel)
  | ({ kind: "plugin" } & ConnectionPlugin)
  | ({ kind: "manager" } & ConnectionManager)
  /** One account of `gh auth status --json hosts`: its login ("" when gh has none) and gh's own state word. */
  | { kind: "github"; login: string; host: string; state: string }
  | { kind: "gitlab"; signed_in: boolean }
  /** Claude Code or Codex as Settings › Accounts holds it: undefined while asking, null when it was not asked or gave
   *  no answer. */
  | { kind: "agent"; login: LoginStatus | null | undefined }
  /** A source that could not say. */
  | { kind: "unread"; why: ConnectionWhy };

export interface Verdict {
  /** `off`: turned off by the person, so it has no state. */
  state: ConnState | "off";
  why: Key;
  /** Names or a count the reason shows. */
  vars?: Record<string, string | number>;
  /** Every credential that still works is resting at its limit; `until` (seconds) when Hermes said. */
  limit?: { until: number | null };
}

const UNREAD: Record<ConnectionWhy, Key> = {
  "": "cn.why.failed",
  offline: "cn.why.offline",
  timeout: "cn.why.timeout",
  failed: "cn.why.failed",
  unsupported: "cn.why.unsupported",
  missing: "cn.why.noHermes",
};

const MESSENGER: Partial<Record<ConnectionMessenger["status"], [ConnState, Key]>> = {
  connected: ["connected", "pf.st.connected"],
  failed: ["error", "pf.st.failed"],
  disconnected: ["error", "pf.st.disconnected"],
  degraded: ["error", "pf.st.degraded"],
  reconnecting: ["error", "pf.st.reconnecting"],
  connecting: ["unchecked", "pf.st.connecting"],
};

const is = (state: Verdict["state"], why: Key, rest?: Partial<Verdict>): Verdict => ({ state, why, ...rest });

export function decide(f: Fact, nowMs = Date.now()): Verdict {
  switch (f.kind) {
    case "messenger": {
      if (f.status === "disabled") return is("off", "pf.st.disabled");
      const [state, why] = MESSENGER[f.status] ?? ["unchecked" as const, "pf.st.unknown" as const];
      if (state === "error" && f.reason === "discord_token_rejected") return is("signin", "pf.r.token");
      if (state === "error" && f.reason === "discord_privileged_intents") return is("error", "pf.r.intents");
      return is(state, why);
    }
    case "app":
      if (f.disabled || f.config === "disabled") return is("off", "cn.why.off");
      if (f.needs_auth) return is("signin", "cn.why.refused");
      if (f.live === "connected") return is("connected", "cn.why.live");
      if (f.config === "needs_signin") return is("signin", "cn.why.noLogin");
      if (f.live === "failed") return is("error", "cn.why.appFailed");
      if (f.live_why) return is("unchecked", UNREAD[f.live_why]);
      return is("unchecked", f.config === "unknown" ? "cn.why.failed" : "cn.why.idle");
    case "model": {
      const usable = f.ok + f.unknown + f.exhausted;
      if (f.dead > 0 && usable === 0) return is("signin", "cn.why.signedOut");
      const limit = f.exhausted > 0 && f.ok + f.unknown === 0 ? { limit: { until: f.resets_at } } : undefined;
      if (f.dead > 0) return is("unchecked", "cn.why.someSignedOut", { vars: { n: f.dead, total: f.dead + usable }, ...limit });
      return is("unchecked", "cn.why.keySaved", limit);
    }
    case "plugin":
      if (!f.enabled) return is("off", "cn.why.off");
      if (f.missing_n > 0) {
        return f.missing.length
          ? is("signin", "cn.why.missing", { vars: { names: f.missing.join(", ") } })
          : is("signin", "cn.why.missingSome");
      }
      return is("unchecked", "cn.why.keySaved");
    case "manager":
      if (!f.enabled) return is("off", "cn.why.off");
      return f.unlocked ? is("connected", "cn.why.unlocked") : is("signin", "cn.why.locked");
    case "github":
      if (!f.login) return is("signin", "cn.why.noAccount");
      if (f.state === "success") return is("connected", "cn.why.gh");
      return f.state === "timeout" ? is("unchecked", "cn.why.timeout") : is("error", "cn.why.ghRefused");
    case "gitlab":
      return f.signed_in ? is("connected", "cn.why.glab") : is("unchecked", "cn.why.glabNo");
    case "agent": {
      if (!f.login || f.login.from_file) return is("unchecked", "cn.why.notAsked");
      if (!f.login.logged_in) return is("signin", "cn.why.noAccount");
      const until = f.login.login_expires_at ? Date.parse(f.login.login_expires_at) : NaN;
      return until <= nowMs ? is("expired", "cn.why.expired") : is("connected", "cn.why.cli");
    }
    case "unread":
      return is("unchecked", UNREAD[f.why]);
  }
}

/** The states that ask something of the person: they lead the list, and only there. */
export const NEEDS: ReadonlySet<ConnState | "off"> = new Set(["signin", "expired", "error"]);
const RANK: Record<ConnState | "off", number> = { off: -1, connected: 0, unchecked: 1, signin: 2, expired: 3, error: 4 };

/** The verdict a service of several bots shows: the one that asks most. */
export function worst(all: readonly Verdict[]): Verdict {
  return all.reduce((a, b) => (RANK[b.state] > RANK[a.state] ? b : a));
}
