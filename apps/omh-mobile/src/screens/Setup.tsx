import { useEffect, useRef, useState } from "react";
import type { Backend } from "../backend";
import { pairCommand } from "../pair";
import { asLinkError, type ConfigView, type LinkError, type Probe } from "../types";
import { t } from "../texts";
import { askNetwork, networkBlocked } from "../../../omher/src/phone/homeNetwork";
import { ErrorNotice, Icon, PhoneSettings, Rule, whyNot, Words } from "../ui";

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
      // as config.rs `validate` checks them
      if (/[\s@/]/.test(host.trim())) throw { kind: "invalid_host", message: "" };
      if (/\s/.test(user.trim())) throw { kind: "invalid_user", message: "" };
      if (!(candidate.port >= 1 && candidate.port <= 65535)) throw { kind: "invalid_port", message: "" };
      await askNetwork(host);
      setProbe(await be.connectProbe(candidate));
    } catch (e) {
      setError(whyNot(asLinkError(e), host));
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
          <button className="icon-btn back" aria-label={t("back")} disabled={busy && !!probe} onClick={onCancel}>
            {Icon.back}
          </button>
        )}
        <h1>{t("setup.title")}</h1>
      </header>

      <main className="scroll">
        <p className="lede">{t("setup.lede")}</p>

        <section aria-label={t("setup.pair")}>
          <Rule step={1}>{t("setup.pair")}</Rule>
          {keyError ? (
            <ErrorNotice error={keyError} />
          ) : (
            <>
              <p className="step">{t("setup.trust")}</p>
              <div className="mono-box">{key ? pairCommand(key) : "…"}</div>
              <p className="step">
                <Words>{t("setup.run")}</Words>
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
                  {t(copied === "command" ? "copied" : "setup.copyCommand")}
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
                  {t(copied === "key" ? "copied" : "setup.copyKey")}
                </button>
              </div>
            </>
          )}
        </section>

        <section aria-label={t("setup.computer")}>
          <Rule step={2}>{t("setup.computer")}</Rule>
          <label className="field">
            <span>{t("field.name")}</span>
            <input disabled={busy} value={label} placeholder="studio" autoCapitalize="off" autoCorrect="off" spellCheck={false} onChange={(e) => (setLabel(e.target.value), edited())} />
          </label>
          <label className="field">
            <span>{t("field.host")}</span>
            <input disabled={busy} value={host} placeholder={t("field.hostHint")} inputMode="url" autoCapitalize="off" autoCorrect="off" spellCheck={false} onChange={(e) => {
              if (host === l?.host && label === l.label) setLabel("");
              setHost(e.target.value);
              edited();
            }} />
          </label>
          <div className="fields-2">
            <label className="field">
              <span>{t("field.user")}</span>
              <input disabled={busy} value={user} placeholder={t("field.userHint")} autoCapitalize="off" autoCorrect="off" spellCheck={false} onChange={(e) => (setUser(e.target.value), edited())} />
            </label>
            <label className="field">
              <span>{t("field.port")}</span>
              <input disabled={busy} value={port} inputMode="numeric" pattern="[0-9]*" onChange={(e) => (setPort(e.target.value.replace(/\D/g, "")), edited())} />
            </label>
          </div>
        </section>

        {!error && host.trim() !== "" && networkBlocked(host) && <p className="step">{t("setup.network")}</p>}

        <div ref={resultRef} style={{ scrollMarginTop: 12 }} />
        {error && (
          <ErrorNotice error={error}>
            {error.kind === "no_network" && (
              <div className="btn-row">
                <PhoneSettings />
              </div>
            )}
          </ErrorNotice>
        )}

        {probe?.state === "new" && (
          <section className="notice" aria-label={t("key.new")}>
            <div className="title">{t("key.new")}</div>
            <div className="fp-label">{t("key.shown")}</div>
            <div className="fp">{probe.fingerprint}</div>
            <p className="hint"><Words>{t("key.compare")}</Words></p>
            <div className="cmd">ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub</div>
            <div className="btn-row">
              <button className="btn primary" disabled={busy} onClick={() => void pin(probe.fingerprint)}>
                {t("key.pin")}
              </button>
            </div>
          </section>
        )}

        {probe?.state === "pinned" && (
          <section className="notice ok" aria-label={t("key.same")}>
            <div className="title">{t("key.same")}</div>
            <div className="fp">{probe.fingerprint}</div>
            <div className="btn-row">
              <button className="btn primary" disabled={busy} onClick={() => void pin(probe.fingerprint)}>
                {t("continue")}
              </button>
            </div>
          </section>
        )}

        {probe?.state === "mismatch" && (
          <section className="notice bad" role="alert" aria-label={t("key.changed")}>
            <div className="title">{t("key.changed")}</div>
            <div className="fp-label">{t("key.pinned")}</div>
            <div className="fp old">{probe.pinned_fingerprint}</div>
            <div className="fp-label">{t("key.now")}</div>
            <div className="fp new">{probe.fingerprint}</div>
            <p className="hint">{t("key.changedHelp")}</p>
            <div className="btn-row">
              <button className="btn danger" disabled={busy} onClick={() => void pin(probe.fingerprint)}>
                {t("key.trust")}
              </button>
            </div>
          </section>
        )}

        {l && !probe && (
          <section aria-label={t("forget")} style={{ marginTop: 32 }}>
            <Rule>{t("forget")}</Rule>
            {forgetting ? (
              <div className="notice bad">
                <div className="title">{t("forget.ask", { name: l.label })}</div>
                <p className="hint">
                  <Words>{t("forget.help")}</Words>
                </p>
                <div className="btn-row">
                  <button className="btn danger small" disabled={busy} onClick={() => void forget()}>
                    {t("forget.yes")}
                  </button>
                  <button className="btn small" disabled={busy} onClick={() => setForgetting(false)}>
                    {t("forget.no")}
                  </button>
                </div>
              </div>
            ) : (
              <div className="btn-row">
                <button className="btn small" disabled={busy} onClick={() => setForgetting(true)}>
                  {t("forget")}
                </button>
              </div>
            )}
          </section>
        )}
      </main>

      {!probe && (
        <footer className="dock">
          <button className="btn primary" disabled={busy || !host.trim() || !user.trim()} onClick={() => void check()}>
            {t(busy ? "checking" : "check")}
          </button>
        </footer>
      )}
    </div>
  );
}
