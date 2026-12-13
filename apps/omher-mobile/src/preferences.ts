import { LANGS, setLang, type Lang } from "../../omher/src/i18n";
import { validFingerprint, validPort, type Server } from "./tunnel";

export const SERVERS_KEY = "omher.mobile.servers";
const LANG_KEY = "omher.mobile.lang";
const THEME_KEY = "omher.mobile.theme";

export type Theme = "system" | "dark" | "light";

function get(key: string): string | null {
  try { return localStorage.getItem(key); }
  catch { return null; }
}

function put(key: string, value: string) {
  try { localStorage.setItem(key, value); }
  catch { /* Preferences are available for this app session. */ }
}

export function readServers(): Server[] {
  try {
    const value: unknown = JSON.parse(get(SERVERS_KEY) ?? "[]");
    if (!Array.isArray(value)) return [];
    const servers = new Map<string, Server>();
    for (const s of value) {
      if (!s || typeof s.id !== "string" || !s.id || typeof s.label !== "string" || !s.label ||
          typeof s.host !== "string" || !s.host || !validPort(s.port)) continue;
      const id = s.id, label = s.label, host = s.host, port = s.port;
      if (s.kind === "manual") servers.set(id, { kind: "manual", id, label, host, port });
      if (s.kind === "ssh" && typeof s.user === "string" && s.user &&
          typeof s.pinned === "string" && validFingerprint(s.pinned)) {
        servers.set(id, { kind: "ssh", id, label, host, port, user: s.user, pinned: s.pinned });
      }
    }
    return [...servers.values()];
  } catch { return []; }
}

export function saveServers(servers: Server[]) {
  const metadata = servers.map(({ kind, id, label, host, port, ...ssh }) => (
    kind === "ssh" && "pinned" in ssh
      ? { kind, id, label, host, port, user: ssh.user, pinned: ssh.pinned }
      : { kind, id, label, host, port }
  ));
  put(SERVERS_KEY, JSON.stringify(metadata));
}

export function mobileLanguage(): Lang {
  const value = get(LANG_KEY) as Lang;
  return LANGS.includes(value) ? value : "en";
}

export function changeLanguage(value: Lang) {
  setLang(value);
  put(LANG_KEY, value);
}

export function mobileTheme(): Theme {
  const value = get(THEME_KEY);
  return value === "dark" || value === "light" ? value : "system";
}

export function changeTheme(value: Theme) { put(THEME_KEY, value); }
