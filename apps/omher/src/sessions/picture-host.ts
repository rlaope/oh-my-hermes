// The desktop shell's side of a terminal background picture (BOUNDARY rule 120, src-tauri/src/term_background.rs): it
// opens the system's file dialog itself and hands back the picked bytes, and keeps, reads and removes omher's own copy
// by the id it made. The page never sends or hears a path. In a plain browser (dev, e2e) e2e injects a stand-in as
// `window.__omherPictureHost`; without one, and on a phone's page (the copies are the server's), there is none, and
// Settings offers no picture.
import { phonePage } from "../app/remote";

export interface PictureHost {
  /** The picked file's bytes; null when the person closed the dialog. */
  pick(title: string): Promise<ArrayBuffer | null>;
  /** Keep a JPEG and hear its id. */
  save(jpeg: Uint8Array): Promise<string>;
  read(id: string): Promise<ArrayBuffer>;
  remove(id: string): Promise<void>;
}

declare global {
  interface Window {
    __omherPictureHost?: PictureHost;
  }
}

const core = () => import("@tauri-apps/api/core");

const tauriHost: PictureHost = {
  async pick(title) {
    const bytes = await (await core()).invoke<ArrayBuffer>("term_background_pick", { title });
    return bytes.byteLength ? bytes : null;
  },
  save: async (jpeg) => (await core()).invoke<string>("term_background_save", jpeg),
  read: async (id) => (await core()).invoke<ArrayBuffer>("term_background_read", { id }),
  remove: async (id) => (await core()).invoke<void>("term_background_remove", { id }),
};

export function pictureHost(): PictureHost | null {
  if (typeof window === "undefined" || phonePage()) return null;
  if (window.__omherPictureHost) return window.__omherPictureHost;
  return "__TAURI_INTERNALS__" in window ? tauriHost : null;
}
