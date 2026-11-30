// What Subscriptions your bots use asks the desktop shell (BOUNDARY rule 73, src-tauri/src/hermes_auth.rs): Add opens
// the system terminal with `hermes -p <bot> auth add <provider> --type oauth|api-key`; Reset and Remove run
// `hermes -p <bot> auth reset <provider>` and `hermes -p <bot> auth remove <provider> <entry id>` with no terminal, and
// only whether they worked comes back; where Hermes is a Windows `.cmd`/`.bat` shim they open in the same system
// terminal as Add instead (never a hidden `cmd /c`) and null comes back. The page sends ids only; the shell checks each again and refuses on a server.
// In a plain browser (dev, e2e) e2e injects a stand-in as `window.__omherPoolHost`; without one the page only shows the
// command to run.

export interface PoolHost {
  add(bot: string, provider: string, oauth: boolean): Promise<void>;
  /** Whether Hermes exited 0; null when it was opened in the system terminal (a Windows shim). */
  reset(bot: string, provider: string): Promise<boolean | null>;
  remove(bot: string, provider: string, entry: string): Promise<boolean | null>;
}

declare global {
  interface Window {
    __omherPoolHost?: PoolHost;
  }
}

async function invoke<T>(cmd: string, args: Record<string, unknown>): Promise<T> {
  const core = await import("@tauri-apps/api/core");
  return core.invoke<T>(cmd, args);
}

const tauriHost: PoolHost = {
  add: (bot, provider, oauth) => invoke<void>("hermes_pool_add", { profile: bot, provider, oauth }),
  reset: (bot, provider) => invoke<boolean | null>("hermes_pool_reset", { profile: bot, provider }),
  remove: (bot, provider, entry) => invoke<boolean | null>("hermes_pool_remove", { profile: bot, provider, entry }),
};

export function poolHost(): PoolHost | null {
  if (typeof window === "undefined") return null;
  if (window.__omherPoolHost) return window.__omherPoolHost;
  return "__TAURI_INTERNALS__" in window ? tauriHost : null;
}
