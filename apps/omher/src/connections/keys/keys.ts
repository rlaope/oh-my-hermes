// What the model keys view (BOUNDARY rule 126) decides without drawing: whether a key can be sent as it was typed, what
// the page says about where it goes, and the words for a failure.
import type { KeyProvider } from "../../lib/protocol";
import { t, type Key } from "../../i18n";

/** The bridge refuses anything else: Hermes would change it without a word. */
export const keyFits = (key: string): boolean => /^(?!.*\$\{)[!-~]{1,4096}$/.test(key);

/** What the bridge compares with the settings as they are when the key arrives. */
export const seenOf = (r: KeyProvider): string[] => [r.address, ...r.sites.map((x) => x.origin)];

/** An address as a line shows it: with http named, and with the letters of a name that the network knows by others. */
export const siteText = (x: KeyProvider["sites"][number]): string =>
  `${x.origin.startsWith("http://") ? x.origin : x.host}${x.reads_as ? ` (${x.reads_as})` : ""}`;

export function whereText(r: KeyProvider, bot: string): string {
  const site = r.sites.map(siteText).join(", ");
  if (r.address === "default") return t("kv.to.default", { site, name: r.name });
  if (r.address === "other") return t("kv.to.other", { site, name: r.name, bot });
  return site ? t("kv.to.unknown", { site }) : t("kv.to.none");
}

/** The failures after which nothing was done. */
const NOTHING: Record<string, Key> = {
  not_sent: "vl.e.notSent",
  refused: "kv.e.refused",
  real_home_guarded: "kv.e.refused",
  bad_key: "kv.badKey",
  busy: "kv.e.busy",
  bot_offline: "vl.e.botOff",
  forbidden: "kv.phone",
  unsupported: "cn.why.unsupported",
  unread: "kv.e.unread",
  locked: "kv.locked",
};
/** `changed`: nothing was sent, as the page was out of date. Every other word: nobody knows. */
export const keyFailed = (code: string): { kind: "nothing" | "changed" | "unknown"; text: Key } =>
  Object.hasOwn(NOTHING, code) ? { kind: "nothing", text: NOTHING[code] }
  : code === "changed" ? { kind: "changed", text: "kv.e.changed" }
  : code === "not_found" ? { kind: "changed", text: "kv.e.gone" }
  : { kind: "unknown", text: "vl.e.unknown" };
