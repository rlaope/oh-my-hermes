import { useEffect, useState } from "react";
import { askNetwork, networkBlocked } from "../../omher/src/phone/homeNetwork";
import { backend, type Backend } from "./backend";
import { dropSavedChat } from "./look";
import { Home } from "./screens/Home";
import { Lock } from "./screens/Lock";
import { Setup } from "./screens/Setup";
import { asLinkError, type ConfigView, type LinkError } from "./types";
import { ErrorNotice } from "./ui";

type Screen = "setup" | "home";

const linked = (c: ConfigView) => !!c.link && !!c.pinned_fingerprint;

declare global {
  interface Window {
    /** Android only: MainActivity's bridge (src-tauri/gen/android). */
    omhAndroid?: { takeLaunchTarget(): string | null; takeConnectionCode?(): string | null; setPageLook?(red: number, green: number, blue: number, light: boolean): void };
  }
}

/** The screen a widget tap asked for, once ("chat" or "home"), or null. */
function takeLaunchTarget(): string | null {
  try {
    return window.omhAndroid?.takeLaunchTarget() ?? null;
  } catch {
    return null;
  }
}

/** omher's connection code that opened the app, once, or null. */
const takeCode = (): { text: string; at: number } | null => {
  const text = window.omhAndroid?.takeConnectionCode?.();
  return text ? { text, at: Date.now() } : null;
};

/** The bot chat is omher's own phone page, built into the app (apps/omher/vite.phone-app.config.ts). It leads back here
 *  with `/index.html#home` and `/index.html#setup`. The browser mock has no computer to chat with. */
function openChat(be: Backend): boolean {
  if (be.kind === "mock") return false;
  location.replace("/chat/phone.html");
  return true;
}

// The visible height follows the soft keyboard (the visual viewport), so the button under the form stays above it.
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
  const [code, setCode] = useState<{ text: string; at: number } | null>(null);
  const [asking, setAsking] = useState(false);
  const [fatal, setFatal] = useState<LinkError | null>(null);
  useVisualViewport();

  const start = async (b: Backend) => {
    const c = await b.configGet();
    if (c.locked) {
      setBe(b);
      setConfig(c);
      return;
    }
    if (c.link && linked(c) && networkBlocked(c.link.host)) {
      // a screen first: should Android's answer never come, the app is still there to use
      setBe(b);
      setConfig(c);
      setAsking(true);
      await askNetwork(c.link.host);
    }
    const target = takeLaunchTarget() ?? location.hash.slice(1);
    if (linked(c) && target !== "home" && target !== "setup" && openChat(b)) return;
    setAsking(false);
    setBe(b);
    setCode(takeCode());
    setConfig(c);
    setScreen(linked(c) && target !== "setup" ? "home" : "setup");
  };
  useEffect(() => void backend().then(start).catch((e) => setFatal(asLinkError(e))), []);

  // A widget tap while the app is already running (MainActivity.onNewIntent). Setup owns the screen through the save.
  useEffect(() => {
    const onLaunch = () => {
      if (config?.locked) return; // it is taken after the unlock
      const target = takeLaunchTarget();
      if (be && target === "chat" && screen === "home") openChat(be);
      if (be && target === "setup") {
        setCode(takeCode());
        setScreen("setup");
      }
    };
    window.addEventListener("omh-launch", onLaunch);
    return () => window.removeEventListener("omh-launch", onLaunch);
  }, [be, screen, config]);

  if (fatal)
    return (
      <div className="screen">
        <main className="scroll" style={{ paddingTop: 24 }}>
          <ErrorNotice error={fatal} />
        </main>
      </div>
    );
  if (!be || !config) return <div className="screen" />;
  if (config.locked) return <Lock be={be} onOpen={() => void start(be).catch((e) => setFatal(asLinkError(e)))} />;

  if (screen === "setup")
    return (
      <Setup
        key={`${config.link ? "linked" : "new"} ${code?.at ?? ""}`}
        code={code?.text ?? null}
        be={be}
        config={config}
        onDone={(c) => {
          const [was, is] = [config.link, c.link];
          if (was && is && (was.host !== is.host || was.port !== is.port || was.user !== is.user)) dropSavedChat();
          setConfig(c);
          setCode(null);
          if (!openChat(be)) setScreen("home");
        }}
        onForget={(c) => {
          dropSavedChat();
          setConfig(c);
        }}
        onCancel={linked(config) ? () => setScreen("home") : null}
      />
    );
  return <Home be={be} config={config} asking={asking} onSetup={() => setScreen("setup")} onOpen={() => openChat(be)} />;
}
