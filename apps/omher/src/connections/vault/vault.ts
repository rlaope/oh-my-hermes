// What the saved logins view (BOUNDARY rule 124) decides without drawing: the address a login is saved for, what an edit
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

/** What an edit changes. The address as it was saved is no change, also one omher would not take today (http on another
 *  computer). `moved`: it is a login for somewhere else, so its password is typed again. */
export function changes(row: SavedLogin, address: string, who: string) {
  const kept = address.trim() === row.origin || siteOf(address)?.origin === row.origin;
  const out = { ...(kept ? {} : { address }), ...(who.trim() === row.identifier ? {} : { identifier: who }) };
  return { out, moved: Object.keys(out).length > 0 };
}

/** The failures after which nothing was done, and what to say. */
const NOTHING: Record<string, Key> = {
  not_sent: "vl.e.notSent",
  refused: "vl.e.refused",
  real_home_guarded: "vl.e.refused",
  bad_address: "vl.badAddress",
  bad_username: "vl.e.user",
  needs_password: "vl.e.password",
  bad_otp: "vl.e.otp",
  busy: "vl.e.busy",
  bot_offline: "vl.e.botOff",
  forbidden: "vl.phone",
  unsupported: "cn.why.unsupported",
};
const CHANGED = ["changed", "not_found", "off", "not_installed"];

/** What a failed change means: nothing was done; it met another one; or, for every other word, nobody knows. */
export const failed = (code: string): { kind: "nothing" | "changed" | "unknown"; text: Key } =>
  Object.hasOwn(NOTHING, code) ? { kind: "nothing", text: NOTHING[code] } : code === "locked" ? { kind: "changed", text: "vl.e.locked" } : CHANGED.includes(code) ? { kind: "changed", text: "vl.e.changed" } : { kind: "unknown", text: "vl.e.unknown" };

/** Why the list could not be read. */
export const unread = (code: string): Key =>
  code === "bot_offline" ? "vl.offline" : code === "forbidden" ? "vl.phone" : code === "unsupported" ? "cn.why.unsupported" : "vl.e.failed";

/** The program each manager's own maker ships, which Hermes calls. */
export const PROGRAM: Record<string, string> = { onepassword: "op", bitwarden: "bw" };
/** Their names, for a use found in the chat history: the bot can be off, and its list of managers not there. */
export const MANAGER = { onepassword: "1Password", bitwarden: "Bitwarden" } as const;
export const managerText = (m: LoginManager): Key =>
  !m.installed ? "vl.m.missing" : !m.enabled ? "vl.m.off" : !m.unlocked ? "vl.m.locked" : m.items === null ? "vl.m.open" : "vl.m.openN";
