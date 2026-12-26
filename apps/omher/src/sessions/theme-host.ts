// The desktop shell's side of terminal themes kept as files (BOUNDARY rule 120, src-tauri/src/term_themes.rs). The
// shell reads and checks the folders, tells the page when one changed, writes a theme the person changed in Settings,
// and opens the system's dialog for a picture. The page names a theme by its id and never sends or hears a path. In a
// plain browser (dev, e2e) e2e injects a stand-in as `window.__omherThemeHost`; without one, and on a phone's page (the
// folders are the other computer's), there is none, and Settings offers no background.
import { phonePage } from "../app/remote";
import type { FileTheme, ThemeEntry } from "./term/theme-files";

export interface ThemeHost {
  read(): Promise<ThemeEntry[]>;
  /** Hear that something in the folders changed. */
  onChange(fn: () => void): void;
  /** Write a theme. `base`: the stamp of the file the change was made from; null makes a new one. `drop`: a picture the
   *  person removed or replaced. Throws "changed" when the file is another one by now, "exists" when the folder is there. */
  save(theme: FileTheme, base: string | null, drop: string | null): Promise<ThemeEntry>;
  picture(id: string): Promise<ArrayBuffer>;
  /** The picked file's bytes; null when the person closed the dialog. */
  pickPicture(title: string): Promise<ArrayBuffer | null>;
  /** Put a JPEG in a theme's folder and hear its file name. */
  putPicture(id: string, jpeg: Uint8Array): Promise<string>;
}

declare global {
  interface Window {
    __omherThemeHost?: ThemeHost;
  }
}

const EVENT = "omher-term-themes-changed"; // term_themes.rs
const core = () => import("@tauri-apps/api/core");

const tauriHost: ThemeHost = {
  read: async () => (await core()).invoke<ThemeEntry[]>("term_themes_read"),
  onChange: (fn) => void import("@tauri-apps/api/event").then(({ listen }) => listen(EVENT, fn)).catch(() => undefined),
  save: async (theme, base, drop) => (await core()).invoke<ThemeEntry>("term_theme_save", { theme, base, drop }),
  picture: async (id) => (await core()).invoke<ArrayBuffer>("term_theme_picture", { id }),
  async pickPicture(title) {
    const bytes = await (await core()).invoke<ArrayBuffer>("term_theme_pick_picture", { title });
    return bytes.byteLength ? bytes : null;
  },
  putPicture: async (id, jpeg) => (await core()).invoke<string>("term_theme_put_picture", jpeg, { headers: { theme: id } }),
};

export function themeHost(): ThemeHost | null {
  if (typeof window === "undefined" || phonePage()) return null;
  if (window.__omherThemeHost) return window.__omherThemeHost;
  return "__TAURI_INTERNALS__" in window ? tauriHost : null;
}
