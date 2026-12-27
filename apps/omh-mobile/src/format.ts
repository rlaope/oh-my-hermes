// How the Home screen writes the status payload's values. A null is something the computer could not observe: it is
// drawn as "—", never as 0, 0% or "no".

import { t, type TextKey } from "./texts";

export const DASH = "—";

export function show(v: string | number | boolean | null | undefined): string {
  if (v === null || v === undefined || v === "") return DASH;
  if (typeof v === "boolean") return v ? "yes" : "no";
  return String(v);
}

/** used / total in 0..1, or null when either is unknown or the total is not positive. */
export function ratio(used: number | null | undefined, total: number | null | undefined): number | null {
  if (used == null || total == null || !Number.isFinite(used) || !Number.isFinite(total) || total <= 0) return null;
  return Math.min(1, Math.max(0, used / total));
}

export function pctText(r: number | null): string {
  return r == null ? DASH : `${Math.round(r * 100)}%`;
}

const UNITS = ["B", "KB", "MB", "GB", "TB", "PB"];

/** Decimal units (1 GB = 10^9 bytes), as the computer's own disk and memory figures usually are. */
export function bytesText(n: number | null | undefined): string {
  if (n == null || !Number.isFinite(n) || n < 0) return DASH;
  let v = n;
  let u = 0;
  while (v >= 1000 && u < UNITS.length - 1) {
    v /= 1000;
    u++;
  }
  const digits = u === 0 || v >= 100 ? 0 : 1;
  return `${v.toFixed(digits)} ${UNITS[u]}`;
}

export function usageText(used: number | null | undefined, total: number | null | undefined): string {
  if (used == null && total == null) return DASH;
  return t("usage", { used: bytesText(used), total: bytesText(total) });
}

export function uptimeText(seconds: number | null | undefined): string {
  if (seconds == null || !Number.isFinite(seconds) || seconds < 0) return DASH;
  const d = Math.floor(seconds / 86400);
  const h = Math.floor((seconds % 86400) / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  if (d > 0) return t("time.dh", { a: d, b: h });
  if (h > 0) return t("time.hm", { a: h, b: m });
  return t("time.m", { b: m });
}

export function loadText(load: number | null | undefined): string {
  return load == null || !Number.isFinite(load) ? DASH : load.toFixed(2);
}

/** The 1-minute load per core in 0..1 for the CPU bar, or null. */
export function loadRatio(load: number | null | undefined, cores: number | null | undefined): number | null {
  return ratio(load, cores);
}

export function countText(n: number | null | undefined): string {
  return n == null ? DASH : String(n);
}

/** "7 / 7" or "—"; a known done with an unknown total shows the done. */
export function progressText(done: number | null | undefined, total: number | null | undefined): string {
  if (done == null && total == null) return DASH;
  return `${show(done)} / ${show(total)}`;
}

/** "just now", "42 s ago", "3 min ago", "2 h ago", "4 d ago" from `then` to `now` (ms). */
export function agoText(then: number | null, now: number): string {
  if (then == null) return DASH;
  const s = Math.max(0, Math.round((now - then) / 1000));
  if (s < 5) return t("ago.now");
  if (s < 60) return t("ago.s", { n: s });
  if (s < 3600) return t("ago.m", { n: Math.floor(s / 60) });
  if (s < 86400) return t("ago.h", { n: Math.floor(s / 3600) });
  return t("ago.d", { n: Math.floor(s / 86400) });
}

export function osText(os: string | null | undefined, version: string | null | undefined, arch: string | null | undefined): string {
  const names: Record<string, string> = { darwin: "macOS", linux: "Linux", windows: "Windows", win32: "Windows" };
  const parts = [os ? names[os] ?? os : null, version, arch].filter((p): p is string => !!p);
  return parts.length ? parts.join(" · ") : DASH;
}

/** Where the power comes from: charging, on the charger but not charging (full, or held there), on a UPS (pmset
 *  "UPS Power"), or on battery. A
 *  charger that is attached but not charging reports `charging: false` with `source: "ac"`, so `charging` alone
 *  cannot tell "on battery". */
export function powerText(charging: boolean | null | undefined, source: string | null | undefined): string {
  const known: Record<string, TextKey> = { ac: "power.ac", battery: "power.battery", ups: "power.ups" };
  if (charging === true) return t("power.charging");
  return source && known[source] ? t(known[source]) : DASH;
}

/** A low battery is a concern only while the computer runs from it. */
export function batteryTone(percent: number | null | undefined, charging: boolean | null | undefined, source: string | null | undefined): "warn" | "bad" | undefined {
  if (percent == null || charging === true || source !== "battery") return undefined;
  if (percent <= 10) return "bad";
  return percent <= 20 ? "warn" : undefined;
}
