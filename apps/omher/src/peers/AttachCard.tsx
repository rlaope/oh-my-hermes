// Connect over SSH: one card for both ways in (the sidebar `+` popover, and a bot's `omher-peer` draft chip).
//   host + label -> Check -> what was found (the exact command, the remote Hermes, its bots) -> Cancel | Connect
// Check runs the shell's fixed `ssh` link once and reads the remote's `hello` and `bots.list` through it; nothing is
// written. Only Connect writes `~/.omher/peers.json` (the shell's `peers_add`). Errors are said in plain words; a
// rejected key gets instructions for the selected server, since omher never takes a password.
import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { isEnter, probeBridge, useCheck } from "./useCheck";
import { BridgeClient } from "../lib/bridge";
import type { PeerProbe } from "../lib/protocol";
import { t } from "../i18n";
import { Spinner } from "../ui";
import { failArgs, failKey, getPeersHost, sshCommand, type CheckResult, type Failure, type PeerRemoteProbe, type PeerStatus } from "./host";
import { labelFor, namesThisComputer, validHost, validLabel } from "./draft";
import { SshIcon } from "./SshMarker";
import { markFresh, pressedConnect } from "./links";
import { CopyButton } from "../chat/parts/Copy";
import { isTopDialog } from "../lib/topDialog";
import { useReturnFocus } from "../lib/returnFocus";
import { agentDef } from "../sessions/agents";

/** The command as the card shows it: one option per line (`\` continuations), so it never breaks inside a word. */
export function commandLines(cmd: string): string {
  const parts = cmd.split(" ");
  const lines: string[] = [];
  for (let i = 0; i < parts.length; i++) {
    const p = parts[i];
    if (p === "--") {
      lines.push(parts.slice(i).join(" "));
      break;
    }
    if (p.startsWith("-") && i + 1 < parts.length && !parts[i + 1].startsWith("-") && p !== "-T") {
      lines.push(`${p} ${parts[i + 1]}`);
      i++;
    } else lines.push(p);
  }
  return lines.join(" \\\n  ");
}
import "./peers.css";

export interface AttachSeed {
  host?: string;
  label?: string;
  port?: number;
  /** The bot that proposed it (a draft chip): one quiet line on the card. */
  by?: string;
}

type Step =
  | { at: "form" }
  | { at: "checking" }
  | { at: "found"; check: CheckResult; probe: PeerProbe }
  | { at: "ssh_only"; env: PeerRemoteProbe | null }
  | { at: "failed"; fail: Failure }
  | { at: "connecting" };

export function WindowsOpenSSH({ checked, disabled, onChange }: { checked: boolean; disabled: boolean; onChange: (value: boolean) => void }) {
  return (
    <>
      <label className="peer-windows">
        <input type="checkbox" checked={checked} disabled={disabled} onChange={(e) => onChange(e.target.checked)} />
        {t("peer.windowsOpenSSH")}
      </label>
      {checked && <div className="peer-k">{t("peer.windowsCheckHint")}</div>}
    </>
  );
}

export function WindowsScript({ script }: { script: string }) {
  if (!script) return null;
  return (
    <details className="peer-script">
      <summary>{t("peer.windowsScript")}</summary>
      <pre className="peer-cmd">{script}</pre>
    </details>
  );
}

const FOCUSABLE = "summary, button:not([disabled]), input:not([disabled]), [tabindex]:not([tabindex='-1'])";

export function AuthHelp({ host, port, windows, prefix }: { host: string; port?: number; windows: boolean; prefix: string }) {
  const cmd = sshCommand(host, port, windows ? "ssh" : "ssh-copy-id");
  return (
    <div className="peer-cmd-w">
      <code className="peer-cmd" data-testid={`${prefix}-fix`}>{cmd}</code>
      <CopyButton className="peer-copy" text={() => cmd} testId={`${prefix}-copy-fix`} />
    </div>
  );
}

const failOf = (e: unknown): Failure => {
  if (e && typeof e === "object" && "kind" in e) return e as Failure;
  const line = e && typeof e === "object" && "message" in e ? String((e as { message: unknown }).message) : String(e);
  return { kind: "bridge", line };
};

export function AttachCard({ seed, onClose, onDone }: { seed: AttachSeed; onClose: () => void; onDone?: (st: PeerStatus) => void }) {
  const [windows, setWindows] = useState(false);
  const bootstrap = windows ? "windows" : "posix";
  const [host, setHost] = useState(seed.host ?? "");
  const [label, setLabel] = useState(seed.label ?? "");
  const [labelTouched, setLabelTouched] = useState(!!seed.label);
  const [step, setStep] = useState<Step>({ at: "form" });
  const [hosts, setHosts] = useState<string[]>([]);
  const [me, setMe] = useState("");
  const [err, setErr] = useState("");
  const box = useRef<HTMLDivElement>(null);
  const link = useCheck();
  useReturnFocus(box);

  useEffect(() => {
    void getPeersHost()
      .hosts()
      .then(setHosts)
      .catch(() => setHosts([]));
    void getPeersHost()
      .thisName()
      .then((n) => setMe(typeof n === "string" ? n : ""))
      .catch(() => setMe(""));
  }, []);
  useEffect(() => {
    box.current?.querySelector<HTMLElement>(seed.host ? "[data-testid=peer-check]" : "input")?.focus();
  }, [seed.host]);

  const close = useRef(onClose);
  close.current = () => { if (step.at !== "connecting") onClose(); };
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      // a dialog over the card has the keys
      if (!isTopDialog(box.current)) return;
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopImmediatePropagation();
        close.current();
        return;
      }
      if (e.key !== "Tab" || !box.current) return;
      const els = [...box.current.querySelectorAll<HTMLElement>(FOCUSABLE)];
      if (!els.length) return;
      const first = els[0];
      const last = els[els.length - 1];
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", onKey, true);
    return () => document.removeEventListener("keydown", onKey, true);
  }, []);

  const h = host.trim();
  const shownLabel = (labelTouched ? label : label || labelFor(h)).trim();
  const hostOk = validHost(h);
  const labelOk = validLabel(shownLabel);

  const check = async () => {
    if (!hostOk || !labelOk || busy) return;
    setErr("");
    setStep({ at: "checking" });
    const request = link.begin();
    let checked = false;
    try {
      await request.ready;
      if (request.signal.aborted) return;
      const peer = getPeersHost();
      const c = await peer.check(h, seed.port, bootstrap);
      if (!request.own(c, (id) => peer.checkClose(id))) return;
      checked = true;
      const b = new BridgeClient();
      const probe = await probeBridge(b, () => b.request("peers.probe", { url: c.url, label: shownLabel }), request.signal);
      if (!request.signal.aborted) setStep({ at: "found", check: c, probe });
    } catch (e) {
      if (request.signal.aborted) return;
      const f = failOf(e);
      // SSH succeeded, but Hermes is not installed on that computer: probe its environment so the person can still
      // connect it as a terminal-only machine (`mode: "ssh"`).
      if (!checked && !windows && f.kind === "no_hermes") {
        const env = await getPeersHost().probeHost?.(h, seed.port).catch(() => null) ?? null;
        if (request.signal.aborted) return;
        setStep({ at: "ssh_only", env });
        return;
      }
      link.invalidate();
      setStep({ at: "failed", fail: f });
    }
  };

  const connect = async () => {
    if (!hostOk || !labelOk || (step.at !== "found" && step.at !== "ssh_only")) return;
    const sshOnly = step.at === "ssh_only";
    const chk = step.at === "found" ? step.check.check : undefined;
    const press = pressedConnect();
    setStep({ at: "connecting" });
    try {
      const st = await link.adopt(() => getPeersHost().add(shownLabel, h, seed.port, chk, sshOnly ? "ssh" : "hermes", bootstrap));
      if (!sshOnly) markFresh(st.id, press);
      if (!link.current()) return;
      onDone?.(st);
      onClose();
    } catch (e) {
      if (!link.current()) return;
      setErr(failOf(e).line);
      setStep({ at: "form" });
    }
  };

  const busy = step.at === "checking" || step.at === "connecting";
  const fail = step.at === "failed" ? step.fail : null;

  return createPortal(
    <div className="upd-veil peer-veil" data-testid="peer-veil" onMouseDown={(e) => e.target === e.currentTarget && close.current()}>
      <div ref={box} className="upd-dlg peer-card" role="dialog" aria-modal="true" aria-labelledby="peer-card-t" data-testid="peer-card">
        <h2 className="upd-dlg-t peer-t" id="peer-card-t">
          <SshIcon size={13} />
          {t("peer.title")}
        </h2>
        {seed.by && (
          <p className="peer-by" data-testid="peer-by">
            {t("peer.proposedBy", { bot: seed.by })}
          </p>
        )}
        <p className="peer-sub">{t("peer.sub")}</p>
        <div className="peer-form">
          <label className="peer-f">
            <span>{t("peer.host")}</span>
            <input
              value={host}
              onChange={(e) => {
                link.invalidate();
                setErr("");
                setHost(e.target.value);
                if (step.at !== "form") setStep({ at: "form" });
              }}
              onKeyDown={(e) => isEnter(e) && void check()}
              placeholder="user@host"
              list="peer-hosts"
              spellCheck={false}
              autoCapitalize="off"
              autoCorrect="off"
              disabled={busy}
              data-testid="peer-host"
              aria-invalid={!!h && !hostOk}
            />
            <datalist id="peer-hosts">
              {hosts.map((x) => (
                <option key={x} value={x} />
              ))}
            </datalist>
          </label>
          <label className="peer-f">
            <span>{t("peer.label")}</span>
            <input
              value={labelTouched ? label : label || labelFor(h)}
              onChange={(e) => {
                setLabelTouched(true);
                setLabel(e.target.value);
              }}
              onKeyDown={(e) => isEnter(e) && void check()}
              placeholder={t("peer.labelPh")}
              maxLength={40}
              disabled={busy}
              data-testid="peer-label"
            />
          </label>
          <WindowsOpenSSH checked={windows} disabled={busy} onChange={(value) => {
            link.invalidate();
            setWindows(value);
            setErr("");
            setStep({ at: "form" });
          }} />
          {hosts.length > 0 && step.at === "form" && !h && (
            <div className="peer-sugg" data-testid="peer-suggestions">
              <span>{t("peer.fromConfig")}</span>
              {hosts.slice(0, 6).map((x) => (
                <button type="button" key={x} className="peer-sugg-b" onClick={() => setHost(x)}>
                  {x}
                </button>
              ))}
            </div>
          )}
          {h && !hostOk && <p className="peer-warn" data-testid="peer-host-bad">{t("peer.badHost")}</p>}
          {hostOk && namesThisComputer(h, me) && (
            <p className="peer-warn" data-testid="peer-this-computer">
              {t("peer.thisComputer", { host: h })}
            </p>
          )}
        </div>

        {step.at === "checking" && (
          <div className="peer-wait" data-testid="peer-checking">
            <Spinner size={12} label={t("peer.checking")} />
            <span>{t("peer.checkingHost", { host: h })}</span>
          </div>
        )}

        {fail && (
          <div className="peer-fail" role="alert" data-testid="peer-fail" data-kind={fail.kind}>
            <b>{t(failKey(fail.kind, windows), failArgs(h, seed.port))}</b>
            {fail.kind === "auth" && (
              <AuthHelp host={h} port={seed.port} windows={windows} prefix="peer" />
            )}
            {fail.line && fail.kind !== "auth" && <span className="peer-line">{fail.line}</span>}
          </div>
        )}

        {step.at === "found" && (
          <div className="peer-found" data-testid="peer-found">
            <div className="peer-k">{t("peer.willRun")}</div>
            <div className="peer-cmd-w">
              <code className="peer-cmd" data-testid="peer-command">
                {commandLines(step.check.found.command)}
              </code>
              <CopyButton className="peer-copy" text={() => step.check.found.command} testId="peer-copy-command" />
            </div>
            {windows && <WindowsScript script={step.check.found.script} />}
            <div className="peer-k">{t("peer.hermesThere")}</div>
            <div className="peer-v" data-testid="peer-hermes">
              {t("peer.hermesLine", { version: step.probe.hermes.version || "?", py: step.check.found.pyver || "?" })}
              <span className="peer-path">{step.check.found.python}</span>
            </div>
            <div className="peer-k">{t("peer.botsThere", { n: step.probe.bots.length })}</div>
            <ul className="peer-bots" data-testid="peer-bots">
              {step.probe.bots.map((b) => (
                <li key={b.name}>
                  <b>{b.display_name}</b>
                  {b.name !== b.display_name && <code>{b.name}</code>}
                </li>
              ))}
              {step.probe.bots.length === 0 && <li className="peer-none">{t("peer.noBots")}</li>}
            </ul>
            <p className="peer-note">{t("peer.writes")}</p>
          </div>
        )}

        {step.at === "ssh_only" && (
          <div className="peer-found peer-ssh-only" data-testid="peer-ssh-only">
            <div className="peer-ssh-only-h">
              <i className="peer-dot ready" aria-hidden="true" />
              <b>
                {t("rterm.sshOnlyTitle", {
                  os: step.env ? `${step.env.os === "Darwin" ? "macOS" : step.env.os}${step.env.arch && step.env.arch !== "unknown" ? ` (${step.env.arch})` : ""}` : "SSH",
                })}
              </b>
            </div>
            <p className="peer-note">{t("rterm.sshOnlyDesc")}</p>
            {step.env && (
              <>
                <div className="peer-k">{t("rterm.sshOnlyFound")}</div>
                <div className="peer-chips" data-testid="peer-ssh-tools">
                  {step.env.agents.map((id) => (
                    <span key={id} className="peer-tool-chip">
                      {agentDef(id).label}
                    </span>
                  ))}
                  {step.env.has_tmux && <span className="peer-tool-chip">{t("rterm.tmux")}</span>}
                </div>
              </>
            )}
            <p className="peer-note">{t("peer.writes")}</p>
          </div>
        )}

        {err && (
          <p className="peer-warn" role="alert" data-testid="peer-error">
            {err}
          </p>
        )}

        <div className="upd-dlg-f">
          <button type="button" className="upd-dlg-btn" onClick={onClose} disabled={step.at === "connecting"} data-testid="peer-cancel">
            {t("update.cancel")}
          </button>
          {step.at === "found" || step.at === "ssh_only" || step.at === "connecting" ? (
            <button type="button" className="upd-dlg-btn primary" onClick={() => void connect()} disabled={busy || !hostOk || !labelOk} data-testid="peer-connect">
              {step.at === "connecting" ? t("peer.connectingNow") : step.at === "ssh_only" ? t("rterm.sshOnlyConnect") : t("peer.connect")}
            </button>
          ) : (
            <button type="button" className="upd-dlg-btn primary" onClick={() => void check()} disabled={busy || !hostOk || !labelOk} data-testid="peer-check">
              {fail ? t("peer.checkAgain") : t("peer.check")}
            </button>
          )}
        </div>
      </div>
    </div>,
    document.body,
  );
}
