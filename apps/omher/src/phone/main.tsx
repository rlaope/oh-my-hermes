// The phone's page (docs/OMHER-BOUNDARY.md rule 113): the bots, their chats, what needs an answer, settings. Built on its
// own by vite.phone.config.ts and served by remote/server.mjs. It never starts, resets or closes a terminal.
import { createRoot } from "react-dom/client";
import { invoke } from "@tauri-apps/api/core";
import { resolveTheme } from "../app/theme";
import { noteServerMode, phoneApp } from "../app/remote";
import { getStore, readTheme } from "../state/store";
import { startAppLink } from "./appLink";
import { keepDrafts, openSaved } from "./saved";
import { PhoneApp } from "./PhoneApp";

document.documentElement.dataset.theme = resolveTheme(readTheme());
// always the phone's sizes, held sideways too: portals drawn on <body> take them from here
document.documentElement.dataset.narrow = "true";

openSaved();
// which Hermes the bots are on: with a server's (rule 47) a file of the phone is not offered to a bot
if (phoneApp()) {
  startAppLink();
  noteServerMode(null);
} else invoke<{ mode?: string; host?: string; label?: string }>("bridge_status").then(noteServerMode, () => noteServerMode(null));
keepDrafts(() => {
  const s = getStore().getState();
  return { selected: s.selectedBot, names: s.bots.map((b) => b.name) };
});
createRoot(document.getElementById("root")!).render(<PhoneApp />);
