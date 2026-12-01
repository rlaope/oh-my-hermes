// New bot › Connect: ask the desktop app to open the person's own system terminal running exactly
// `hermes -p <bot> gateway setup` (src-tauri/src/hermes_auth.rs, BOUNDARY rules 23 and 44). Hermes asks there which
// messaging platform and for its bot token and keeps both in that profile; omher never sees them. In a plain browser
// (dev, e2e) e2e injects a stand-in as `window.__omherGatewaySetupHost`; without one the page shows the command to run.
import { PROFILE_NAME } from "./templates";

export interface GatewaySetupHost {
  open(bot: string): Promise<void>;
}

declare global {
  interface Window {
    __omherGatewaySetupHost?: GatewaySetupHost;
  }
}

const tauriHost: GatewaySetupHost = {
  async open(bot) {
    const { invoke } = await import("@tauri-apps/api/core");
    await invoke("open_hermes_gateway_setup", { bot });
  },
};

export function gatewaySetupHost(): GatewaySetupHost | null {
  if (typeof window === "undefined") return null;
  if (window.__omherGatewaySetupHost) return window.__omherGatewaySetupHost;
  return "__TAURI_INTERNALS__" in window ? tauriHost : null;
}

/** Open the terminal for `bot`; false when there is no terminal to open here or it failed (the page shows the command). */
export async function openGatewaySetup(bot: string): Promise<boolean> {
  const host = gatewaySetupHost();
  if (!host || !PROFILE_NAME.test(bot)) return false;
  try {
    await host.open(bot);
    return true;
  } catch {
    return false;
  }
}
