// What the saved logins view (BOUNDARY rule 123) decides without drawing: the address a login is saved for, what an edit
// sends, and the words for a failure.
import type { LoginManager, SavedLogin } from "../../lib/protocol";
import type { Key } from "../../i18n";
import { loopback } from "../../chat/cards/SecureCard";

/** The site an address stands for, as the bridge will save it: https, or http on this computer. It is only shown here;
 *  the bridge decides again. */
export function siteOf(text: string): { origin: string; host: string } | null {
  const typed = text.trim();
  if (!typed || /[\s\\]/.test(typed)) return null;
  try {
    const u = new URL(typed.includes("://") ? typed : `https://${typed}`);
    if (u.username || u.password || !u.host) return null;
    if (u.protocol !== "https:" && !(u.protocol === "http:" && loopback(u.host))) return null;
    return { origin: u.origin, host: u.host };
  } catch {
    return null;
  }
}

/** The name as it was typed when the network knows it by another one: letters of two alphabets can look alike. */
export const looksLike = (text: string, host: string): string =>
  host.includes("xn--") && /[^\x00-\x7f]/.test(text) ? text.trim().replace(/^[a-z]+:\/\//i, "").split("/")[0] : "";

/** Another saved login for the same site and username. */
export const twin = (rows: readonly SavedLogin[], address: string, who: string, not = ""): SavedLogin | undefined => {
  const origin = siteOf(address)?.origin;
  return rows.find((r) => r.id !== not && r.origin === origin && r.identifier.toLowerCase() === who.trim().toLowerCase());
};

/** What an edit changes. `moved`: it is a login for somewhere else, so its password is typed again. */
export function changes(row: SavedLogin, address: string, who: string) {
  const origin = siteOf(address)?.origin;
  const out = { ...(origin !== row.origin ? { address } : {}), ...(who.trim() !== row.identifier ? { identifier: who } : {}) };
  return { out, moved: Object.keys(out).length > 0 };
}

const FAIL: Record<string, Key> = {
  not_sent: "vl.e.notSent",
  unknown: "vl.e.unknown",
  timeout: "vl.e.unknown",
  changed: "vl.e.changed",
  not_found: "vl.e.changed",
  refused: "vl.e.refused",
  bad_address: "vl.badAddress",
  bad_username: "vl.e.user",
  needs_password: "vl.e.password",
  bad_otp: "vl.e.otp",
  busy: "vl.e.busy",
  off: "vl.e.changed",
  not_installed: "vl.e.changed",
  bot_offline: "vl.offline",
  forbidden: "vl.phone",
  unsupported: "cn.why.unsupported",
};
export const failText = (code: string): Key => FAIL[code] ?? "vl.e.failed";
/** After these the list may be another one than the page shows. */
export const stale = (code: string) => ["unknown", "timeout", "changed", "not_found", "off", "not_installed", "bot_offline"].includes(code);

/** The program each manager's own maker ships, which Hermes calls. */
export const PROGRAM: Record<string, string> = { onepassword: "op", bitwarden: "bw" };
export const managerText = (m: LoginManager): Key =>
  !m.installed ? "vl.m.missing" : !m.enabled ? "vl.m.off" : !m.unlocked ? "vl.m.locked" : m.items === null ? "vl.m.open" : "vl.m.openN";
