import { useEffect, useState } from "react";
import { backend, type Backend, type SessionKind } from "./backend";
import { Home } from "./screens/Home";
import { Setup } from "./screens/Setup";
import { TerminalScreen } from "./screens/Terminal";
import { asLinkError, type ConfigView, type LinkError } from "./types";
import { ErrorNotice } from "./ui";

type Screen = "setup" | "home" | "terminal";

const linked = (c: ConfigView) => !!c.link && !!c.pinned_fingerprint;

declare global {
  interface Window {
    /** Android only: MainActivity's bridge for the home-screen widget's tap (src-tauri/gen/android). */
    omhAndroid?: { takeLaunchTarget(): string | null; takeLaunchArt?(): string | null };
  }
}

/** The screen a widget tap asked for, once ("terminal", "hermes" or "home"), or null. */
function takeLaunchTarget(): string | null {
  try {
    return window.omhAndroid?.takeLaunchTarget() ?? null;
  } catch {
    return null;
  }
}

/** The art the tapped widget shows ("wings"), for the splash, or null. */
function takeLaunchArt(): string | null {
  try {
    return window.omhAndroid?.takeLaunchArt?.() ?? null;
  } catch {
    return null;
  }
}

/** The session a launch target opens: "terminal" is omh's, "hermes" the Hermes Agent TUI; anything else none. */
function sessionFor(target: string | null): SessionKind | null {
  if (target === "terminal") return "omh";
  if (target === "hermes") return "hermes";
  return null;
}

// The visible height follows the soft keyboard (the visual viewport), so the terminal and its key bar stay above it.
function useVisualViewport() {
  useEffect(() => {
    const vv = window.visualViewport;
    if (!vv) return;
    const set = () => {
      document.documentElement.style.setProperty("--vvh", `${vv.height}px`);
      window.scrollTo(0, 0);
    };
    set();
    vv.addEventListener("resize", set);
    return () => vv.removeEventListener("resize", set);
  }, []);
}

export function App() {
  const [be, setBe] = useState<Backend | null>(null);
  const [config, setConfig] = useState<ConfigView | null>(null);
  const [screen, setScreen] = useState<Screen>("home");
  const [opened, setOpened] = useState(0);
  const [kind, setKind] = useState<SessionKind>("omh");
  const [art, setArt] = useState<string | null>(null);
  const [fatal, setFatal] = useState<LinkError | null>(null);
  useVisualViewport();

  useEffect(() => {
    backend()
      .then(async (b) => {
        const c = await b.configGet();
        setBe(b);
        setConfig(c);
        const launched = linked(c) ? sessionFor(takeLaunchTarget()) : null;
        const terminal = launched !== null;
        if (launched) {
          setKind(launched);
          setArt(takeLaunchArt());
          setOpened((n) => n + 1);
        }
        setScreen(terminal ? "terminal" : linked(c) ? "home" : "setup");
      })
      .catch((e) => setFatal(asLinkError(e)));
  }, []);

  // A widget tap while the app is already running (MainActivity.onNewIntent).
  useEffect(() => {
    const onLaunch = () => {
      const target = takeLaunchTarget();
      // Setup owns the screen through the save. A widget must never open a session using the old label.
      if (screen === "setup" || !config || !linked(config)) return;
      if (target === "home") {
        // the actions widget's "status": back to Home (the terminal detaches; the session keeps running)
        setArt(null);
        if (screen === "terminal") setScreen("home");
        return;
      }
      const launched = sessionFor(target);
      // the same session already open stays as it is; the other one replaces it (its tmux session keeps running)
      if (!launched || (screen === "terminal" && launched === kind)) return;
      setKind(launched);
      setArt(takeLaunchArt());
      setOpened((n) => n + 1);
      setScreen("terminal");
    };
    window.addEventListener("omh-launch", onLaunch);
    return () => window.removeEventListener("omh-launch", onLaunch);
  }, [config, screen, kind]);

  if (fatal)
    return (
      <div className="screen">
        <main className="scroll" style={{ paddingTop: 24 }}>
          <ErrorNotice error={fatal} />
        </main>
      </div>
    );
  if (!be || !config) return <div className="screen" />;

  if (screen === "setup")
    return (
      <Setup
        be={be}
        config={config}
        onDone={(c) => {
          setConfig(c);
          setScreen("home");
        }}
        onCancel={linked(config) ? () => setScreen("home") : null}
      />
    );
  if (screen === "terminal")
    return (
      <TerminalScreen
        key={opened}
        be={be}
        kind={kind}
        label={config.link?.label ?? "computer"}
        art={art}
        onBack={() => {
          setArt(null);
          setScreen("home");
        }}
        onSetup={() => setScreen("setup")}
        onReopen={() => setOpened((n) => n + 1)}
      />
    );
  return (
    <Home
      be={be}
      config={config}
      onSetup={() => setScreen("setup")}
      onOpen={() => {
        setKind("omh");
        setOpened((n) => n + 1);
        setScreen("terminal");
      }}
    />
  );
}
