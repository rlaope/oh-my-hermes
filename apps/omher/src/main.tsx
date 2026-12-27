import { createRoot } from "react-dom/client";
import { App } from "./app/App";
import { BridgeGate } from "./app/BridgeGate";
import { NARROW_QUERY, PHONE_QUERY } from "./app/narrow";
import { phonePage } from "./app/remote";
import { getSessions } from "./sessions/sessions";
import { prepareTerminalStorage } from "./sessions/storageKeys";
import { bootResume } from "./app/resumeBoot";
import { listenSessionEnd } from "./app/sessionEnd";
import { startTermLinks } from "./sessions/termLinkOpen";
import { startTermShare } from "./sessions/termShare";
import { startThemeChoice } from "./sessions/term/theme-choice";
import { resolveTheme } from "./app/theme";
import { readTheme } from "./state/store";
import { learnThisHost } from "./terminal/host";

// The gate (first run, connecting, retry) is drawn before <App> mounts and sets the theme: give it the person's
// theme too, or a light-theme user's first screen is dark.
document.documentElement.dataset.theme = resolveTheme(readTheme());
// And the phone's mark on the page, for the same reason: the gate and portals live outside `.window`, so the phone's
// sizes and touch rings reach them through `:root[data-narrow="true"]`.
const narrowWindow = typeof window !== "undefined" && typeof window.matchMedia === "function" ? window.matchMedia(phonePage() ? NARROW_QUERY : PHONE_QUERY) : null;
const markNarrow = () => {
  if (narrowWindow?.matches) document.documentElement.dataset.narrow = "true";
  else delete document.documentElement.dataset.narrow;
};
markNarrow();
narrowWindow?.addEventListener("change", markNarrow);

function launch() {
  // A reload keeps the shell (and any agent the last page started) alive: stop those before any UI exists.
  void getSessions().reset();
  // This computer's name, once, before any terminal starts: OSC 7 from it counts as local in every terminal.
  void learnThisHost();
  // Quitting or a Windows logoff: save once while the terminals still run, then no automatic save (app/sessionEnd.ts)
  listenSessionEnd();
  // Then put back what was open before omher last closed (an update restart, a quit, a crash); the sessions that
  // continue by themselves start once that reset is done.
  bootResume();
  // omher://terminal/<id> links opened from outside: the ones waiting, then each new one (after the list is back)
  startTermLinks();
  // the status files bots holding a terminal link read, and the requests they leave (shown as cards, typed only on Allow)
  startTermShare();
  // a terminal theme applied from outside (`omher theme apply`), now or while omher was closed
  startThemeChoice();
  createRoot(document.getElementById("root")!).render(
    <BridgeGate>
      <App />
    </BridgeGate>,
  );
  // bench/many/window.mjs only: a dev build started with VITE_OMHER_BENCH drives the many-terminals bench in the page
  if (import.meta.env.DEV && import.meta.env.VITE_OMHER_BENCH) void import("./bench/windowBench").then((b) => b.startBench(String(import.meta.env.VITE_OMHER_BENCH)));
}

if (phonePage()) void prepareTerminalStorage().catch(() => undefined).then(launch);
else launch();
