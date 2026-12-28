// What the app keys view (BOUNDARY rule 127) decides without drawing: whether an address can be sent, what the page says
// about it, and the words for a failure. The bridge decides again.
import type { AppKey } from "../../lib/protocol";
import type { Key } from "../../i18n";
import { siteOf } from "../vault/vault";
import type { Failed } from "./useKeyList";

/** Hermes builds the name of the key's variable from it. */
export const nameFits = (name: string): boolean => /^[a-z0-9][a-z0-9_-]{0,63}$/.test(name);

/** Addresses no app is reached at, a cloud machine's own settings among them, also as the IPv4 address inside an IPv6 one. */
const REFUSED =
  /^(?:169\.254\.|0\.0\.0\.0$|100\.100\.100\.200$|168\.63\.129\.16$|metadata\.(?:google\.internal|goog)\.?$|\[(?:fe[89ab]|::\]$|fd00:ec2::254\]|fd20:ce::254\]|2002:a9fe:|(?:::|::ffff:|64:ff9b::)(?:a9fe:|0:0\]|6464:64c8\]|a83f:8110\])))/;

/** Where an app's address leads, or null for one omher does not send. Hermes fills ${NAME} in when it connects, so an
 *  address with it could send a stored key to whoever wrote it. The browser has turned number forms into plain ones. */
export function appSite(text: string): { origin: string; host: string } | null {
  if (/[${}]/.test(text) || text.trim().length > 2048) return null;
  const site = siteOf(text);
  if (!site) return null;
  const host = new URL(site.origin).hostname;
  return REFUSED.test(host) ? null : site;
}

/** A computer in the person's own network, not on the internet. This computer itself is another matter. */
export function inNetwork(origin: string): boolean {
  const host = new URL(origin).hostname.replace(/\.$/, "");
  const four = /^(\d+)\.(\d+)\.\d+\.\d+$/.exec(host);
  if (four) {
    const [a, b] = [Number(four[1]), Number(four[2])];
    return a === 10 || (a === 172 && b >= 16 && b < 32) || (a === 192 && b === 168) || (a === 100 && b >= 64 && b < 128);
  }
  if (host.startsWith("[")) return /^\[f[cd]/.test(host);
  return host !== "localhost" && (!host.includes(".") || /\.(?:local|lan|internal|home\.arpa)$/.test(host));
}

/** Why no key can be set for an app here. */
export const WHY: Record<Exclude<AppKey["why"], "">, Key> = {
  program: "ak.why.program",
  locked: "kv.locked",
  address: "ak.why.address",
  oauth: "ak.why.oauth",
  headers: "ak.why.headers",
  taken: "ak.why.taken",
};

/** The failures after which nothing was done. */
const NOTHING: Record<string, Key> = {
  not_sent: "vl.e.notSent",
  refused: "kv.e.refused",
  real_home_guarded: "kv.e.refused",
  bad_key: "kv.badKey",
  bad_name: "ak.badName",
  bad_address: "ak.badAddress",
  leads_inside: "ak.e.inside",
  exists: "ak.e.exists",
  name_taken: "ak.e.taken",
  busy: "kv.e.busy",
  bot_offline: "vl.e.botOff",
  forbidden: "kv.phone",
  unsupported: "cn.why.unsupported",
  unread: "ak.e.unread",
  locked: "kv.locked",
};
export const appFailed = (code: string): Failed =>
  Object.hasOwn(NOTHING, code) ? { kind: "nothing", text: NOTHING[code] }
  : code === "changed" ? { kind: "changed", text: "ak.e.changed" }
  : code === "not_found" ? { kind: "changed", text: "ak.e.gone" }
  : code === "key_only" ? { kind: "unknown", text: "ak.e.keyOnly" }
  : code === "no_key" ? { kind: "unknown", text: "ak.e.noKey" }
  : { kind: "unknown", text: "vl.e.unknown" };
