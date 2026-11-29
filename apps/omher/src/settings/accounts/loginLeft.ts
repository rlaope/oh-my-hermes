// How long a CLI login has left, from the time its status gives (`loginExpiresAt` of `claude auth status --json`):
// "Login: 12 days left", "Login: 5 h left" under a day, "Login: expired" past it. Within three days the row shows it
// in the theme's danger colour. An unknown or unreadable time shows nothing.
import { t } from "../../i18n";

const HOUR = 3600 * 1000;
const DAY = 24 * HOUR;
/** At or under this long left, the line turns red. */
export const LOGIN_SOON_MS = 3 * DAY;

export type LoginLeft = { text: string; soon: boolean };

/** Whether the date part of `iso` (`YYYY-MM-DD…`) names a day its month has. `Date.parse` rolls 11-31 into 12-01
 *  instead of refusing it, so a malformed expiry would show a plausible but wrong count. */
export function realDay(iso: string): boolean {
  const m = /^(\d{4})-(\d{2})-(\d{2})T/.exec(iso);
  if (!m) return false;
  const [y, mo, d] = [Number(m[1]), Number(m[2]), Number(m[3])];
  if (mo < 1 || mo > 12 || d < 1) return false;
  return d <= daysInMonth(y, mo);
}

/** Days in month `mo` (1-12) of year `y` (Gregorian). Plain arithmetic: `Date.UTC` maps years 0-99 to 1900-1999. */
function daysInMonth(y: number, mo: number): number {
  if (mo === 2) return (y % 4 === 0 && y % 100 !== 0) || y % 400 === 0 ? 29 : 28;
  return mo === 4 || mo === 6 || mo === 9 || mo === 11 ? 30 : 31;
}

export function loginLeft(expiresAt: string | null | undefined, nowMs: number): LoginLeft | null {
  if (!expiresAt || !realDay(expiresAt)) return null;
  const at = Date.parse(expiresAt);
  if (!Number.isFinite(at)) return null;
  const left = at - nowMs;
  if (left <= 0) return { text: t("acc.loginExpired"), soon: true };
  const soon = left <= LOGIN_SOON_MS;
  if (left < DAY) return { text: t("acc.loginHours", { n: Math.max(1, Math.floor(left / HOUR)) }), soon };
  const days = Math.floor(left / DAY);
  return { text: days === 1 ? t("acc.loginDay") : t("acc.loginDays", { n: days }), soon };
}
