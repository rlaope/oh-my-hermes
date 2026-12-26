// Settings › Connections › a bot's site logins and password managers (BOUNDARY rule 123). A password, master password or
// 2FA key stays in its input until Save: it is read once, the input is emptied, and it goes to the bridge in that one
// call. State here holds only whether the field has something. Nothing is sent again by itself.
import { useEffect, useRef, useState, type FormEvent, type ReactNode, type RefObject } from "react";
import type { LoginManager, LoginsAnswer, SavedLogin } from "../../lib/protocol";
import { t, type Key } from "../../i18n";
import { composing } from "../../lib/ime";
import { useStore, VaultFail } from "../../state/store";
import { phonePage, serverLabel, useServerMode } from "../../app/remote";
import { KEEP_OUT } from "../../chat/cards/SecureCard";
import { rereadManagers } from "../useConnections";
import { changes, failText, looksLike, managerText, PROGRAM, siteOf, stale, twin } from "./vault";
import "../../settings/accounts/accounts.css";
import "./vault.css";

type Open = { on: "add" } | { on: "edit" | "remove"; row: SavedLogin } | { on: "unlock"; m: LoginManager } | null;
type Said = { text: string; bad: boolean } | null;

function SecretField({ id, label, input, hint, onFill, disabled }: {
  id: string;
  label: string;
  input: RefObject<HTMLInputElement | null>;
  hint?: ReactNode;
  onFill: (filled: boolean) => void;
  disabled: boolean;
}) {
  const [shown, setShown] = useState(false);
  useEffect(() => {
    const hide = () => setShown(false); // another app in front
    window.addEventListener("blur", hide);
    return () => window.removeEventListener("blur", hide);
  }, []);
  return (
    <div className="vl-field" onBlur={(e) => !e.currentTarget.contains(e.relatedTarget) && setShown(false)}>
      <label htmlFor={id}>{label}</label>
      <span className="vl-in">
        <input
          ref={input}
          id={id}
          type={shown ? "text" : "password"}
          autoComplete="one-time-code"
          maxLength={4096}
          readOnly={disabled}
          aria-describedby={hint ? `${id}-hint` : undefined}
          onInput={(e) => onFill(!!e.currentTarget.value.trim())}
          data-testid={id}
          {...KEEP_OUT}
        />
        <button type="button" disabled={disabled} aria-label={`${t(shown ? "secure.hide" : "secure.show")}: ${label}`} onMouseDown={(e) => e.preventDefault()} onClick={() => setShown(!shown)}>
          {t(shown ? "secure.hide" : "secure.show")}
        </button>
      </span>
      {hint && <p id={`${id}-hint`}>{hint}</p>}
    </div>
  );
}

/** Add a login, or change one. An empty password on a change leaves the saved one as it is. */
function LoginForm({ bot, row, rows, busy, onSave, onClose }: {
  bot: string;
  row?: SavedLogin;
  rows: readonly SavedLogin[];
  busy: boolean;
  onSave: (typed: { address?: string; identifier?: string; password?: string; otp?: string }) => void;
  onClose: () => void;
}) {
  const [address, setAddress] = useState(row?.origin ?? "");
  const [who, setWho] = useState(row?.identifier ?? "");
  const [hasPw, setHasPw] = useState(false);
  const [hasOtp, setHasOtp] = useState(false);
  const [drop, setDrop] = useState(false);
  const pw = useRef<HTMLInputElement>(null);
  const otp = useRef<HTMLInputElement>(null);
  const site = siteOf(address);
  const like = site && looksLike(address, site.host);
  const { out, moved } = row ? changes(row, address, who) : { out: { address, identifier: who }, moved: true };
  const ready = !!site && !!who.trim() && (hasPw || !moved) && (moved || hasPw || hasOtp || drop);
  const same = twin(rows, address, who, row?.id);
  const save = (e: FormEvent) => {
    e.preventDefault();
    if (!ready || busy) return;
    const password = pw.current?.value ?? "";
    const key = otp.current?.value ?? "";
    for (const el of [pw.current, otp.current]) if (el) el.value = "";
    setHasPw(false);
    setHasOtp(false);
    onSave({ ...out, ...(password.trim() ? { password } : {}), ...(key.trim() ? { otp: key } : drop ? { otp: "" } : {}) });
  };
  return (
    <form className="st-grp vl-form" onSubmit={save} aria-label={t(row ? "vl.edit" : "vl.add")} data-testid="vl-form">
      <div className="vl-field">
        <label htmlFor="vl-address">{t("vl.address")}</label>
        <input id="vl-address" value={address} onChange={(e) => setAddress(e.target.value)} autoFocus dir="ltr" inputMode="url" autoComplete="off" maxLength={2048} readOnly={busy} aria-invalid={(!!address.trim() && !site) || undefined} aria-describedby="vl-address-hint" data-testid="vl-address" {...KEEP_OUT} />
        <p id="vl-address-hint" aria-live="polite" data-testid="vl-site">
          {!address.trim() ? t("vl.addressHint") : site ? t("vl.savedFor", { site: site.origin }) : t("vl.badAddress")}
          {like && <b className="vl-warn">{t("secure.readsAs", { name: like })}</b>}
        </p>
      </div>
      <div className="vl-field">
        <label htmlFor="vl-user">{t("secure.user")}</label>
        <input id="vl-user" value={who} onChange={(e) => setWho(e.target.value)} dir="ltr" autoComplete="off" maxLength={254} readOnly={busy} data-testid="vl-user" {...KEEP_OUT} />
        {same && <p className="vl-warn" role="status" data-testid="vl-twin">{t("vl.twin", { site: same.host, user: same.identifier })}</p>}
      </div>
      <SecretField id="vl-password" label={t("secure.password")} input={pw} disabled={busy} onFill={setHasPw} hint={row ? t(moved ? "vl.pwAgain" : "vl.pwKeep") : undefined} />
      <SecretField
        id="vl-otp"
        label={t("vl.otp")}
        input={otp}
        disabled={busy || drop}
        onFill={setHasOtp}
        hint={
          <>
            {t("vl.otpHint")}
            {row?.has_otp && <> {t(moved ? "vl.otpGoes" : "vl.otpKeep")}</>}
          </>
        }
      />
      {row?.has_otp && !moved && (
        <label className="vl-check">
          <input type="checkbox" checked={drop} disabled={busy || hasOtp} onChange={(e) => setDrop(e.target.checked)} data-testid="vl-otp-drop" />
          {t("vl.otpRemove")}
        </label>
      )}
      <div className="vl-acts">
        <button type="submit" className="st-btn primary" disabled={!ready || busy} data-testid="vl-save">
          {t(busy ? "vl.saving" : "vl.save", { bot })}
        </button>
        <button type="button" className="st-btn" disabled={busy} onClick={onClose}>
          {t("page.cancel")}
        </button>
      </div>
    </form>
  );
}

function UnlockForm({ bot, m, busy, onUnlock, onClose }: { bot: string; m: LoginManager; busy: boolean; onUnlock: (password: string) => void; onClose: () => void }) {
  const [filled, setFilled] = useState(false);
  const pw = useRef<HTMLInputElement>(null);
  useEffect(() => pw.current?.focus(), []);
  return (
    <form
      className="vl-form"
      aria-label={t("secure.unlock", { name: m.name })}
      data-testid="vl-unlock-form"
      onSubmit={(e) => {
        e.preventDefault();
        const typed = pw.current?.value ?? "";
        if (!typed.trim() || busy) return;
        pw.current!.value = "";
        setFilled(false);
        onUnlock(typed);
      }}
    >
      <SecretField id="vl-master" label={t("secure.master", { name: m.name })} input={pw} disabled={busy} onFill={setFilled} hint={t("vl.m.until", { bot })} />
      <div className="vl-acts">
        <button type="submit" className="st-btn primary" disabled={!filled || busy} data-testid="vl-unlock-go">
          {t(busy ? "vl.m.unlocking" : "secure.goUnlock")}
        </button>
        <button type="button" className="st-btn" disabled={busy} onClick={onClose}>
          {t("page.cancel")}
        </button>
      </div>
    </form>
  );
}

export function VaultView({ bot, botName, onBack }: { bot: string; botName: string; onBack: () => void }) {
  const s = useStore();
  const server = useServerMode();
  const [data, setData] = useState<LoginsAnswer | null>(null);
  const [fail, setFail] = useState<string | null>(null);
  const [reading, setReading] = useState(true);
  const [open, setOpen] = useState<Open>(null);
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<Said>(null);
  const root = useRef<HTMLDivElement>(null);
  const yes = useRef(false); // the person's yes to a read that can start Chrome: for this opening of the view only
  const latest = useRef(0);
  const from = useRef<HTMLElement | null>(null);
  const blocked: Key | null = phonePage() ? "vl.phone" : globalThis.isSecureContext ? null : "secure.insecure";

  const read = async (): Promise<LoginsAnswer | null> => {
    const n = ++latest.current;
    setReading(true);
    try {
      const got = await s.vault("logins.list", { bot, ...(yes.current ? { browser_ok: true } : {}) });
      if (n !== latest.current) return null;
      setData(got);
      setFail(null);
      return got;
    } catch (e) {
      if (n === latest.current) setFail(e instanceof VaultFail ? e.code : "failed");
      return null;
    } finally {
      if (n === latest.current) setReading(false);
    }
  };
  useEffect(() => {
    if (blocked !== "vl.phone") void read();
    return () => void latest.current++;
  }, [bot]);

  const show = (next: Open) => {
    from.current = document.activeElement as HTMLElement | null;
    setSaid(null);
    setOpen(next);
  };
  const close = () => setOpen(null);
  useEffect(() => {
    const at = from.current;
    if (open || busy || !at) return;
    from.current = null;
    // the button it was opened from; Add was drawn anew, and a row that is gone leaves the way back
    const again = at.dataset.testid === "vl-add" ? "vl-add" : "vl-back";
    (at.isConnected ? at : root.current?.querySelector<HTMLElement>(`[data-testid=${again}]`))?.focus();
  }, [open, busy]);
  /** One change, then the list as Hermes has it now. */
  const act = async (work: () => Promise<unknown>, done: Key, vars: Record<string, string>, manager = false) => {
    setBusy(true);
    setSaid(null);
    try {
      await work();
      close();
      setSaid({ text: t(done, vars), bad: false });
      if (manager) void rereadManagers(bot);
      return await read();
    } catch (e) {
      const code = e instanceof VaultFail ? e.code : "failed";
      const typed = open?.on === "add" || open?.on === "edit" || open?.on === "unlock";
      setSaid({ text: `${t(open?.on === "unlock" && code === "refused" ? "vl.e.unlock" : failText(code), { bot: botName })}${typed ? ` ${t("vl.e.cleared")}` : ""}`, bad: true });
      if (stale(code)) {
        close();
        await read();
      } else {
        // the button that was pressed was disabled while it was sent, which dropped the focus to the page
        requestAnimationFrame(() => root.current?.contains(document.activeElement) || root.current?.querySelector<HTMLElement>("form input[type=password], [role=alertdialog] button")?.focus());
      }
      return null;
    } finally {
      setBusy(false);
    }
  };
  const lock = async (m: LoginManager) => {
    const now = await act(() => s.vault("managers.lock", { bot, name: m.id }), "vl.m.didLock", { name: m.name }, true);
    if (now?.managers.find((x) => x.id === m.id)?.unlocked) setSaid({ text: t("vl.m.kept", { name: m.name }), bad: true });
  };

  const ask = open?.on === "remove" ? open.row : null;
  const rows = data?.rows ?? [];
  return (
    <div
      ref={root}
      className="vl"
      data-testid="vault-view"
      onKeyDown={(e) => {
        if (e.key !== "Escape" || composing(e)) return;
        e.preventDefault();
        e.stopPropagation();
        if (busy) return;
        if (open) close();
        else onBack();
      }}
    >
      <div className="svc-dhead">
        <button type="button" className="st-btn" onClick={onBack} autoFocus data-testid="vl-back">
          {t("cn.back")}
        </button>
        {blocked !== "vl.phone" && (
          <button type="button" className="st-btn" aria-disabled={reading || busy} onClick={() => !reading && !busy && void read()} data-testid="vl-again">
            {t(reading ? "cn.checking" : "cn.again")}
          </button>
        )}
      </div>
      <div className="svc-title">
        <h2>{t("vl.title", { bot: botName })}</h2>
      </div>
      {server.mode === "remote" && <p className="st-note">{t("secure.on", { server: serverLabel(server) })}</p>}
      {blocked && <p className="st-grp svc-none" data-testid="vl-blocked">{t(blocked)}</p>}
      <p className={said?.bad ? "vl-said bad" : "vl-said"} role={said?.bad ? "alert" : "status"} data-testid="vl-said">
        {said?.text}
      </p>
      {fail && !reading && (
        <div className="st-grp svc-none" data-testid="vl-fail">
          <p>{t(fail === "unknown" || fail === "timeout" || fail === "refused" ? "vl.e.failed" : failText(fail), { bot: botName })}</p>
          {fail === "bot_offline" && (
            <button type="button" className="st-btn" onClick={() => s.openSettings(`bot:${bot}`)}>
              {t("cn.go.bot", { bot: botName })}
            </button>
          )}
        </div>
      )}
      {!fail && !data && reading && <p className="st-grp svc-none" role="status">{t("vl.reading")}</p>}
      {!fail && data && (
        <>
          <h3 className="st-gh">{t("vl.logins")}</h3>
          {data.needs_browser ? (
            <div className="st-grp svc-none" data-testid="vl-browser">
              <p>{t("vl.browser", { bot: botName })}</p>
              <button
                type="button"
                className="st-btn"
                disabled={reading}
                onClick={() => {
                  yes.current = true;
                  void read();
                }}
                data-testid="vl-browser-yes"
              >
                {t("vl.browserYes")}
              </button>
            </div>
          ) : (
            <>
              <div className="st-grp" data-testid="vl-rows">
                {rows.map((r) => (
                  <div key={r.id} className="vl-row" data-testid="vl-row">
                    <span className="svc-name">
                      <b dir="ltr">{r.origin.startsWith("http://") ? r.origin : r.host}</b>
                      {r.reads_as && <span className="vl-warn">{t("secure.readsAs", { name: r.reads_as })}</span>}
                      <span>{[r.identifier, r.label !== r.host ? r.label : "", r.has_otp ? t("vl.has2fa") : ""].filter(Boolean).join(" · ")}</span>
                    </span>
                    {!blocked && (
                      <span className="vl-acts">
                        <button type="button" className="st-btn" disabled={busy} aria-label={`${t("vl.edit")}: ${r.host}, ${r.identifier}`} onClick={() => show({ on: "edit", row: r })} data-testid="vl-edit">
                          {t("vl.edit")}
                        </button>
                        <button type="button" className="st-btn" disabled={busy} aria-label={`${t("vl.remove")}: ${r.host}, ${r.identifier}`} onClick={() => show({ on: "remove", row: r })} data-testid="vl-remove">
                          {t("vl.remove")}
                        </button>
                      </span>
                    )}
                    {open?.on === "edit" && open.row.id === r.id && (
                      <LoginForm
                        bot={botName}
                        row={r}
                        rows={rows}
                        busy={busy}
                        onClose={close}
                        onSave={(typed) => void act(() => s.vault("logins.update", { bot, login: r.id, revision: open.row.revision, ...typed }), "vl.didSave", { bot: botName })}
                      />
                    )}
                    {ask?.id === r.id && (
                      <div className="acc-confirm" role="alertdialog" aria-label={t("vl.remove")} data-testid="vl-confirm">
                        <span>{t("vl.removeAsk", { site: r.host, user: r.identifier, bot: botName })}</span>
                        <button type="button" className="st-btn danger" disabled={busy} onClick={() => void act(() => s.vault("logins.remove", { bot, login: r.id }), "vl.didRemove", { site: r.host })} data-testid="vl-remove-yes">
                          {t("vl.remove")}
                        </button>
                        <button type="button" className="st-btn" disabled={busy} onClick={close} autoFocus>
                          {t("page.cancel")}
                        </button>
                      </div>
                    )}
                  </div>
                ))}
                {!rows.length && <p className="svc-none" data-testid="vl-none">{t("vl.none", { bot: botName })}</p>}
              </div>
              {!blocked &&
                (open?.on === "add" ? (
                  <LoginForm bot={botName} rows={rows} busy={busy} onClose={close} onSave={(typed) => void act(() => s.vault("logins.add", { bot, address: "", identifier: "", password: "", ...typed }), "vl.didSave", { bot: botName })} />
                ) : (
                  <button type="button" className="st-btn vl-add" disabled={busy} onClick={() => show({ on: "add" })} data-testid="vl-add">
                    {t("vl.add")}
                  </button>
                ))}
              {data.others > 0 && <p className="st-note">{t("vl.others", { n: data.others })}</p>}
            </>
          )}
          <p className="st-note" data-testid="vl-about">{t("vl.about", { bot: botName })}</p>
          <h3 className="st-gh">{t("cn.g.managers")}</h3>
          <div className="st-grp">
            {data.managers.map((m) => (
              <div key={m.id} className="vl-row" data-testid="vl-manager" data-manager={m.id}>
                <span className="svc-name">
                  <b>{m.name}</b>
                  <span>{t(managerText(m), { cmd: PROGRAM[m.id] ?? m.id, n: m.items ?? 0, bot: botName })}</span>
                  {m.installed && m.enabled && m.unlocked && <span>{t("vl.m.until", { bot: botName })}</span>}
                </span>
                {m.installed && !blocked && (
                  <span className="vl-acts">
                    {m.enabled && (m.unlocked ? (
                      <button type="button" className="st-btn" disabled={busy} aria-label={`${t("vl.m.lock")}: ${m.name}`} onClick={() => void lock(m)} data-testid="vl-lock">
                        {t("vl.m.lock")}
                      </button>
                    ) : (
                      <button type="button" className="st-btn" disabled={busy} aria-label={t("secure.unlock", { name: m.name })} onClick={() => show({ on: "unlock", m })} data-testid="vl-unlock">
                        {t("secure.goUnlock")}
                      </button>
                    ))}
                    <button
                      type="button"
                      role="switch"
                      aria-checked={m.enabled}
                      aria-label={t("vl.m.use", { bot: botName, name: m.name })}
                      className="acc-switch"
                      disabled={busy}
                      onClick={() => void act(() => s.vault("managers.set", { bot, name: m.id, enabled: !m.enabled }), m.enabled ? "vl.m.didOff" : "vl.m.didOn", { bot: botName, name: m.name }, true)}
                      data-testid="vl-manager-on"
                    >
                      <span />
                    </button>
                  </span>
                )}
                {open?.on === "unlock" && open.m.id === m.id && (
                  <UnlockForm bot={botName} m={m} busy={busy} onClose={close} onUnlock={(password) => void act(() => s.vault("managers.unlock", { bot, name: m.id, password }), "vl.m.didUnlock", { name: m.name }, true)} />
                )}
              </div>
            ))}
            {!data.managers.length && <p className="svc-none">{t("cn.why.unsupported")}</p>}
          </div>
        </>
      )}
    </div>
  );
}
