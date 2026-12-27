// Open a thread in its own app, or a message's http(s) link (a link chip) in the default browser. In the
// desktop app this goes through the Tauri command, which accepts only those (rule 22); in a plain browser
// (dev, e2e) it opens a new tab.
import { phoneApp } from "../app/remote";
import { t } from "../i18n";

export async function openExternal(url: string): Promise<void> {
  if (phoneApp()) {
    const { openInBrowser } = await import("../phone/appLink");
    if (!openInBrowser(url)) throw new Error(t("phone.app.linkFailed"));
    return;
  }
  const w = window as unknown as { __TAURI_INTERNALS__?: unknown };
  if (w.__TAURI_INTERNALS__) {
    const { invoke } = await import("@tauri-apps/api/core");
    await invoke("open_external", { url });
    return;
  }
  const parsed = new URL(url);
  if (parsed.username || parsed.password) throw new Error("Unsupported address");
  window.open(url, "_blank", "noopener");
}
