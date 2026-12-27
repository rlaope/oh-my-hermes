// What the model keys view (BOUNDARY rule 126) decides without drawing: whether a key can be sent as it was typed, what
// the page says about where it goes, and the words for a failure.
import type { KeyProvider } from "../../lib/protocol";
import { t, type Key } from "../../i18n";
import { authCommand } from "../../settings/providers/authHost";

/** The bridge refuses anything else: Hermes would change it without a word. */
export const keyFits = (key: string): boolean => /^(?!.*\$\{)[!-~]{1,4096}$/.test(key);

/** What the bridge compares with the settings as they are when the key arrives. */
export const seenOf = (r: KeyProvider): string[] => [r.address, ...[...r.sites, ...r.also].map((x) => x.origin)];

/** Whether the bot has a key for the provider that Remove takes away. */
export const hasKey = (r: KeyProvider): boolean => r.saved || r.store;

/** An address as a line shows it: with http named, and with the letters of a name that the network knows by others. */
export const siteText = (x: KeyProvider["sites"][number]): string =>
  `${x.origin.startsWith("http://") ? x.origin : x.host}${x.reads_as ? ` (${x.reads_as})` : ""}`;

/** Where a saved key goes: the provider's address, every other one, and a use whose address nobody can read. */
export const goesText = (r: KeyProvider, bot: string): string =>
  [
    whereText(r, bot),
    r.also.length ? t("kv.to.also", { site: r.also.map(siteText).join(", "), bot }) : "",
    r.unclear ? t("kv.to.unclear", { place: r.unclear, bot }) : "",
  ].filter(Boolean).join("\n"); // one statement to a line
/** How a key can still be set when omher saves none: Hermes' own command. A key that is there would stay in use. `bot`: its id. */
export const wayText = (r: KeyProvider, bot: string): string =>
  r.unclear ? [t("kv.unclear.way", { cmd: authCommand(r.id, bot) }), hasKey(r) ? t("kv.unclear.first") : ""].filter(Boolean).join("\n") : "";
/** Nothing about it needs a warning. */
export const plainWay = (r: KeyProvider): boolean => r.address === "default" && !r.also.length && !r.unclear;

/** The other keys that neither a save nor a removal takes away: a numbered one, or one the settings name. */
export const leftText = (r: KeyProvider): string => (r.pointed.length ? t("kv.stays.pointed", { names: r.pointed.join(", "), name: r.name }) : "");
/** The provider's other keys, which a save leaves and Hermes may use instead of the new one; "" when there are none. */
export const staysText = (r: KeyProvider): string =>
  [
    r.others.length ? t("kv.stays.names", { names: r.others.join(", "), name: r.name }) : "",
    leftText(r),
    r.store ? t("kv.stays.store", { name: r.name }) : "",
  ].filter(Boolean).join("\n"); // one statement to a line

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
/** `changed`: nothing was done, as the page was out of date. Every other word: nobody knows. */
export const keyFailed = (code: string): { kind: "nothing" | "changed" | "unknown"; text: Key } =>
  Object.hasOwn(NOTHING, code) ? { kind: "nothing", text: NOTHING[code] }
  : code === "changed" ? { kind: "changed", text: "kv.e.changed" }
  : code === "unclear" ? { kind: "changed", text: "kv.e.unclear" }
  : code === "nothing" ? { kind: "changed", text: "kv.e.nothing" }
  : code === "not_found" ? { kind: "changed", text: "kv.e.gone" }
  : { kind: "unknown", text: "vl.e.unknown" };
