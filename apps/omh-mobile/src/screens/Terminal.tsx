import { useEffect, useRef, useState } from "react";
import { Terminal } from "@xterm/xterm";
import { FitAddon } from "@xterm/addon-fit";
import "@xterm/xterm/css/xterm.css";
import type { Backend, SessionKind } from "../backend";
import { ART_KINDS } from "../splash/art";
import { LaunchSplash } from "../splash/LaunchSplash";
import { captureLanding, screenHasContent } from "../terminal/landing";
import { arrowSeq, isTerminalReport, withCtrl } from "../terminal/keys";
import { Reattach } from "../terminal/reattach";
import { WriteQueue } from "../terminal/writeQueue";
import { HERMES_SPLASH_COLORS, MONO, SPLASH_COLORS, TERM_THEME } from "../terminal/theme";
import { asLinkError, type LinkError } from "../types";
import { ErrorNotice, Icon, needsSetup } from "../ui";

interface Props {
  be: Backend;
  /** omh's mobile session, or the Hermes Agent TUI. */
  kind: SessionKind;
  label: string;
  /** The art to open the splash on (a tapped art widget's), else a random one. */
  art?: string | null;
  onBack: () => void;
  onSetup: () => void;
  onReopen: () => void;
}

type Ended = { code: number | null };

const enc = new TextEncoder();
/** How long the first screen must stay unchanged before the splash flies to it, and the most it waits. */
const SETTLE_MS = 400;
const SETTLE_MAX_MS = 3000;

function endedTitle(code: number | null, kind: SessionKind): string {
  if (code === null) return "The connection closed";
  if (code === 127) return kind === "hermes" ? "hermes is not on the computer" : "omh is not on the computer";
  return "The session ended";
}

function endedText(code: number | null, kind: SessionKind): string {
  if (code === null) return "With tmux on the computer, the session keeps running there; opening it again attaches to it.";
  if (kind === "hermes") {
    if (code === 127) return "hermes (or omh) was not found on the computer's login PATH.";
    if (code === 0) return "Hermes ended. Opening again attaches to hermes-mobile if it is still running.";
    return `hermes exited (code ${code}). The next open starts a new session.`;
  }
  if (code === 127) return "omh was not found on the computer's login PATH.";
  if (code === 0) return "The session ended. Opening again attaches to omh-mobile if it is still running.";
  return `omh exited (code ${code}). The next open starts a new session.`;
}

const KEYS: { label: string; aria: string; seq?: string; arrow?: "A" | "B" | "C" | "D"; ctrl?: true }[] = [
  { label: "esc", aria: "Escape", seq: "\x1b" },
  { label: "tab", aria: "Tab", seq: "\t" },
  { label: "ctrl", aria: "Control (applies to the next key)", ctrl: true },
  { label: "↑", aria: "Up", arrow: "A" },
  { label: "↓", aria: "Down", arrow: "B" },
  { label: "←", aria: "Left", arrow: "D" },
  { label: "→", aria: "Right", arrow: "C" },
  { label: "|", aria: "Pipe", seq: "|" },
  { label: "~", aria: "Tilde", seq: "~" },
  { label: "/", aria: "Slash", seq: "/" },
];

export function TerminalScreen({ be, kind, label, art, onBack, onSetup, onReopen }: Props) {
  const wrapRef = useRef<HTMLDivElement>(null);
  const hostRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const termRef = useRef<Terminal | null>(null);
  const sendRef = useRef<(s: string) => void>(() => undefined);
  const [ctrl, setCtrl] = useState(false);
  const ctrlRef = useRef(false);
  const [splash, setSplash] = useState(true);
  const [error, setError] = useState<LinkError | null>(null);
  const [ended, setEnded] = useState<Ended | null>(null);

  const setCtrlOn = (on: boolean) => {
    ctrlRef.current = on;
    setCtrl(on);
  };

  useEffect(() => {
    const wrap = wrapRef.current!;
    const host = hostRef.current!;
    const canvas = canvasRef.current!;
    const term = new Terminal({
      fontFamily: MONO,
      fontSize: 13,
      lineHeight: 1,
      theme: TERM_THEME,
      cursorBlink: true,
      scrollback: 5000,
      allowProposedApi: false,
    });
    termRef.current = term;
    const fit = new FitAddon();
    term.loadAddon(fit);
    term.open(host);
    fit.fit();

    const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
    const artParam = new URLSearchParams(location.search).get("art") ?? art;
    const sp = reduced
      ? null
      : new LaunchSplash(canvas, {
          name: `${kind} @ ${label}`,
          colors: kind === "hermes" ? HERMES_SPLASH_COLORS : SPLASH_COLORS,
          fontFamily: MONO,
          kind: ART_KINDS.find((k) => k.name === artParam),
          onGone: () => setSplash(false),
        });
    if (!sp) setSplash(false);

    let id: number | null = null;
    let disposed = false;
    let landed = false;
    let checkPending = false;
    const land = () => {
      if (landed) return;
      landed = true;
      sp?.land(captureLanding(term, wrap));
    };
    // The first non-blank screen, looked for once per frame after writes (Omalauncher's firstContent()), then left to
    // settle: a TUI paints in bursts (a resume notice, then its full screen), and the art should become the screen the
    // person will use, not a first line of it. Land once the output has been quiet for SETTLE_MS, or SETTLE_MAX_MS
    // after the first content at the latest.
    let contentAt: number | null = null;
    let settle: ReturnType<typeof setTimeout> | null = null;
    const scheduleCheck = () => {
      if (landed || checkPending) return;
      checkPending = true;
      requestAnimationFrame(() => {
        checkPending = false;
        if (disposed || landed || !screenHasContent(term)) return;
        const now = performance.now();
        contentAt ??= now;
        if (settle !== null) clearTimeout(settle);
        if (now - contentAt >= SETTLE_MAX_MS) land();
        else settle = setTimeout(() => !disposed && land(), SETTLE_MS);
      });
    };
    // keystrokes in order, the ones typed before the session id arrives included
    const queue = new WriteQueue((sid, b) => be.sessionWrite(sid, b));
    const send = (s: string) => {
      land();
      queue.push(enc.encode(s));
    };
    const sendBytes = (b: Uint8Array) => {
      land();
      queue.push(b);
    };
    sendRef.current = send;
    term.onData((d) => {
      // xterm.js answers the remote's queries (device attributes, cursor position, focus) through onData too. tmux
      // asks on attach, before it draws anything; such an answer is not the person typing and must not end the splash
      // on a blank screen.
      if (isTerminalReport(d)) {
        queue.push(enc.encode(d));
        return;
      }
      if (ctrlRef.current) {
        setCtrlOn(false);
        const c = withCtrl(d);
        if (c) return send(c);
      }
      send(d);
    });
    term.onBinary((d) => sendBytes(Uint8Array.from(d, (c) => c.charCodeAt(0) & 255)));
    term.onResize(({ cols, rows }) => {
      if (id !== null) void be.sessionResize(id, cols, rows).catch(() => undefined);
    });
    const ro = new ResizeObserver(() => {
      try {
        fit.fit();
      } catch {
        /* a hidden or zero-size box: the next resize fits */
      }
    });
    ro.observe(wrap);

    // A channel lost while the app was in the background (Android cuts a background app's network) is opened again
    // when the page is visible; the tmux session on the computer kept running and redraws on attach.
    const reattach = new Reattach();
    const open = () => {
      const opened = { cols: term.cols, rows: term.rows };
      reattach.opened(document.hidden);
      be.sessionOpen(
        kind,
        opened.cols,
        opened.rows,
        (bytes) => {
          if (!disposed) term.write(bytes, scheduleCheck);
        },
        (code) => {
          if (disposed) return;
          const action = reattach.exited(code, document.hidden);
          if (action === "wait") return;
          if (action === "reattach") return reopen();
          land();
          setEnded({ code });
        },
      ).then(
        (sid) => {
          if (disposed) {
            void be.sessionClose(sid);
            return;
          }
          id = sid;
          // a resize while the session was opening (the soft keyboard coming up, say) had no session to go to
          if (term.cols !== opened.cols || term.rows !== opened.rows) void be.sessionResize(sid, term.cols, term.rows).catch(() => undefined);
          queue.setId(sid);
          if (!sp) term.focus();
        },
        (e) => {
          if (disposed) return;
          sp?.dispose();
          setSplash(false);
          setError(asLinkError(e));
        },
      );
    };
    const reopen = () => {
      id = null;
      queue.detach();
      open();
    };
    const onVisibility = () => {
      if (document.hidden) reattach.hidden();
      else if (reattach.visible() && !disposed) reopen();
    };
    document.addEventListener("visibilitychange", onVisibility);
    open();
    term.focus();

    return () => {
      disposed = true;
      document.removeEventListener("visibilitychange", onVisibility);
      if (settle !== null) clearTimeout(settle);
      queue.close();
      ro.disconnect();
      sp?.dispose();
      if (id !== null) void be.sessionClose(id);
      term.dispose();
      termRef.current = null;
    };
  }, [be, kind, label]);

  const press = (k: (typeof KEYS)[number]) => {
    const term = termRef.current;
    if (k.ctrl) return setCtrlOn(!ctrlRef.current);
    let seq = k.seq ?? "";
    if (k.arrow) {
      seq = arrowSeq(k.arrow, !!term?.modes.applicationCursorKeysMode, ctrlRef.current);
    } else if (ctrlRef.current) {
      seq = withCtrl(seq) ?? seq;
    }
    if (ctrlRef.current) setCtrlOn(false);
    sendRef.current(seq);
  };

  return (
    <div className="term-screen">
      <header className="term-bar">
        <button className="icon-btn" aria-label="Back to Home (the session keeps running)" onClick={onBack}>
          {Icon.back}
        </button>
        <div className="label">
          <b className={kind}>{kind}</b> @ {label}
        </div>
      </header>
      <div className="term-wrap" ref={wrapRef} onClick={() => termRef.current?.focus()}>
        <div className="term-host" ref={hostRef} />
        <canvas className="splash" ref={canvasRef} style={{ display: splash ? "block" : "none" }} aria-hidden />
        {error && (
          <div className="term-over">
            <ErrorNotice error={error}>
              <div className="btn-row">
                {needsSetup(error) ? (
                  <button className="btn small" onClick={onSetup}>
                    Check on the setup screen
                  </button>
                ) : (
                  <button className="btn small" onClick={onReopen}>
                    Try again
                  </button>
                )}
                <button className="btn small" onClick={onBack}>
                  Home
                </button>
              </div>
            </ErrorNotice>
          </div>
        )}
        {ended && !error && (
          <div className="term-over">
            <div className="notice">
              <div className="title">{endedTitle(ended.code, kind)}</div>
              <p className="hint">{endedText(ended.code, kind)}</p>
              <div className="btn-row">
                <button className="btn small" onClick={onReopen}>
                  Open again
                </button>
                <button className="btn small" onClick={onBack}>
                  Home
                </button>
              </div>
            </div>
          </div>
        )}
      </div>
      <nav className="keys" aria-label="Extra keys">
        {KEYS.map((k) => (
          <button
            key={k.label}
            aria-label={k.aria}
            aria-pressed={k.ctrl ? ctrl : undefined}
            className={k.ctrl && ctrl ? "on" : undefined}
            // keep the terminal's focus (and the soft keyboard) while a key is pressed
            onPointerDown={(e) => e.preventDefault()}
            onClick={() => press(k)}
          >
            {k.label}
          </button>
        ))}
      </nav>
    </div>
  );
}
