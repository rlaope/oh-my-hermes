import { useEffect, useState, type FormEvent } from "react";
import { Dialog } from "./Dialog";
import { mobileStore } from "./model";
import { m, type MobileKey } from "./strings";
import { connectionFailure, newServerId, sshTunnels, validFingerprint, validPort, validToken, type ManualServer, type SshServer } from "./tunnel";

export function ServerForm({ existing, onClose }: { existing?: ManualServer; onClose: () => void }) {
  const [ssh] = useState(sshTunnels);
  const [label, setLabel] = useState(existing?.label ?? "");
  const [host, setHost] = useState(existing?.host ?? "");
  const [user, setUser] = useState("");
  const [port, setPort] = useState(existing ? String(existing.port) : ssh ? "22" : "");
  const [token, setToken] = useState("");
  const [key, setKey] = useState("");
  const [keyError, setKeyError] = useState(false);
  const [copied, setCopied] = useState(false);
  const [candidate, setCandidate] = useState<SshServer | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<MobileKey | null>(null);

  useEffect(() => {
    if (!ssh || existing) return;
    let current = true;
    void ssh.publicKey().then((result) => {
      if (current) setKey(result);
    }).catch(() => { if (current) setKeyError(true); });
    return () => { current = false; };
  }, [ssh, existing]);

  async function connect() {
    if (busy) return;
    const name = label.trim();
    const address = host.trim();
    const parsedPort = Number(port);
    if (!address || !validPort(parsedPort)) return;
    setError(null);
    setBusy(true);
    try {
      const common = { label: name || address, host: address, port: parsedPort };
      if (ssh && !existing) {
        if (!candidate) {
          const remoteUser = user.trim();
          if (!remoteUser) return;
          const pinned = await ssh.fingerprint(address, parsedPort);
          if (!validFingerprint(pinned)) throw new Error("Invalid host fingerprint");
          setCandidate({ ...common, kind: "ssh", id: newServerId(), user: remoteUser, pinned });
          return;
        }
        await mobileStore.connect(candidate);
      } else {
        const secret = token.trim();
        if (!validToken(secret)) { setError("tokenFormat"); return; }
        setToken("");
        await mobileStore.connect({ ...common, kind: "manual", id: existing?.id ?? newServerId() }, secret);
      }
      onClose();
    } catch (error) {
      // Only an SSH target can be on the local network; a browser server is a loopback forward.
      const sshHost = ssh && !existing ? candidate?.host ?? address : undefined;
      const failure = connectionFailure(error, sshHost);
      const localNetwork = failure === "localNetworkDenied" || failure === "localNetworkHint";
      setError(ssh && !candidate && !existing && !localNetwork ? "keyCheckFailed" : failure);
    } finally {
      setBusy(false);
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    void connect();
  }

  return (
    <Dialog title={m(existing ? "reconnect" : "addServer")} onClose={onClose} busy={busy}>
      <form className="server-form" onSubmit={submit} autoComplete="off">
        {candidate ? (
          <div className="trust-block">
            <strong>{candidate.user}@{candidate.host}:{candidate.port}</strong>
            <p>{m("verifyKey")}</p>
            <span>{m("fingerprint")}</span>
            <code data-testid="ssh-fingerprint">{candidate.pinned}</code>
          </div>
        ) : (
          <>
            {ssh && !existing ? (
              <div className="public-key">
                <label htmlFor="public-key">{m("publicKey")}</label>
                <p>{m("installKey")}</p>
                <textarea id="public-key" data-testid="ssh-public-key" value={key} rows={3} readOnly />
                <button type="button" data-testid="ssh-copy-key" disabled={!key} onClick={async () => {
                  if (navigator.clipboard) {
                    try {
                      await navigator.clipboard.writeText(key);
                      setCopied(true);
                      return;
                    } catch { /* Select the key for manual copying. */ }
                  }
                  const box = document.querySelector<HTMLTextAreaElement>("#public-key");
                  box?.focus();
                  box?.select();
                }}>{m(copied ? "copied" : "copyKey")}</button>
                {keyError && <p role="alert" className="error">{m("keyError")}</p>}
              </div>
            ) : <p className="muted">{m("manualHint")}</p>}
            <fieldset disabled={busy}>
              <label>{m("serverLabel")}<input data-testid="server-label" value={label} onChange={(e) => setLabel(e.target.value)} readOnly={!!existing} maxLength={80} /></label>
              <label>{m("serverHost")}<input data-testid="server-host" value={host} onChange={(e) => setHost(e.target.value)} readOnly={!!existing} autoCapitalize="none" spellCheck={false} required maxLength={255} placeholder="hermes.example.com" /></label>
              <div className="server-fields">
                {ssh && !existing && <label>{m("sshUser")}<input data-testid="server-user" value={user} onChange={(e) => setUser(e.target.value)} autoCapitalize="none" spellCheck={false} required maxLength={64} /></label>}
                <label>{m(ssh && !existing ? "sshPort" : "forwardPort")}<input data-testid="server-port" type="number" inputMode="numeric" min={1} max={65535} required value={port} onChange={(e) => setPort(e.target.value)} /></label>
              </div>
              {(!ssh || existing) && <label>{m("token")}<input data-testid="server-token" type="password" autoComplete="off" value={token} onChange={(e) => setToken(e.target.value)} required maxLength={32} /></label>}
            </fieldset>
          </>
        )}
        {error && <p className="error" role="alert">{m(error)}</p>}
        <div className="dialog-actions">
          <button type="button" disabled={busy} onClick={() => candidate ? (setCandidate(null), setError(null)) : onClose()}>{m("cancel")}</button>
          <button className="primary" type="submit" disabled={busy || (!!ssh && !existing && !key)}
            data-testid={candidate ? "ssh-trust" : "server-connect"}>
            {m(busy ? "connecting" : candidate ? "trust" : ssh && !existing ? "checkKey" : "connect")}
          </button>
        </div>
      </form>
    </Dialog>
  );
}
