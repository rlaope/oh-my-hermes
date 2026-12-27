// Android 17 lets an app reach devices on the home network (a computer on the same Wi-Fi, a `.local` name) only with a
// permission; without it a connection looks like a computer that is off. Both of the app's pages use this: the chat, and
// the app's own screens (apps/omh-mobile/src). The Android side is MainActivity.kt.

interface NetworkBridge {
  /** True on an Android that has no such permission. */
  mayReachNetwork?(): boolean;
  /** Shows Android's question, if Android still allows it to be asked; `omh-network` on the window when it is settled. */
  askNetwork?(): void;
  openAppSettings?(): void;
}
const android = (): NetworkBridge | undefined => (window as { omhAndroid?: NetworkBridge }).omhAndroid;

/** Whether the computer may be on the home network. Not so: a public IPv4 address, and Tailscale's names and addresses,
 *  because Android leaves VPN connections out of the permission. */
export function mayBeHome(host: string): boolean {
  const h = host.trim().toLowerCase().replace(/^\[|\]$|\.$/g, "");
  if (/^\d+(?:\.\d+){3}$/.test(h)) return /^(?:10|127|169\.254|192\.168|172\.(?:1[6-9]|2\d|3[01]))\./.test(h);
  return !h.endsWith(".ts.net") && !h.startsWith("fd7a:115c:a1e0:");
}

/** The permission is missing and this computer may need it. */
export const networkBlocked = (host: string): boolean => mayBeHome(host) && android()?.mayReachNetwork?.() === false;

/** Asks for the permission when this computer may need it. Resolves when the person has answered, whatever the answer. */
export async function askNetwork(host: string): Promise<void> {
  if (!networkBlocked(host)) return;
  await new Promise<void>((settled) => {
    window.addEventListener("omh-network", () => settled(), { once: true });
    android()!.askNetwork!();
  });
}

/** The app's page in the phone's settings, where a refused permission is given. */
export const openAppSettings = (): void => android()?.openAppSettings?.();
