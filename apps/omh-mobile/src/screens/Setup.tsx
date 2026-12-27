import { useEffect, useRef, useState } from "react";
import type { Backend } from "../backend";
import { pairCommand } from "../pair";
import { asLinkError, type ConfigView, type LinkError, type Probe } from "../types";
import { ErrorNotice, Icon, Rule } from "../ui";

interface Props {
  be: Backend;
  config: ConfigView;
  onDone: (c: ConfigView) => void;
  onForget: (c: ConfigView) => void;
  onCancel: (() => void) | null;
}

async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    // older webviews: a selected textarea and the copy command
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand("copy");
    ta.remove();
    return ok;
  }
}

export function Setup({ be, config, onDone, onForget, onCancel }: Props) {
  const l = config.link;
  const [label, setLabel] = useState(l?.label ?? "");
  const [host, setHost] = useState(l?.host ?? "");
  const [port, setPort] = useState(String(l?.port ?? 22));
  const [user, setUser] = useState(l?.user ?? "");
  const [key, setKey] = useState<string | null>(null);
  const [keyError, setKeyError] = useState<LinkError | null>(null);
  const [copied, setCopied] = useState<"command" | "key" | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<LinkError | null>(null);
  const [probe, setProbe] = useState<Probe | null>(null);
  const [forgetting, setForgetting] = useState(false);
  const candidate = { label, host, port: Number(port), user };
  const resultRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    be.publicKey().then(setKey, (e) => setKeyError(asLinkError(e)));
  }, [be]);

  const check = async () => {
    setBusy(true);
    setError(null);
    setProbe(null);
    try {
      if (!Number.isInteger(candidate.port) || candidate.port < 1 || candidate.port > 65535) throw { kind: "invalid_link", message: "The port is a number from 1 to 65535." };
      setProbe(await be.connectProbe(candidate));
    } catch (e) {
      setError(asLinkError(e));
    } finally {
      setBusy(false);
    }
  };

  const pin = async (fp: string) => {
    setBusy(true);
    setError(null);
    try {
      onDone(await be.pinHostKey(candidate, fp));
    } catch (e) {
      setError(asLinkError(e));
    } finally {
      setBusy(false);
    }
  };

  const forget = async () => {
    setBusy(true);
    setError(null);
    try {
      onForget(await be.forgetComputer());
    } catch (e) {
      setError(asLinkError(e));
      setBusy(false);
    }
  };

  const edited = () => setProbe(null);

  // the host-key check lands below the form: bring it into view
  useEffect(() => {
    if (probe || error) resultRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  }, [probe, error]);

  return (
    <div className="screen">
      <header className="topbar">
        {onCancel && (
          <button className="icon-btn back" aria-label="Back" disabled={busy && !!probe} onClick={onCancel}>
            {Icon.back}
          </button>
        )}
        <span className="wordmark">omh</span>
      </header>

      <main className="scroll">
        <h1 className="page-title">Link this phone to one computer</h1>
        <p className="lede">The phone signs in over SSH with its own key. It never asks for or keeps a password.</p>

        <section aria-label="This phone's key">
          <Rule step={1}>this phone's key</Rule>
          {keyError ? (
            <ErrorNotice error={keyError} />
          ) : (
            <>
              <p className="step">
                Pair only a phone you trust. It can chat with your bots and allow what they ask for, so through them it can
                read files and run commands on the computer. It gets no terminal of its own.
              </p>
              <div className="mono-box">{key ? pairCommand(key) : "…"}</div>
              <p className="step">
                Run this in a terminal on your computer to add the phone's key to <code>~/.ssh/authorized_keys</code> and print the host, user and fingerprint.
              </p>
              <div className="btn-row">
                <button
                  className="btn small"
                  disabled={!key}
                  onClick={async () => {
                    if (key && (await copyText(pairCommand(key)))) {
                      setCopied("command");
                      setTimeout(() => setCopied(null), 1800);
                    }
                  }}
                >
                  {copied === "command" ? Icon.check : Icon.copy}
                  {copied === "command" ? "Copied" : "Copy command"}
                </button>
                <button
                  className="btn small"
                  disabled={!key}
                  onClick={async () => {
                    if (key && (await copyText(key))) {
                      setCopied("key");
                      setTimeout(() => setCopied(null), 1800);
                    }
                  }}
                >
                  {copied === "key" ? Icon.check : Icon.copy}
                  {copied === "key" ? "Copied" : "Copy key"}
                </button>
              </div>
            </>
          )}
        </section>

        <section aria-label="The computer">
          <Rule step={2}>the computer</Rule>
          <label className="field">
            <span>name</span>
            <input disabled={busy} value={label} placeholder="studio" autoCapitalize="off" autoCorrect="off" spellCheck={false} onChange={(e) => (setLabel(e.target.value), edited())} />
          </label>
          <label className="field">
            <span>host</span>
            <input disabled={busy} value={host} placeholder="studio.local or 100.64.0.2" inputMode="url" autoCapitalize="off" autoCorrect="off" spellCheck={false} onChange={(e) => {
              if (host === l?.host && label === l.label) setLabel("");
              setHost(e.target.value);
              edited();
            }} />
          </label>
          <div className="fields-2">
            <label className="field">
              <span>user</span>
              <input disabled={busy} value={user} placeholder="your user name there" autoCapitalize="off" autoCorrect="off" spellCheck={false} onChange={(e) => (setUser(e.target.value), edited())} />
            </label>
            <label className="field">
              <span>port</span>
              <input disabled={busy} value={port} inputMode="numeric" pattern="[0-9]*" onChange={(e) => (setPort(e.target.value.replace(/\D/g, "")), edited())} />
            </label>
          </div>
        </section>

        <div ref={resultRef} style={{ scrollMarginTop: 12 }} />
        {error && <ErrorNotice error={error} />}

        {probe?.state === "new" && (
          <section className="notice" aria-label="Host key">
            <div className="title">Check the computer's fingerprint</div>
            <div className="fp-label">this computer shows</div>
            <div className="fp">{probe.fingerprint}</div>
            <p className="hint">Compare it with the fingerprint <code>omh mobile pair</code> printed, or with what this prints on the computer. Pin it only if the two match: later connections must show this same key.</p>
            <div className="cmd">ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub</div>
            <div className="btn-row">
              <button className="btn primary" disabled={busy} onClick={() => void pin(probe.fingerprint)}>
                Pin and continue
              </button>
            </div>
          </section>
        )}

        {probe?.state === "pinned" && (
          <section className="notice ok" aria-label="Host key">
            <div className="title">Host key matches the pinned key</div>
            <div className="fp">{probe.fingerprint}</div>
            <div className="btn-row">
              <button className="btn primary" disabled={busy} onClick={() => void pin(probe.fingerprint)}>
                Continue
              </button>
            </div>
          </section>
        )}

        {probe?.state === "mismatch" && (
          <section className="notice bad" role="alert" aria-label="Host key">
            <div className="title">The computer's host key changed</div>
            <div className="fp-label">pinned</div>
            <div className="fp old">{probe.pinned_fingerprint}</div>
            <div className="fp-label">the computer now shows</div>
            <div className="fp new">{probe.fingerprint}</div>
            <p className="hint">
              The app will not connect to this key. If the computer was reinstalled or its SSH host keys were made again, check the new fingerprint on the computer and trust it. Otherwise something may be between the phone and the computer.
            </p>
            <div className="btn-row">
              <button className="btn danger" disabled={busy} onClick={() => void pin(probe.fingerprint)}>
                Trust the new key
              </button>
            </div>
          </section>
        )}

        {l && !probe && (
          <section aria-label="Forget this computer" style={{ marginTop: 32 }}>
            <Rule>forget this computer</Rule>
            {forgetting ? (
              <div className="notice bad">
                <div className="title">Forget {l.label}?</div>
                <p className="hint">
                  This deletes the computer's address, this phone's key, the widgets' data and your unsent drafts from the
                  phone. Your bots and chats stay on the computer. There, <code>omh mobile pair --list</code> shows this
                  phone until you remove it with <code>omh mobile unpair</code>.
                </p>
                <div className="btn-row">
                  <button className="btn danger" disabled={busy} onClick={() => void forget()}>
                    Forget
                  </button>
                  <button className="btn small" disabled={busy} onClick={() => setForgetting(false)}>
                    Keep
                  </button>
                </div>
              </div>
            ) : (
              <div className="btn-row">
                <button className="btn small" disabled={busy} onClick={() => setForgetting(true)}>
                  Forget this computer
                </button>
              </div>
            )}
          </section>
        )}
      </main>

      {!probe && (
        <footer className="dock">
          <button className="btn primary" disabled={busy || !host.trim() || !user.trim()} onClick={() => void check()}>
            {busy ? "Checking the computer…" : "Check the computer"}
          </button>
        </footer>
      )}
    </div>
  );
}
