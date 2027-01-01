// While the Tauri shell's bridge is not up, say so on one centred screen instead of an empty app.
// Outside Tauri (browser dev, e2e against the mock) there is no shell to ask and the app renders directly,
// unless the page sets `window.__OMHER_GATE__` (the e2e stand-in for the shell).
//
// When Hermes itself is missing, the first-run screen offers to install Hermes and oh-my-hermes: a first-use
// welcome opens a review with two steps (Get ready with Install; Connect an AI account, which happens next in the
// chat). The shell runs one fixed command (OMH's one-line installer with `omher`, without the app); the page only
// presses the button and shows the output. The command, the full output and the way to a server over SSH sit under
// Details, closed at first, so a person who never used a terminal sees no shell text. A failed install is named in
// one sentence (classifyInstallFailure) with Try again.
import { Fragment, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { OmherMark } from "../ui";
import "./gate.css";
import { lang, t } from "../i18n";
import { hermesInstalled } from "../onboarding/omhPrompt";
import mark from "../assets/omher-mark.png";
import { FirstLight, GateLanguages, firstLocalSetup } from "./FirstLight";
import type { Bootstrap, CheckResult, FailKind } from "../peers/host";
import { UpdateButton } from "../sidebar/UpdateButton";
import "../sidebar/sidebar.css";
import { CHANGE_SERVER_EVENT, noteServerMode, serverLabel } from "./remote";
import { RemoteConnect } from "./RemoteConnect";
import { WslConnect } from "./WslConnect";

/** `bridge_status`. Local mode may name `missing: "hermes"`; WSL2 mode (rule 136) names `distro`;
 *  remote-only mode (rule 47) names the server's `host` and never `missing` (connecting and reconnecting
 *  both read `starting`, with the last failure line in `error`). */
export type BridgeState = {
  state: "ready" | "starting" | "failed";
  error?: string;
  missing?: "hermes";
  mode?: "local" | "wsl" | "remote";
  distro?: string;
  host?: string;
  port?: number;
};
export type InstallEvent = { kind: "line"; text: string } | { kind: "exit"; code: number | null };

/** `wsl_list`, `wsl_probe`, `wsl_status`, `wsl_use`, `wsl_leave` (Windows opt-in WSL2 backend, rule 136). */
export type WslDistro = { name: string; version: number; state: string; default: boolean };
export type WslProbe = { distro: string; ok: boolean; python?: string; home?: string; error?: string };
export type WslStatus = { mode: "local" } | { mode: "wsl"; distro: string };

/** `remote_status`, `remote_use` and `remote_leave`: the mode file and its link. */
export type RemoteStatus =
  | { mode: "local" }
  | {
      mode: "remote";
      host: string;
      port?: number;
      label: string;
      state: "connecting" | "connected" | "reconnecting" | "failed";
      kind?: FailKind;
      reason?: string;
      attempt?: number;
    };

/** The shell's commands, or the e2e stand-in. The remote ones are optional so an older stand-in still loads. */
export interface GateShell {
  status(): Promise<BridgeState>;
  retry(): Promise<void>;
  installCommand(): Promise<string>;
  install(onEvent: (e: InstallEvent) => void): Promise<number | null>;
  /** `peers_hosts`: names from ~/.ssh/config. */
  hosts?(): Promise<string[]>;
  /** `remote_check`: one link up, nothing written; fails with `{kind, line}`. */
  remoteCheck?(host: string, port?: number, bootstrap?: Bootstrap): Promise<CheckResult>;
  /** `peers_check_close`: a Check link no Connect took. */
  remoteCheckClose?(check: string): Promise<void>;
  /** `remote_use`: writes ~/.omher/remote.json and switches to that server now (adopting the checked link). */
  remoteUse?(label: string, host: string, port: number | undefined, check: string | undefined, bootstrap?: Bootstrap): Promise<RemoteStatus>;
  /** `remote_leave`: deletes the file, stops the link, starts this computer's bridge again. */
  remoteLeave?(): Promise<RemoteStatus>;
  remoteStatus?(): Promise<RemoteStatus>;
  /** `wsl_list`: installed WSL distributions on Windows (empty on non-Windows). */
  wslList?(): Promise<WslDistro[]>;
  /** `wsl_probe`: checks whether a WSL2 distribution has Hermes installed. */
  wslProbe?(distro: string): Promise<WslProbe>;
  /** `wsl_use`: writes ~/.omher/wsl.json and restarts the bridge inside that WSL2 distribution. */
  wslUse?(distro: string): Promise<WslStatus>;
  /** `wsl_leave`: removes ~/.omher/wsl.json and returns to the native Windows bridge. */
  wslLeave?(): Promise<WslStatus>;
  wslStatus?(): Promise<WslStatus>;
}

const inTauri = () => typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;

async function tauriShell(): Promise<GateShell> {
  const { invoke, Channel } = await import("@tauri-apps/api/core");
  return {
    status: () => invoke<BridgeState>("bridge_status"),
    retry: () => invoke<void>("bridge_retry"),
    installCommand: () => invoke<string>("install_engine_command"),
    install: (onEvent) => {
      const ch = new Channel<InstallEvent>();
      ch.onmessage = onEvent;
      return invoke<number | null>("install_engine", { onEvent: ch });
    },
    hosts: () => invoke<string[]>("peers_hosts"),
    remoteCheck: (host, port, bootstrap) => invoke<CheckResult>("remote_check", { host, port: port ?? null, bootstrap: bootstrap ?? "posix" }),
    remoteCheckClose: (check) => invoke<void>("peers_check_close", { check }),
    remoteUse: (label, host, port, check, bootstrap) => invoke<RemoteStatus>("remote_use", { label, host, port: port ?? null, check: check ?? null, bootstrap: bootstrap ?? "posix" }),
    remoteLeave: () => invoke<RemoteStatus>("remote_leave"),
    remoteStatus: () => invoke<RemoteStatus>("remote_status"),
    wslList: () => invoke<WslDistro[]>("wsl_list"),
    wslProbe: (distro) => invoke<WslProbe>("wsl_probe", { distro }),
    wslUse: (distro) => invoke<WslStatus>("wsl_use", { distro }),
    wslLeave: () => invoke<WslStatus>("wsl_leave"),
    wslStatus: () => invoke<WslStatus>("wsl_status"),
  };
}

function testShell(): GateShell | null {
  if (typeof window === "undefined") return null;
  return (window as unknown as { __OMHER_GATE__?: GateShell }).__OMHER_GATE__ ?? null;
}

/** The shell's commands (or the e2e stand-in); `null` outside Tauri with no stand-in (browser dev): nothing can install. */
export async function gateShell(): Promise<GateShell | null> {
  return testShell() ?? (inTauri() ? await tauriShell() : null);
}

/** The installer's output as the setup screen shows it: one line each, `[failed]` lines in the danger colour, the
 *  newest at the bottom. Also used by the offer to add oh-my-hermes (the + menu line and the first-run card). */
export function InstallLog({ lines, compact, testId = "setup-log" }: { lines: string[]; compact?: boolean; testId?: string }) {
  const ref = useRef<HTMLPreElement | null>(null);
  useEffect(() => {
    const el = ref.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [lines]);
  if (!lines.length) return null;
  return (
    <pre className={`gate-log${compact ? " gate-log-sm" : ""}`} data-testid={testId} ref={ref} aria-live="polite">
      {lines.map((line, i) => (
        <span key={i} className={`gate-line gate-line--${lineTone(line)}`}>
          {compact ? slashBreaks(line) : line}
        </span>
      ))}
    </pre>
  );
}

/** A line with a break chance (`<wbr>`) after each "/" inside a path (a word starting with `/`, `~/`, `./` or holding
 *  `://`), so the small log wraps a path between its parts and never inside a word; other words break only at spaces. */
export function slashBreaks(line: string): ReactNode[] {
  const out: ReactNode[] = [];
  let k = 0;
  for (const word of line.split(/(\s+)/)) {
    if (!/^(~|\.{1,2})?\/|:\/\//.test(word)) {
      out.push(word);
      continue;
    }
    word.split(/(?<=\/)(?=[^/])/).forEach((part, i) => {
      if (i) out.push(<wbr key={`w${k++}`} />);
      out.push(part);
    });
  }
  return out;
}

const hasShell = () => inTauri() || testShell() !== null;
const MAX_LINES = 400;

/** How a log line reads: the installer's `[failed]`/`ERROR` lines in the danger colour, its `[ok]` lines muted. */
export function lineTone(text: string): "bad" | "ok" | "plain" {
  const t = text.trimStart();
  if (/^\[failed\]/i.test(t) || /^(ERROR|error:|fatal:|curl: \(\d+\))/.test(t)) return "bad";
  if (/^\[ok\]/i.test(t)) return "ok";
  return "plain";
}

/** Why an install failed, as the first-run screen says it in one sentence. */
export type InstallFailure = "network" | "permission" | "interrupted" | "unknown";

const NETWORK = /Could not resolve host|curl: \((6|7)\)|Failed to connect|timed out/i;
const PERMISSION = /Permission denied|EACCES|Operation not permitted|\bsudo\b/i;
/** How many of the newest lines are read for the cause. */
const FAILURE_TAIL = 30;

/** The failure's class from the installer's newest lines and its exit code. `code` null (ended by a signal) or
 *  130/143 (SIGINT/SIGTERM) is an interruption; otherwise the newest line naming a network or a permission cause
 *  decides; anything else is unknown. `code` undefined: no exit came (the shell refused to run it). */
export function classifyInstallFailure(lines: readonly string[], code: number | null | undefined): InstallFailure {
  if (code === null || code === 130 || code === 143) return "interrupted";
  for (let i = lines.length - 1; i >= Math.max(0, lines.length - FAILURE_TAIL); i--) {
    if (NETWORK.test(lines[i])) return "network";
    if (PERMISSION.test(lines[i])) return "permission";
  }
  return "unknown";
}

const FAILURE_TEXT = { network: "gate.fail.network", permission: "gate.fail.permission", interrupted: "gate.fail.interrupted" } as const;

/** Shell text a person who never used a terminal should not meet before Details: a curl call or its error, a pipe
 *  into a shell, the installer's script name, an ssh command. */
const SHELLISH = /\bcurl\b|\|\s*(?:ba|z)?sh\b|install\.sh|\bssh\s/i;
/** The installer's own step line (`[hermes] …`, `[ok] …`) to show under the progress line while it runs: the newest
 *  one that carries no shell text. Raw tool output (curl's errors, pip, a stack trace) stays in Details' full log. */
export function latestStep(lines: readonly string[]): string | undefined {
  for (let i = lines.length - 1; i >= 0; i--) {
    const t = lines[i].trim();
    if (/^\[[^\]]+\]\s*\S/.test(t) && !SHELLISH.test(t)) return t;
  }
  return undefined;
}

/** Append one installer line, keeping the newest MAX_LINES. */
export function appendLine(lines: string[], text: string, max = MAX_LINES): string[] {
  const next = [...lines, text];
  return next.length > max ? next.slice(next.length - max) : next;
}

/** Where the gate stands: `boot` (the app has not been up yet: the screen alone), `up` (the app shows; a bridge that
 *  died is being started again and the chats say they are reconnecting), `down` (the shell gave up after the app was up:
 *  a bar says so and offers Retry, and the app stays usable under it, terminals included, until the bridge is ready). */
export type GateMode = "boot" | "up" | "down";

export function gateMode(prev: GateMode, state: BridgeState["state"] | undefined, remote = false): GateMode {
  if (state === "ready") return "up";
  if (prev === "up" && state === "failed") return "down";
  // a server's link that drops is said at once (the shell is already reconnecting it): the bar, never the gate
  if (remote && prev === "up" && state === "starting") return "down";
  return prev;
}

/** One `bridge_status` answer against the last: the same answer keeps the same object (a steady poll re-renders nothing). */
export const sameStatus = (a: BridgeState | null, b: BridgeState) =>
  !!a &&
  a.state === b.state &&
  a.error === b.error &&
  a.missing === b.missing &&
  a.mode === b.mode &&
  a.distro === b.distro &&
  a.host === b.host &&
  a.port === b.port;

/** How often the gate asks the shell: often while the bridge is not up, then every couple of seconds so a bridge that
 *  dies later (and a shell that gives up on starting it again) is seen without a restart. */
export const pollMs = (ready: boolean) => (ready ? 2000 : 500);

export function BridgeGate({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<BridgeState | null>(hasShell() ? null : { state: "ready" });
  const [retrying, setRetrying] = useState(false);
  const [command, setCommand] = useState("");
  const [install, setInstall] = useState<"idle" | "running" | "failed">("idle");
  const [lines, setLines] = useState<string[]>([]);
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    if (!copied) return;
    const t = setTimeout(() => setCopied(false), 1500);
    return () => clearTimeout(t);
  }, [copied]);
  // undefined until the installer's exit arrives; null: it ended by a signal
  const [exitCode, setExitCode] = useState<number | null | undefined>(undefined);
  const [details, setDetails] = useState(false);
  const [installError, setInstallError] = useState<string | null>(null);
  const shellRef = useRef<GateShell | null>(null);
  const installRef = useRef<HTMLButtonElement | null>(null);

  const shell = useCallback(async () => {
    if (!shellRef.current) shellRef.current = testShell() ?? (await tauriShell());
    return shellRef.current;
  }, []);

  const running = install === "running";
  const ready = status?.state === "ready";
  useEffect(() => {
    if (!hasShell() || running) return;
    let alive = true;
    const poll = async () => {
      try {
        const s = await (await shell()).status();
        // the mode is known before the app under the gate renders (its effects run before this one's)
        if (s.mode || s.state === "ready") noteServerMode(s);
        // the same answer keeps the same object: a steady "ready" every 2 s re-renders nothing
        if (alive) setStatus((prev) => (sameStatus(prev, s) ? prev : s));
      } catch (e) {
        // once the bridge is up, one refused ask (a webview reload, say) is not a failure: the shell answers the next one
        if (alive) setStatus((prev) => (prev?.state === "ready" ? prev : { state: "failed", error: String(e) }));
      }
    };
    if (!ready) void poll();
    const h = setInterval(poll, pollMs(ready));
    return () => {
      alive = false;
      clearInterval(h);
    };
  }, [ready, running, shell]);

  const remote = status?.mode === "remote";
  const wsl = status?.mode === "wsl";
  const wslDistro = wsl ? status?.distro || "" : "";
  const host = remote ? status?.host : undefined;
  useEffect(() => {
    // only the shell's own answer names the mode (with no shell the page is local and nothing waits for one); a
    // refused ask is no answer (an older stand-in that names no mode reads as local once its bridge is ready)
    if (status && hasShell() && (status.mode || status.state === "ready")) noteServerMode(status);
  }, [status]);
  // the server's name (the mode file's label) for "Connecting to <label>…": asked once per host
  const [label, setLabel] = useState("");
  useEffect(() => {
    if (!host) return;
    let alive = true;
    void shell()
      .then((s) => s.remoteStatus?.())
      .then((r) => {
        if (!alive || !r || r.mode !== "remote") return;
        setLabel(r.label);
        noteServerMode({ mode: "remote", host: r.host, port: r.port, label: r.label });
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, [host, shell]);
  const name = serverLabel({ host, label });

  // Settings › Server › Change server: the Connect form over the app; a Connect there reloads onto the new server
  const [changing, setChanging] = useState(false);
  useEffect(() => {
    const open = () => setChanging(true);
    window.addEventListener(CHANGE_SERVER_EVENT, open);
    return () => window.removeEventListener(CHANGE_SERVER_EVENT, open);
  }, []);
  // the first screen's ways in: install Hermes here, use WSL2 (Windows), or (under Details) use one on a server
  const [language, setLanguage] = useState(lang);
  const [reviewing, setReviewing] = useState(false);
  const [choice, setChoice] = useState<"install" | "remote" | "wsl">("install");
  const [wslDistros, setWslDistros] = useState<WslDistro[]>([]);
  const [leaving, setLeaving] = useState(false);
  const [leaveError, setLeaveError] = useState("");
  const useThisComputer = useCallback(async () => {
    setLeaving(true);
    setLeaveError("");
    try {
      await (await shell()).remoteLeave?.();
      setStatus({ state: "starting" });
      setReviewing(true);
      setChoice("install");
    } catch (e) {
      setLeaveError(String(e));
    } finally {
      setLeaving(false);
    }
  }, [shell]);
  const useWindows = useCallback(
    async (reloadAfter = false) => {
      setLeaving(true);
      setLeaveError("");
      try {
        await (await shell()).wslLeave?.();
        if (reloadAfter) {
          window.location.reload();
          return;
        }
        setStatus({ state: "starting", mode: "local" });
        setReviewing(true);
        setChoice("install");
      } catch (e) {
        setLeaveError(String(e));
      } finally {
        setLeaving(false);
      }
    },
    [shell],
  );

  const [mode, setMode] = useState<GateMode>("boot");
  const nextMode = gateMode(mode, status?.state, remote || wsl);
  if (nextMode !== mode) setMode(nextMode);

  const needsHermes = status?.state === "failed" && status.missing === "hermes";

  useEffect(() => {
    if (!needsHermes) return;
    let alive = true;
    void shell()
      .then((s) => s.wslList?.() ?? [])
      .then((list) => {
        if (alive) setWslDistros(list);
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, [needsHermes, shell]);

  const hasWsl2 = useMemo(() => wslDistros.some((d) => d.version === 2), [wslDistros]);

  const welcome = useMemo(
    () => needsHermes && nextMode === "boot" && !remote && !reviewing && install === "idle" && choice === "install" && firstLocalSetup(),
    [needsHermes, nextMode, remote, reviewing, install, choice],
  );

  useEffect(() => {
    if (!needsHermes || welcome || command) return;
    void shell()
      .then((s) => s.installCommand())
      .then(setCommand, () => {});
  }, [needsHermes, welcome, command, shell]);

  const retry = useCallback(async () => {
    setRetrying(true);
    setReviewing(true);
    setInstall("idle");
    setStatus((prev) => ({ state: "starting", mode: prev?.mode, distro: prev?.distro, host: prev?.host, port: prev?.port }));
    try {
      await (await shell()).retry();
    } catch (e) {
      setStatus((prev) => ({
        state: "failed",
        error: String(e),
        mode: prev?.mode,
        distro: prev?.distro,
        host: prev?.host,
        port: prev?.port,
      }));
    } finally {
      setRetrying(false);
    }
  }, [shell]);

  // On the review screen focus Install, including after a failed attempt.
  const failedInstall = install === "failed";
  useEffect(() => {
    if (failedInstall) installRef.current?.focus();
  }, [failedInstall]);

  const runInstall = useCallback(async () => {
    setInstall("running");
    setLines([]);
    setExitCode(undefined);
    setInstallError(null);
    try {
      const code = await (await shell()).install((e) => {
        if (e.kind === "line") setLines((l) => appendLine(l, e.text));
        else setExitCode(e.code);
      });
      setExitCode(code);
      if (code === 0) {
        // The shell starts the bridge again after a clean install; poll it from "starting".
        setInstall("idle");
        setStatus({ state: "starting" });
        // the installer's own default profile is the new person's bot: land in its chat (the connect block shows
        // there when it has no AI account yet); no model-setup line on this path (khope, 2026-12-03)
        hermesInstalled();
      } else {
        setInstall("failed");
      }
    } catch (e) {
      // The shell refuses with a message: it could not start the installer, or the installer exited 0
      // and Hermes is still not where omher looks.
      setInstallError(String(e));
      setInstall("failed");
    }
  }, [shell]);

  const changeForm = changing && (
    <div className="gate gate-over" data-testid="change-server">
      <div className="gate-box gate-setup">
        <OmherMark className="gate-mark" size={44} />
        <div className="gate-head">{t("remote.changeHead")}</div>
        <RemoteConnect shell={shell} onCancel={() => setChanging(false)} onDone={() => window.location.reload()} />
      </div>
    </div>
  );

  if (nextMode === "up")
    return (
      <>
        {children}
        {changeForm}
      </>
    );
  // after the app was up, nothing hides it: terminals need no bridge, and a hidden one could still take keystrokes
  if (nextMode === "down") {
    const failed = status?.state === "failed";
    return (
      <>
        {children}
        <div className="gate-bar" role={failed ? "alert" : "status"} data-testid="bridge-bar" data-state={status?.state ?? "starting"}>
          <span className="gate-bar-title">
            {remote
              ? failed
                ? t("remote.unreachable", { label: name })
                : t("remote.lost", { label: name })
              : wsl
                ? failed
                  ? t("wsl.unreachable", { distro: wslDistro })
                  : t("wsl.lost", { distro: wslDistro })
                : failed
                  ? t("gate.unreachable")
                  : t("gate.reviving")}
          </span>
          {(remote || wsl) && !failed && status?.error && (
            <span className="gate-bar-error" data-testid="bridge-error" title={status.error}>
              {status.error}
            </span>
          )}
          {failed && (
            <>
              <span className="gate-bar-error" data-testid="bridge-error" title={status?.error}>
                {status?.error || t("gate.noBridge")}
              </span>
              <button type="button" className="gate-retry" data-testid="bridge-retry" disabled={retrying} onClick={retry}>
                {t("gate.retry")}
              </button>
              {wsl && (
                <button type="button" className="gate-retry gate-quiet" data-testid="wsl-leave" disabled={leaving} onClick={() => void useWindows(true)}>
                  {t("wsl.useWindows")}
                </button>
              )}
              {leaveError && (
                <span className="gate-bar-error" role="alert">
                  {leaveError}
                </span>
              )}
            </>
          )}
        </div>
        {changeForm}
      </>
    );
  }

  // WSL2 backend mode (rule 136) before the app was up: distro name, last error, Retry, and Use Windows
  if (wsl) {
    const failed = status?.state === "failed";
    return (
      <div className="gate" data-testid="bridge-gate" data-state={status?.state ?? "starting"} data-mode="wsl">
        <div className="gate-box gate-setup" data-testid="wsl-gate">
          <OmherMark className="gate-mark" size={44} />
          <div className="gate-head" data-testid="wsl-head">
            {failed ? t("wsl.unreachable", { distro: wslDistro }) : t("wsl.connecting", { distro: wslDistro })}
          </div>
          {!failed && <span className="gate-spin gate-spin-lg" aria-hidden="true" />}
          {status?.error && (
            <p className={`gate-error${failed ? " gate-error--bad" : ""}`} data-testid="bridge-error">
              {status.error}
            </p>
          )}
          {leaveError && (
            <p className="gate-error gate-error--bad" role="alert">
              {leaveError}
            </p>
          )}
          <div className="gate-actions">
            <button type="button" className="gate-retry gate-primary" data-testid="bridge-retry" disabled={retrying} onClick={retry}>
              {t("gate.retry")}
            </button>
            <button type="button" className="gate-retry gate-quiet" data-testid="wsl-leave" disabled={leaving} onClick={() => void useWindows()}>
              {t("wsl.useWindows")}
            </button>
          </div>
          <GateUpdate />
        </div>
      </div>
    );
  }

  // remote-only mode before the app was up: the server's name, the last failure line, Retry, and the way back
  if (remote) {
    const failed = status?.state === "failed";
    return (
      <div className="gate" data-testid="bridge-gate" data-state={status?.state ?? "starting"} data-mode="remote">
        <div className="gate-box gate-setup" data-testid="remote-gate">
          <OmherMark className="gate-mark" size={44} />
          <div className="gate-head" data-testid="remote-head">
            {failed ? t("remote.unreachable", { label: name }) : t("remote.connecting", { label: name })}
          </div>
          {host && host !== name && <code className="gate-remote-at">{host}</code>}
          {!failed && <span className="gate-spin gate-spin-lg" aria-hidden="true" />}
          {status?.error && (
            <p className={`gate-error${failed ? " gate-error--bad" : ""}`} data-testid="bridge-error">
              {status.error}
            </p>
          )}
          {leaveError && (
            <p className="gate-error gate-error--bad" role="alert">
              {leaveError}
            </p>
          )}
          <div className="gate-actions">
            <button type="button" className="gate-retry gate-primary" data-testid="bridge-retry" disabled={retrying} onClick={retry}>
              {t("gate.retry")}
            </button>
            <button type="button" className="gate-retry gate-quiet" data-testid="remote-leave" disabled={leaving} onClick={() => void useThisComputer()}>
              {t("remote.useHere")}
            </button>
          </div>
          <GateUpdate />
        </div>
      </div>
    );
  }

  if (needsHermes || install !== "idle") {
    const languages = <GateLanguages value={language} onChange={setLanguage} />;
    if (welcome) {
      return (
        <div className="gate gate-welcome" data-testid="bridge-gate" data-state="welcome">
          {languages}
          <div className="welcome-screen" data-testid="welcome-screen">
            <FirstLight onStart={() => setReviewing(true)} />
            <GateUpdate key="update" />
          </div>
        </div>
      );
    }
    const failure = failedInstall ? classifyInstallFailure(lines, exitCode) : null;
    const failText =
      failure && failure !== "unknown"
        ? t(FAILURE_TEXT[failure])
        : installError
          ? installError
          : exitCode == null
            ? t("gate.couldNotRun")
            : t("gate.fail.unknown", { code: exitCode });
    const latest = latestStep(lines);
    return (
      <div className="gate gate-local" data-testid="bridge-gate" data-state="setup">
        {languages}
        <div className="gate-box gate-setup gate-first" data-testid="setup-screen">
          <img className="gate-face" data-testid="setup-face" src={mark} alt="" width={56} height={56} draggable={false} />
          <div className="gate-head" data-testid="setup-head">
            {failedInstall ? t("gate.failedHead") : choice === "remote" ? t("remote.head") : choice === "wsl" ? t("wsl.head") : t("gate.hello")}
          </div>
          {choice === "remote" ? (
            <>
              <RemoteConnect shell={shell} onDone={() => setStatus({ state: "starting", mode: "remote" })} />
              <button type="button" className="gate-link" data-testid="gate-choice-install" onClick={() => setChoice("install")}>
                {t("remote.choiceInstall")}
              </button>
            </>
          ) : choice === "wsl" ? (
            <>
              <WslConnect
                shell={shell}
                distros={wslDistros}
                onDone={(distro) => setStatus({ state: "starting", mode: "wsl", distro })}
              />
              <button type="button" className="gate-link" data-testid="gate-choice-install" onClick={() => setChoice("install")}>
                {t("remote.choiceInstall")}
              </button>
            </>
          ) : (
            <>
              <ol className="gate-steps" data-testid="setup-steps">
                <li className="gate-step" data-testid="setup-step-ready">
                  <span className="gate-step-n">1</span>
                  <div className="gate-step-body">
                    <div className="gate-step-title">{t("gate.step1")}</div>
                    {running ? (
                      <>
                        <div className="gate-progress" role="progressbar" aria-label={t("gate.installing")} data-testid="setup-progress" />
                        <div className="gate-latest" data-testid="setup-latest" title={latest}>
                          {latest ?? "\u00a0"}
                        </div>
                      </>
                    ) : failedInstall ? (
                      <p className="gate-step-text gate-error--bad" data-testid="setup-failed" data-kind={failure ?? undefined} role="alert">
                        {failText}
                      </p>
                    ) : (
                      <p className="gate-step-text" data-testid="setup-note">
                        {t("gate.step1Text")}
                      </p>
                    )}
                    <div className="gate-actions">
                      <button
                        type="button"
                        className="gate-retry gate-primary"
                        data-testid="setup-install"
                        ref={installRef}
                        autoFocus
                        disabled={running}
                        onKeyDown={(event) => {
                          // Holding Enter on "start" must not also authorize installation.
                          if (event.repeat && event.key === "Enter") event.preventDefault();
                        }}
                        onClick={runInstall}
                      >
                        {running && <span className="gate-spin" aria-hidden="true" />}
                        {running ? t("gate.installing") : failedInstall ? t("gate.tryAgain") : t("gate.install")}
                      </button>
                      {hasWsl2 && (
                        <button
                          type="button"
                          className="gate-retry gate-quiet"
                          data-testid="gate-choice-wsl"
                          disabled={running}
                          onClick={() => setChoice("wsl")}
                        >
                          {t("wsl.useWsl")}
                        </button>
                      )}
                    </div>
                  </div>
                </li>
                <li className="gate-step gate-step--next" data-testid="setup-step-connect">
                  <span className="gate-step-n">2</span>
                  <div className="gate-step-body">
                    <div className="gate-step-title">{t("gate.step2")}</div>
                    <p className="gate-step-text">{t("gate.step2Text")}</p>
                  </div>
                </li>
              </ol>
              <button
                type="button"
                className="gate-link gate-details-toggle"
                aria-expanded={details}
                aria-controls="gate-details"
                data-testid="setup-details-toggle"
                onClick={() => setDetails((v) => !v)}
              >
                {t("gate.details")} <span className="gate-chev" aria-hidden="true">›</span>
              </button>
              {details && (
                <div className="gate-details" id="gate-details" data-testid="setup-details">
                  {command && (
                    <>
                      <p className="gate-details-text">{t("gate.detailsCmd")}</p>
                      <div className="gate-cmdbox">
                        <code className="gate-cmd" data-testid="setup-command">
                          {/* one unbreakable token per word, and a line break before the pipe: the URL never wraps
                              at its own hyphens and the pipe never dangles at a line end */}
                          {command.split(" ").map((word, i) => (
                            <Fragment key={i}>
                              {i > 0 &&
                                (word === "|" ? (
                                  <>
                                    {" "}
                                    <br />
                                  </>
                                ) : (
                                  " "
                                ))}
                              <span className="gate-tok">{word}</span>
                            </Fragment>
                          ))}
                        </code>
                        <button
                          type="button"
                          className="gate-copy"
                          data-testid="setup-copy"
                          aria-label={t("gate.copyCmd")}
                          onClick={() => {
                            void navigator.clipboard?.writeText(command).then(() => setCopied(true), () => {});
                          }}
                        >
                          {copied ? t("gate.copied") : t("gate.copy")}
                        </button>
                      </div>
                    </>
                  )}
                  <InstallLog lines={lines} />
                  <div className="gate-details-row" data-testid="gate-choices">
                    <button
                      type="button"
                      className="gate-retry gate-quiet"
                      data-testid="gate-choice-remote"
                      disabled={running}
                      onClick={() => setChoice("remote")}
                    >
                      {t("gate.useServer")}
                    </button>
                    <button type="button" className="gate-retry gate-quiet" data-testid="bridge-retry" disabled={running || retrying} onClick={retry}>
                      {t("gate.check")}
                    </button>
                  </div>
                </div>
              )}
            </>
          )}
          <GateUpdate key="update" />
        </div>
      </div>
    );
  }

  const failed = status?.state === "failed";
  return (
    <div className="gate" data-testid="bridge-gate" data-state={status?.state ?? "starting"}>
      <div className="gate-box">
        <div className="gate-title">{failed ? t("gate.unreachable") : t("gate.starting")}</div>
        {failed && (
          <>
            <p className="gate-error" data-testid="bridge-error">
              {status?.error || t("gate.noBridge")}
            </p>
            <button type="button" className="gate-retry" data-testid="bridge-retry" disabled={retrying} onClick={retry}>
              {t("gate.retry")}
            </button>
          </>
        )}
      </div>
    </div>
  );
}

/** The update button on the gate: the updater needs no bridge, so a person stuck here can still update in place. */
function GateUpdate() {
  return (
    <div className="gate-upd" data-testid="gate-update">
      <UpdateButton />
    </div>
  );
}
