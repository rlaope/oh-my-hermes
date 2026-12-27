// Settings › Connections › a bot's model keys (BOUNDARY rule 126). A key stays in its input until Save: it is read once,
// the input is emptied, and it goes to the bridge in that one call. State here holds only whether the field has something.
// Nothing is sent again by itself.
import { useEffect, useRef, useState, type FormEvent } from "react";
import type { KeyProvider } from "../../lib/protocol";
import { t, type Key } from "../../i18n";
import { composing } from "../../lib/ime";
import { useStore, VaultFail } from "../../state/store";
import { phonePage, serverLabel, useServerMode } from "../../app/remote";
import { holdLeave } from "../../state/leave";
import { rereadModels } from "../useConnections";
import { late } from "../vault/late";
import { FormEnd, off, SecretField } from "../vault/VaultView";
import { goesText, hasKey, keyFailed, keyFits, leftText, plainWay, seenOf, staysText, wayText } from "./keys";
import "../../settings/accounts/accounts.css";
import "../vault/vault.css";

/** `id` "" is a new key whose provider is not picked yet. */
type Open = { on: "set" | "remove"; id: string; isNew: boolean } | null;

export function KeysView({ bot, botName, onBack }: { bot: string; botName: string; onBack: () => void }) {
  const s = useStore();
  const server = useServerMode();
  const [rows, setRows] = useState<readonly KeyProvider[] | null>(null);
  const [fail, setFail] = useState<string | null>(null);
  const [reading, setReading] = useState(false);
  const [open, setOpen] = useState<Open>(null);
  const [has, setHas] = useState(false);
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<{ text: string; bad: boolean } | null>(null);
  const [asking, setAsking] = useState<(() => void) | null>(null); // what waits for "drop what you typed?"
  const field = useRef<HTMLInputElement>(null);
  const root = useRef<HTMLDivElement>(null);
  const gone = useRef(false); // the person left, maybe with a change on its way
  const latest = useRef(0);
  const from = useRef<string | null>(null);
  const blocked: Key | null = phonePage() ? "kv.phone" : globalThis.isSecureContext ? null : "secure.insecure";

  /** The providers as Hermes has them now. A read that fails leaves the last list and an open form as they are. */
  const read = async (): Promise<readonly KeyProvider[] | null> => {
    const n = ++latest.current;
    setReading(true);
    try {
      const got = (await s.vault("keys.models", { bot })).rows;
      if (gone.current) return got;
      if (n !== latest.current) return null;
      setRows(got);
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
    gone.current = false;
    if (blocked !== "kv.phone") void read();
    return () => {
      gone.current = true;
    };
  }, []);

  const empty = () => {
    if (field.current) field.current.value = "";
    setHas(false);
  };
  const close = () => {
    empty();
    setAsking(null);
    setOpen(null);
  };
  /** Goes on, after asking when a key was typed. Not while a change runs: its result finds the person anyway. */
  const leave = (go: () => void) => {
    if (busy) return;
    if (has) setAsking(() => go);
    else go();
  };
  useEffect(() =>
    holdLeave((go) => {
      if (busy || !has) return false;
      setAsking(() => go);
      return true;
    }),
  );
  const show = (next: Open) =>
    leave(() => {
      from.current = next && `${next.on}:${next.isNew ? "" : next.id}`;
      setSaid(null);
      close();
      setOpen(next);
    });

  useEffect(() => {
    if (busy) return;
    const view = root.current;
    const at = document.activeElement;
    const lost = !at || at === document.body || at.matches(":disabled");
    if (!open && from.current !== null) {
      const opener = view?.querySelector<HTMLElement>(`[data-from="${from.current}"]`);
      from.current = null;
      (opener ?? view?.querySelector<HTMLElement>("[data-testid=vl-back]"))?.focus();
    } else if (asking) view?.querySelector<HTMLElement>("[data-testid=vl-keep]")?.focus();
    else if (open && (lost || !at.closest("form, [role=alertdialog]"))) view?.querySelector<HTMLElement>("form select, form input, [role=alertdialog] button")?.focus();
    view?.querySelector("[data-testid=vl-said]")?.scrollIntoView({ block: "nearest" });
  }, [open, busy, said, asking]);

  // the row of an open form or question is gone from the list: nothing would draw it
  useEffect(() => {
    if (!rows || !open || open.isNew || rows.some((r) => hasKey(r) && r.id === open.id)) return;
    const typed = has;
    close();
    if (!busy) setSaid({ text: [t("kv.gone"), typed ? t("kv.cleared") : ""].filter(Boolean).join(" "), bad: true });
  }, [rows]);

  /** One change, sent once. When it is not known what came of it, the list is read again and says what is there now. */
  const act = async (r: KeyProvider, removing: boolean, work: () => Promise<unknown>) => {
    if (busy) return;
    const names = { bot: botName, name: r.name };
    const say = (text: string, bad: boolean) => {
      if (gone.current) late.add({ bot, about: "keys", name: botName, text, bad });
      else setSaid({ text, bad });
    };
    setBusy(true);
    setSaid(null);
    try {
      await work();
      const done = (now: KeyProvider) =>
        [t(removing ? "kv.didRemove" : "kv.didSave", names), removing ? leftText(r) : staysText(now)].filter(Boolean).join("\n");
      close();
      say(done(r), false);
      const got = await read();
      const now = got?.find((x) => x.id === r.id);
      const then = !got ? t("vl.now.unread") : removing && now && hasKey(now) ? t("kv.now.saved", names) : "";
      if (!gone.current) say([done(now ?? r), then].filter(Boolean).join(" "), false);
    } catch (e) {
      const { kind, text } = keyFailed(e instanceof VaultFail ? e.code : "failed");
      const first = t(text, names);
      const cleared = removing ? "" : t("kv.cleared");
      if (kind === "nothing") return say([first, cleared].filter(Boolean).join(" "), true);
      const got = await read();
      const now = got?.find((x) => x.id === r.id);
      if (got && !open?.isNew && !(now && hasKey(now))) close(); // its row is gone, and the form with it
      const then =
        !now ? t("vl.now.unread")
        : kind === "changed" ? (removing ? "" : goesText(now, botName))
        : t(!hasKey(now) ? "kv.now.none" : removing || !hasKey(r) ? "kv.now.saved" : "kv.now.either", names);
      say([first, then, cleared].filter(Boolean).join("\n"), true);
    } finally {
      setBusy(false);
      rereadModels(bot);
    }
  };
  const save = (e: FormEvent, r: KeyProvider | undefined) => {
    e.preventDefault();
    const key = (field.current?.value ?? "").trim();
    if (!r || busy || asking || !key || r.unclear) return;
    if (!keyFits(key)) return setSaid({ text: t("kv.badKey"), bad: true }); // it stays in the field, to be looked at
    empty();
    void act(r, false, () => s.vault("keys.model_set", { bot, provider: r.id, key, seen: seenOf(r) }));
  };

  const mine = (rows ?? []).filter(hasKey);
  /** "Replace" only where the new key takes the place of the one in use. */
  const label = (r: KeyProvider, of?: true): string => t(staysText(r) ? (of ? "kv.anotherFor" : "kv.another") : of ? "kv.replaceFor" : "kv.replace", { name: r.name });
  const editing = (r: KeyProvider) => open?.on === "set" && !open.isNew && open.id === r.id;
  const free = (rows ?? []).filter((r) => !hasKey(r) && !r.locked).sort((a, b) => a.name.localeCompare(b.name));
  const result = said && (
    <p className={said.bad ? "vl-said bad" : "vl-said"} data-testid="vl-said">
      {said.text}
    </p>
  );
  const form = (r: KeyProvider | undefined, isNew: boolean) => (
    <form className={isNew ? "st-grp vl-form" : "vl-form"} onSubmit={(e) => save(e, r)} aria-label={isNew || !r ? t("kv.add") : label(r, true)} data-testid="kv-form">
      {isNew && (
        <div className="vl-field">
          <label htmlFor="kv-provider">{t("kv.provider")}</label>
          <select id="kv-provider" className="svc-bot" value={r?.id ?? ""} disabled={busy} onChange={(e) => setOpen({ on: "set", id: e.target.value, isNew: true })} data-testid="kv-provider">
            <option value="" disabled>
              {t("kv.pick")}
            </option>
            {(r && !free.includes(r) ? [r, ...free] : free).map((x) => (
              <option key={x.id} value={x.id}>
                {x.name}
              </option>
            ))}
          </select>
        </div>
      )}
      <SecretField
        input={field}
        id="kv-key"
        label={t("kv.key")}
        hint={
          r && (
            <>
              <span className={plainWay(r) ? "vl-kept" : "vl-warn"} data-testid="kv-where">
                {goesText(r, botName)}
              </span>
              <span className="vl-kept" data-testid="kv-may">{t("kv.may")}</span>
              {r.unclear && <span className="vl-kept" data-testid="kv-way">{wayText(r, bot)}</span>}
              {staysText(r) ? (
                <span className="vl-warn" data-testid="kv-stays">{staysText(r)}</span>
              ) : (
                !isNew && <span>{t("kv.replaces")} </span>
              )}
              {r.shared.length > 0 && <span>{t("kv.shared", { names: r.shared.join(", ") })}</span>}
            </>
          )
        }
        disabled={busy}
        onFill={setHas}
      />
      <FormEnd
        result={result}
        asking={!!asking}
        onKeep={() => setAsking(null)}
        onDrop={() => {
          const then = asking;
          close();
          then?.();
        }}
      >
        <button type="button" className="st-btn" {...off(busy)} onClick={() => leave(close)} data-testid="kv-cancel">
          {t("page.cancel")}
        </button>
        <button type="submit" className="st-btn primary" disabled={!r || !has || !!blocked || !!r.unclear} {...off(busy)} data-testid="kv-save">
          {busy ? t("vl.saving") : isNew || !r ? t("vl.save", { bot: botName }) : label(r)}
        </button>
      </FormEnd>
    </form>
  );

  return (
    <div
      ref={root}
      className="vl"
      data-testid="keys-view"
      onKeyDownCapture={(e) => {
        if (e.key === "Enter" && e.repeat) e.preventDefault(); // held from the button that brought the focus here
      }}
      onKeyDown={(e) => {
        if (e.key !== "Escape" || composing(e)) return;
        e.preventDefault();
        e.stopPropagation();
        if (asking) setAsking(null);
        else leave(open ? close : onBack);
      }}
    >
      <p className="vh" role="alert">{said?.bad ? said.text : ""}</p>
      <p className="vh" role="status">{said && !said.bad ? said.text : ""}</p>
      <div className="svc-dhead">
        <button type="button" className="st-btn" {...off(busy)} onClick={() => leave(onBack)} autoFocus data-testid="vl-back">
          {t("cn.back")}
        </button>
        {blocked !== "kv.phone" && (
          <button type="button" className="st-btn" {...off(reading || busy)} onClick={() => !reading && !busy && void read()} data-testid="vl-again">
            {t(reading ? "cn.checking" : "cn.again")}
          </button>
        )}
      </div>
      <div className="svc-title">
        <h2>{t("kv.title", { bot: botName })}</h2>
      </div>
      {server.mode === "remote" && <p className="st-note">{t("secure.on", { server: serverLabel(server) })}</p>}
      {blocked && <p className="st-grp svc-none" data-testid="vl-blocked">{t(blocked)}</p>}
      {fail && !reading && (
        <p className="st-grp svc-none" role="alert" data-testid="vl-fail">
          {[t(fail === "forbidden" ? "kv.phone" : "kv.unread"), rows ? t("vl.before") : ""].filter(Boolean).join(" ")}
        </p>
      )}
      {!rows && reading && <p className="st-grp svc-none" role="status">{t("kv.reading")}</p>}
      {rows && (
        <>
          {!open && result}
          <div className="st-grp" data-testid="kv-rows">
            {mine.map((r) => (
              <div key={r.id} className="vl-row" data-testid="kv-row">
                <span className="svc-name">
                  <b>{r.name}</b>
                  <span>{t(r.locked ? "kv.locked" : r.saved ? "kv.saved" : "kv.inStore")}</span>
                  {!plainWay(r) && !editing(r) && <span>{goesText(r, botName)}</span>}
                </span>
                {editing(r) ? (
                  form(r, false)
                ) : open?.on === "remove" && open.id === r.id ? (
                  <div className="acc-confirm" role="alertdialog" aria-label={t("kv.removeAsk", { name: r.name, bot: botName })} data-testid="kv-confirm">
                    <span>
                      {[t("kv.removeAsk", { name: r.name, bot: botName }), r.shared.length ? t("kv.removeShared", { names: r.shared.join(", ") }) : "", leftText(r)].filter(Boolean).join(" ")}
                    </span>
                    {result}
                    <button type="button" className="st-btn" {...off(busy)} onClick={() => !busy && close()} data-testid="kv-remove-cancel">
                      {t("page.cancel")}
                    </button>
                    <button type="button" className="st-btn danger" {...off(busy)} onClick={() => void act(r, true, () => s.vault("keys.model_remove", { bot, provider: r.id }))} data-testid="kv-remove-yes">
                      {t(busy ? "kv.removing" : "vl.remove")}
                    </button>
                  </div>
                ) : (
                  !r.locked && (
                    <span className="vl-acts">
                      <button type="button" className="st-btn" {...off(busy)} disabled={!!blocked} aria-label={label(r, true)} onClick={() => show({ on: "set", id: r.id, isNew: false })} data-from={`set:${r.id}`} data-testid="kv-replace">
                        {label(r)}
                      </button>
                      <button type="button" className="st-btn" {...off(busy)} aria-label={t("kv.removeFor", { name: r.name })} onClick={() => show({ on: "remove", id: r.id, isNew: false })} data-from={`remove:${r.id}`} data-testid="kv-remove">
                        {t("vl.remove")}
                      </button>
                    </span>
                  )
                )}
              </div>
            ))}
            {!mine.length && <p className="svc-none" data-testid="kv-none">{t("kv.none", { bot: botName })}</p>}
          </div>
          {open?.on === "set" && open.isNew ? (
            form(rows.find((r) => r.id === open.id), true)
          ) : (
            <div className="vl-acts vl-add">
              <button type="button" className="st-btn" {...off(busy)} disabled={!!blocked} onClick={() => show({ on: "set", id: "", isNew: true })} data-from="set:" data-testid="kv-add">
                {t("kv.add")}
              </button>
            </div>
          )}
          <p className="st-note" data-testid="kv-about">{t("kv.about", { bot: botName })}</p>
          <p className="st-note">{t("kv.kept", { bot: botName })}</p>
          <p className="st-note">{t("kv.others")}</p>
          <div className="vl-acts vl-add">
            <button type="button" className="st-btn" onClick={() => leave(() => s.openSettings("providers"))} data-testid="kv-providers">
              {t("cn.go.providers")}
            </button>
          </div>
        </>
      )}
    </div>
  );
}
