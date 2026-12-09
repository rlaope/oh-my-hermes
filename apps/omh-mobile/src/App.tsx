import { useEffect, useState } from "react";
import { backend, type Backend } from "./backend";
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
    omhAndroid?: { takeLaunchTarget(): string | null };
  }
}

/** The screen a widget tap asked for, once ("terminal"), or null. */
function takeLaunchTarget(): string | null {
  try {
    return window.omhAndroid?.takeLaunchTarget() ?? null;
  } catch {
    return null;
  }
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
  const [fatal, setFatal] = useState<LinkError | null>(null);
  useVisualViewport();

  useEffect(() => {
    backend()
      .then(async (b) => {
        const c = await b.configGet();
        setBe(b);
        setConfig(c);
        const terminal = linked(c) && takeLaunchTarget() === "terminal";
        if (terminal) setOpened((n) => n + 1);
        setScreen(terminal ? "terminal" : linked(c) ? "home" : "setup");
      })
      .catch((e) => setFatal(asLinkError(e)));
  }, []);

  // A widget tap while the app is already running (MainActivity.onNewIntent).
  useEffect(() => {
    const onLaunch = () => {
      const target = takeLaunchTarget();
      if (target !== "terminal" || !config || !linked(config) || screen === "terminal") return;
      setOpened((n) => n + 1);
      setScreen("terminal");
    };
    window.addEventListener("omh-launch", onLaunch);
    return () => window.removeEventListener("omh-launch", onLaunch);
  }, [config, screen]);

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
        label={config.link?.label ?? "computer"}
        onBack={() => setScreen("home")}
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
        setOpened((n) => n + 1);
        setScreen("terminal");
      }}
    />
  );
}
