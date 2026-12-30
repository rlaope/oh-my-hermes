// Settings › Connections › a bot's site logins and password managers (BOUNDARY rule 124). A password, master password or
// 2FA key stays in its input until Save: it is read once, the input is emptied, and it goes to the bridge in that one
// call. State here holds only whether the field has something. Nothing is sent again by itself.
import { Fragment, useEffect, useLayoutEffect, useRef, useState, type FormEvent, type ReactNode, type RefObject } from "react";
import type { LoginManager, LoginsAnswer, SavedLogin } from "../../lib/protocol";
import { t, type Key } from "../../i18n";
import { composing } from "../../lib/ime";
import { useStore, VaultFail } from "../../state/store";
import { phonePage, serverLabel, useServerMode } from "../../app/remote";
import { KEEP_OUT } from "../../chat/cards/SecureCard";
import { rereadManagers } from "../useConnections";
import { changes, failed, looksLike, managerText, PROGRAM, siteOf, twin, unread } from "./vault";
import "../../settings/accounts/accounts.css";
import { holdLeave } from "../../state/leave";
import { late, useLate } from "./late";
import { RecentUse } from "./RecentUse";
import "./vault.css";

type Open = { on: "add" } | { on: "edit" | "remove"; id: string } | { on: "unlock"; id: string } | null;
/** What was typed over a login's address and username; undefined is untouched, and follows the list. Never a secret. */
type Draft = { address?: string; who?: string };
type Typed = { address?: string; identifier?: string; password?: string; otp?: string };
/** Where a result is said: in the form or row it is about, or where the row was. */
type Place = "add" | `row:${string}` | `m:${string}` | `gone:${number}`;
type Said = { at: Place; text: string; bad: boolean } | null;

/** `cleared`: what was emptied. `refused`: better words for a refusal. `reread`: also after
 *  a refusal, for a change Hermes can do half of. `after`: what a success
 *  comes to, said only once the list was read again, or could not be. */
type More = { cleared?: string; refused?: string; manager?: boolean; reread?: boolean; after?: (got: LoginsAnswer | null) => { text: string; bad: boolean } };

/** Off for now, without dropping the focus as `disabled` does. */
export const off = (busy: boolean) => ({ "aria-disabled": busy || undefined });

/** The end of a form: what came of it, or the question before what was typed is dropped, and its buttons. */
export function FormEnd({ result, asking, onKeep, onDrop, children }: { result: ReactNode; asking: boolean; onKeep: () => void; onDrop: () => void; children: ReactNode }) {
  if (!asking)
    return (
      <>
        {result}
        <div className="vl-acts">{children}</div>
      </>
    );
  return (
    <div className="acc-confirm" role="alertdialog" aria-label={t("vl.dropAsk")} data-testid="vl-drop">
      <span>{t("vl.dropAsk")}</span>
      <button type="button" className="st-btn" onClick={onKeep} data-testid="vl-keep">
        {t("vl.keep")}
      </button>
      <button type="button" className="st-btn danger" onClick={onDrop} data-testid="vl-drop-yes">
        {t("vl.drop")}
      </button>
    </div>
  );
}
interface FormProps {
  bot: string;
  busy: boolean;
  end: { result: ReactNode; asking: boolean; onKeep: () => void; onDrop: () => void };
  /** What the form holds of the person's own, if anything. */
  filled: RefObject<Filled>;
  onClose: () => void;
}
type Filled = "" | "text" | "secret";
/** Not taken back when the form goes: the view still has to know what a form held whose login left the list. */
const useFilled = (ref: RefObject<Filled>, now: Filled) => useEffect(() => void (ref.current = now), [now]);

export function SecretField({ id, label, input, hint, onFill, disabled }: {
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
function LoginForm({ bot, row, rows, busy, end, filled, draft, onDraft, onSave, onClose }: FormProps & {
  row?: SavedLogin;
  rows: readonly SavedLogin[];
  draft: Draft;
  onDraft: (d: Draft) => void;
  onSave: (typed: Typed) => void;
}) {
  const address = draft.address ?? row?.origin ?? "";
  const who = draft.who ?? row?.identifier ?? "";
  const [hasPw, setHasPw] = useState(false);
  const [hasOtp, setHasOtp] = useState(false);
  const [drop, setDrop] = useState(false);
  const pw = useRef<HTMLInputElement>(null);
  const otp = useRef<HTMLInputElement>(null);
  const { out, moved } = row ? changes(row, address, who) : { out: { address, identifier: who }, moved: true };
  // the address it was saved with is right as it is
  const origin = row && !("address" in out) ? row.origin : siteOf(address)?.origin;
  const like = origin && looksLike(address, origin);
  const ready = !!origin && !!who.trim() && (hasPw || !moved) && (moved || hasPw || hasOtp || drop);
  const same = twin(rows, address, who, row?.id);
  useFilled(filled, hasPw || hasOtp ? "secret" : drop || (row ? moved : address.trim() || who.trim()) ? "text" : "");
  const empty = () => {
    for (const el of [pw.current, otp.current]) if (el) el.value = "";
    setHasPw(false);
    setHasOtp(false);
  };
  // typed for the login as it was: before the next paint, so Save can never take it to another site or person
  useLayoutEffect(() => {
    empty();
    setDrop(false);
  }, [row?.origin, row?.identifier]);
  const save = (e: FormEvent) => {
    e.preventDefault();
    if (!ready || busy || end.asking) return;
    const password = pw.current?.value ?? "";
    const key = otp.current?.value ?? "";
    empty();
    onSave({ ...out, ...(password.trim() ? { password } : {}), ...(key.trim() ? { otp: key } : drop ? { otp: "" } : {}) });
  };
  return (
    <form className="st-grp vl-form" onSubmit={save} aria-label={t(row ? "vl.edit" : "vl.add")} data-testid="vl-form">
      <div className="vl-field">
        <label htmlFor="vl-address">{t("vl.address")}</label>
        <input id="vl-address" value={address} onChange={(e) => onDraft({ ...draft, address: e.target.value })} autoFocus dir="ltr" inputMode="url" autoComplete="off" maxLength={2048} readOnly={busy} aria-invalid={(!!address.trim() && !origin) || undefined} aria-describedby="vl-address-hint" data-testid="vl-address" {...KEEP_OUT} />
        <p id="vl-address-hint" aria-live="polite" data-testid="vl-site">
          {!address.trim() ? t("vl.addressHint") : origin ? t("vl.savedFor", { site: origin }) : t("vl.badAddress")}
          {like && <b className="vl-warn">{t("secure.readsAs", { name: like })}</b>}
        </p>
      </div>
      <div className="vl-field">
        <label htmlFor="vl-user">{t("secure.user")}</label>
        <input id="vl-user" value={who} onChange={(e) => onDraft({ ...draft, who: e.target.value })} dir="ltr" autoComplete="off" maxLength={254} readOnly={busy} data-testid="vl-user" {...KEEP_OUT} />
        {same && <p className="vl-warn" role="status" data-testid="vl-twin">{t("vl.twin", { site: same.host, user: same.identifier })}</p>}
      </div>
      <SecretField id="vl-password" label={t("secure.password")} input={pw} disabled={busy} onFill={setHasPw} hint={row ? t(moved ? "vl.pwAgain" : "vl.pwKeep") : undefined} />
      <div>
        <SecretField id="vl-otp" label={t("vl.otp")} input={otp} disabled={busy || (drop && !moved)} onFill={(has) => (setHasOtp(has), has && setDrop(false))} hint={`${t("vl.otpHint")}${row?.has_otp && !moved ? ` ${t("vl.otpKeep")}` : ""}`} />
        <p className="vl-warn" role="status" data-testid="vl-otp-goes">{row?.has_otp && moved && !hasOtp ? t("vl.otpGoes") : ""}</p>
      </div>
      {row?.has_otp && !moved && (
        <label className="vl-check">
          <input type="checkbox" checked={drop} disabled={busy || hasOtp} onChange={(e) => setDrop(e.target.checked)} data-testid="vl-otp-drop" />
          {t("vl.otpRemove")}
        </label>
      )}
      <FormEnd {...end}>
        <button type="submit" className="st-btn primary" disabled={!ready && !busy} {...off(busy)} data-testid="vl-save">
          {t(busy ? "vl.saving" : "vl.save", { bot })}
        </button>
        <button type="button" className="st-btn" {...off(busy)} onClick={() => !busy && onClose()} data-testid="vl-cancel">
          {t("page.cancel")}
        </button>
      </FormEnd>
    </form>
  );
}

function UnlockForm({ bot, m, busy, end, filled, onUnlock, onClose }: FormProps & { m: LoginManager; onUnlock: (password: string) => void }) {
  const [has, setHas] = useState(false);
  const pw = useRef<HTMLInputElement>(null);
  useEffect(() => pw.current?.focus(), []);
  useFilled(filled, has ? "secret" : "");
  return (
    <form
      className="vl-form"
      aria-label={t("secure.unlock", { name: m.name })}
      data-testid="vl-unlock-form"
      onSubmit={(e) => {
        e.preventDefault();
        const typed = pw.current?.value ?? "";
        if (!typed.trim() || busy || end.asking) return;
        pw.current!.value = "";
        setHas(false);
        onUnlock(typed);
      }}
    >
      <p className="vl-all" data-testid="vl-all">{t("vl.m.all", { bot, name: m.name })}</p>
      <SecretField id="vl-master" label={t("secure.master", { name: m.name })} input={pw} disabled={busy} onFill={setHas} hint={t("vl.m.until", { bot })} />
      <FormEnd {...end}>
        <button type="submit" className="st-btn primary" disabled={!has && !busy} {...off(busy)} data-testid="vl-unlock-go">
          {t(busy ? "vl.m.unlocking" : "secure.goUnlock")}
        </button>
        <button type="button" className="st-btn" {...off(busy)} onClick={() => !busy && onClose()}>
          {t("page.cancel")}
        </button>
      </FormEnd>
    </form>
  );
}

const NO_LATE = { text: "", cleared: "" };
export function VaultView({ bot, botName, onBack }: { bot: string; botName: string; onBack: () => void }) {
  const s = useStore();
  const server = useServerMode();
  const [data, setData] = useState<LoginsAnswer | null>(null);
  const [fail, setFail] = useState<string | null>(null);
  const [reading, setReading] = useState(true);
  const [open, setOpen] = useState<Open>(null);
  const [draft, setDraft] = useState<Draft>({});
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<Said>(null);
  const [asking, setAsking] = useState<(() => void) | null>(null); // what waits for "drop what you typed?"
  const root = useRef<HTMLDivElement>(null);
  const yes = useRef(false); // the person's yes to a read that can start Chrome: for this opening of the view only
  const latest = useRef(0);
  const from = useRef<HTMLElement | null>(null);
  const filled = useRef<Filled>("");
  const blocked: Key | null = phonePage() ? "vl.phone" : globalThis.isSecureContext ? null : "secure.insecure";
  const rows = data?.rows ?? [];

  const gone = useRef(false); // the person left, maybe with a change on its way
  const waiting = useLate();
  const seen = useRef(0); // the last late result this view took
  const mine = waiting.items.find((x) => x.bot === bot && !x.about && x.n > seen.current);
  const lateText = useRef(NO_LATE); // said again beside what the next list shows: the change may be that very save
  /** The list as Hermes has it now. One that could not be read leaves the last one, and an open form, as they are. */
  const read = async (): Promise<LoginsAnswer | null> => {
    const n = ++latest.current;
    setReading(true);
    try {
      const got = await s.vault("logins.list", { bot, ...(yes.current ? { browser_ok: true } : {}) });
      if (gone.current) return got;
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
    gone.current = false;
    if (blocked !== "vl.phone") void read();
    return () => {
      gone.current = true;
      latest.current++;
    };
  }, [bot]);

  const close = () => {
    filled.current = "";
    lateText.current = NO_LATE;
    setOpen(null);
    setDraft({});
    setAsking(null);
  };
  /** Typed text holds the person only while its form, where the question is asked, is on the screen. */
  const holds = () => !!open && !!filled.current && !!root.current?.querySelector("form");
  /** Do `then` now, or after the person agreed to drop what the open form holds. */
  const leave = (then: () => void) => {
    if (busy) return;
    if (holds()) setAsking(() => then);
    else then();
  };
  const show = (next: Open) => {
    const at = document.activeElement as HTMLElement | null;
    leave(() => {
      from.current = at;
      lateText.current = NO_LATE; // it is about the form that was open before
      setSaid(null);
      setDraft({});
      setAsking(null);
      setOpen(next);
    });
  };
  /** The login being edited is gone: what was typed over it goes on as a new one. */
  const orphan = (row: SavedLogin) => {
    setDraft((d) => ({ address: d.address ?? row.origin, who: d.who ?? row.identifier }));
    setOpen({ on: "add" });
  };
  const last = useRef<readonly SavedLogin[]>([]);
  const told = useRef<LoginsAnswer | null>(null); // the list `act` read, and speaks about itself
  useEffect(() => {
    if (!data) return;
    const was = last.current;
    last.current = data.rows;
    if (!open || open.on === "add") return;
    if (open.on === "unlock") {
      const m = data.managers.find((x) => x.id === open.id);
      if (!m?.enabled || m.unlocked) close();
      return;
    }
    const row = was.find((r) => r.id === open.id);
    const now = data.rows.find((r) => r.id === open.id);
    const tell = (at: Place, text: string) => !busy && told.current !== data && setSaid({ at, bad: true, text: filled.current === "secret" ? `${text} ${t("vl.e.cleared")}` : text });
    const own = lateText.current;
    lateText.current = NO_LATE;
    if (now) {
      if (open.on === "edit" && row && (row.origin !== now.origin || row.identifier !== now.identifier)) {
        const shown = { site: now.origin, user: now.identifier };
        tell(`row:${now.id}`, own.text ? [own.text, t("vl.now.other", shown), own.cleared].filter(Boolean).join(" ") : t("vl.now.moved", shown));
      }
    } else if (open.on === "edit" && filled.current && row) {
      tell("add", t("vl.now.gone"));
      orphan(row);
    } else close();
  }, [data]);

  // a result that came after this view had been left: its form again, with what was typed, and what came of it.
  // Where no form is drawn yet it waits, and its notice stays
  useEffect(() => {
    if (!mine || open || busy || !data || data.needs_browser || blocked) return;
    seen.current = mine.n;
    const { form } = mine;
    if (form) {
      late.drop(mine); // said in the form from here on; without one the notice stays
      const row = form.row;
      const words = (...x: string[]) => [mine.text, ...x, form.cleared].filter(Boolean).join(" ");
      filled.current = "text";
      setDraft({ address: form.address, who: form.who });
      if (row && data.rows.some((r) => r.id === row.id)) {
        lateText.current = { text: mine.text, cleared: form.cleared };
        last.current = [row, ...last.current.filter((r) => r.id !== row.id)];
        setOpen({ on: "edit", id: row.id });
        setSaid({ at: `row:${row.id}`, text: words(), bad: mine.bad });
      } else {
        if (row) orphan(row);
        else setOpen({ on: "add" });
        setSaid({ at: "add", text: words(row ? t("vl.now.gone") : ""), bad: mine.bad });
      }
    }
    void read();
  }, [mine, open, busy, data]);

  // a form that cannot be opened before the person agrees to the read: the page says so, beside the button
  const kept = !!mine?.form && !open && !!data?.needs_browser;
  useEffect(() => {
    if (kept) root.current?.querySelector<HTMLElement>("[data-testid=vl-browser-yes]")?.focus();
  }, [kept]);

  // every way out of the page: not while a change runs, as its result finds the person anyway
  useEffect(() =>
    holdLeave((go) => {
      if (busy || !holds()) return false;
      setAsking(() => go);
      return true;
    }),
  );

  useEffect(() => {
    if (busy) return;
    const view = root.current;
    const line = view?.querySelector<HTMLElement>("[data-testid=vl-said]");
    const at = document.activeElement;
    const lost = !at || at === document.body || at.matches(":disabled");
    if (!open && from.current) {
      // the button it was opened from; Add was drawn anew, and where a row is gone its line is left
      const opener = from.current;
      from.current = null;
      const add = opener.dataset.testid === "vl-add" ? view?.querySelector<HTMLElement>("[data-testid=vl-add]") : null;
      (opener.isConnected ? opener : (add ?? line ?? view?.querySelector<HTMLElement>("[data-testid=vl-back]")))?.focus();
    } else if (asking) {
      view?.querySelector<HTMLElement>("[data-testid=vl-keep]")?.focus();
    } else if (open && lost) {
      view?.querySelector<HTMLElement>("form input[type=password], [role=alertdialog] button")?.focus();
    }
    line?.scrollIntoView({ block: "nearest" });
  }, [open, busy, said, asking]);

  /** One change, sent once, then the list as Hermes has it now. The form stays until the change is known to be done.
   *  `done` closes it and says where the result stands; `now` says what the fresh list tells about a change that met
   *  another one or got no answer. */
  const act = async <R,>(
    at: Place,
    work: () => Promise<R>,
    done: (r: R) => { at?: Place; text: string },
    now: (got: LoginsAnswer, kind: "changed" | "unknown") => { at?: Place; text: string },
    { cleared = "", refused, manager = false, reread = false, after }: More = {},
  ): Promise<void> => {
    if (busy) return;
    const say = (where: Place, bad: boolean, ...text: string[]) => setSaid({ at: where, bad, text: text.filter(Boolean).join(" ") });
    // what a person who left is told: the result itself, not words about a line or field that is not there
    // True once told: as soon as it is known, and not when the list is read, which can take long
    const tell = (text: string, bad: boolean) => {
      if (!gone.current) return false;
      const row = open?.on === "edit" ? rows.find((r) => r.id === open.id) : undefined;
      late.add({ bot, name: botName, text, bad, ...(bad && (row || open?.on === "add") ? { form: { row, ...draft, cleared } } : {}) });
      return true;
    };
    setBusy(true);
    setSaid(null);
    try {
      const ok = done(await work());
      close();
      if (!after) say(ok.at ?? at, false, ok.text);
      const knew = !after && tell(ok.text, false);
      const got = (told.current = await read());
      const end = after ? after(got) : { bad: false, text: ok.text };
      if (!knew) tell(end.text, end.bad);
      if (after) say(ok.at ?? at, end.bad, end.text);
      else if (!got) say(ok.at ?? at, false, ok.text, t("vl.now.unread"));
    } catch (e) {
      const code = e instanceof VaultFail ? e.code : "failed";
      const { kind, text } = failed(code);
      const first = code === "refused" && refused ? refused : t(text, { bot: botName });
      say(at, true, first, cleared);
      const again = kind !== "nothing" || (reread && code === "refused");
      if (!again) tell(first, true);
      else {
        const knew = !manager && tell(first, true);
        const got = (told.current = await read());
        const then = got && now(got, kind === "changed" ? "changed" : "unknown");
        // of a form, the list is there to look at when it is opened again
        if (!knew) tell([first, manager && then ? then.text : ""].filter(Boolean).join(" "), true);
        say(then?.at ?? at, true, first, then ? then.text : t("vl.now.unread"), cleared);
      }
    } finally {
      if (manager) void rereadManagers(bot);
      setBusy(false);
    }
  };

  const wiped = (x: Typed) => (x.password || x.otp ? t("vl.e.cleared") : "");
  const add = (x: Typed) => {
    const before = new Set(rows.map((r) => r.id));
    const origin = siteOf(x.address ?? "")?.origin;
    const who = (x.identifier ?? "").trim();
    void act(
      "add",
      () => s.vault("logins.add", { bot, address: "", identifier: "", password: "", ...x }),
      () => ({ text: t("vl.didSave", { bot: botName }) }),
      (got) => ({ text: t(got.rows.some((r) => !before.has(r.id) && r.origin === origin && r.identifier === who) ? "vl.now.has" : "vl.now.hasNot", { site: origin ?? "", user: who }) }),
      { cleared: wiped(x) },
    );
  };
  const update = (row: SavedLogin, x: Typed) =>
    void act(
      `row:${row.id}`,
      () => s.vault("logins.update", { bot, login: row.id, revision: row.revision, site: row.origin, ...x }),
      () => ({ text: t(row.has_otp && !x.otp && (x.address !== undefined || x.identifier !== undefined) ? "vl.didSaveNoOtp" : "vl.didSave", { bot: botName }) }),
      (got, kind) => {
        const fresh = got.rows.find((r) => r.id === row.id);
        if (!fresh) {
          orphan(row);
          return { at: "add", text: t("vl.now.gone") };
        }
        if (kind === "changed") return { text: t("vl.now.shows", { site: fresh.host, user: fresh.identifier }) };
        return { text: t(fresh.revision === row.revision ? "vl.now.same" : "vl.now.other", { site: fresh.host, user: fresh.identifier }) };
      },
      { cleared: wiped(x) },
    );
  const remove = (row: SavedLogin, index: number) =>
    void act(
      `row:${row.id}`,
      () => s.vault("logins.remove", { bot, login: row.id }),
      (r) => ({ at: `gone:${index}`, text: t(r.removed ? "vl.didRemove" : "vl.already", { site: row.host }) }),
      (got) => {
        if (got.rows.some((r) => r.id === row.id)) return { text: t("vl.now.still", { site: row.host }) };
        close();
        return { at: `gone:${index}`, text: t("vl.now.noMore", { site: row.host }) };
      },
    );
  const manager = (m: LoginManager, work: () => Promise<unknown>, done: Key, more: More = {}) =>
    void act(`m:${m.id}`, work, () => ({ text: t(done, { name: m.name, bot: botName }) }), (got) => {
      const x = got.managers.find((i) => i.id === m.id);
      return { text: t(!x?.enabled ? "vl.now.off" : x.unlocked ? "vl.now.open" : "vl.now.locked", { name: m.name, bot: botName }) };
    }, { ...more, manager: true });

  const say = (at: Place): ReactNode =>
    said?.at === at && (
      <p className={said.bad ? "vl-said bad" : "vl-said"} tabIndex={-1} data-testid="vl-said">
        {said.text}
      </p>
    );
  const end = (at: Place) => ({
    result: say(at),
    asking: !!asking,
    onKeep: () => setAsking(null),
    onDrop: () => {
      const then = asking;
      close();
      then?.();
    },
  });

  return (
    <div
      ref={root}
      className="vl"
      data-testid="vault-view"
      onKeyDownCapture={(e) => {
        // Enter still held from the button that brought the focus here is no answer to what has the focus now
        if (e.key === "Enter" && e.repeat) e.preventDefault();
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
        {blocked !== "vl.phone" && (
          <button type="button" className="st-btn" {...off(reading || busy)} onClick={() => !reading && !busy && void read()} data-testid="vl-again">
            {t(reading ? "cn.checking" : "cn.again")}
          </button>
        )}
      </div>
      <div className="svc-title">
        <h2>{t("vl.title", { bot: botName })}</h2>
      </div>
      {server.mode === "remote" && <p className="st-note">{t("secure.on", { server: serverLabel(server) })}</p>}
      {blocked && <p className="st-grp svc-none" data-testid="vl-blocked">{t(blocked)}</p>}
      {fail && !reading && (
        <div className="st-grp svc-none" role="alert" data-testid="vl-fail">
          <p>{[t(unread(fail), { bot: botName }), data ? t("vl.before") : ""].filter(Boolean).join(" ")}</p>
          {fail === "bot_offline" && (
            <button type="button" className="st-btn" onClick={() => leave(() => s.openSettings(`bot:${bot}`))}>
              {t("cn.go.bot", { bot: botName })}
            </button>
          )}
        </div>
      )}
      {!data && reading && blocked !== "vl.phone" && <p className="st-grp svc-none" role="status">{t("vl.reading")}</p>}
      {data && (
        <>
          <h3 className="st-gh">{t("vl.logins")}</h3>
          {data.needs_browser ? (
            <div className="st-grp svc-none" data-testid="vl-browser">
              <p>
                {t("vl.browser", { bot: botName })}
                {kept && <span className="vl-kept" role="status" data-testid="vl-kept">{t("vl.kept")}</span>}
              </p>
              <button
                type="button"
                className="st-btn"
                {...off(reading || busy)}
                onClick={() => {
                  if (reading || busy) return;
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
                {rows.map((r, i) => {
                  const at: Place = `row:${r.id}`;
                  const mine = open && open.on !== "add" && open.on !== "unlock" && open.id === r.id ? open.on : null;
                  return (
                    <Fragment key={r.id}>
                      {say(`gone:${i}`)}
                      <div className="vl-row" data-testid="vl-row">
                        <span className="svc-name">
                          <b dir="ltr">{r.origin.startsWith("http://") ? r.origin : r.host}</b>
                          {r.reads_as && <span className="vl-warn">{t("secure.readsAs", { name: r.reads_as })}</span>}
                          <span>{[r.identifier, r.label !== r.host ? r.label : "", r.has_otp ? t("vl.has2fa") : ""].filter(Boolean).join(" · ")}</span>
                        </span>
                        {!blocked && (
                          <span className="vl-acts">
                            <button type="button" className="st-btn" {...off(busy)} aria-label={`${t("vl.edit")}: ${r.host}, ${r.identifier}`} onClick={() => mine !== "edit" && show({ on: "edit", id: r.id })} data-testid="vl-edit">
                              {t("vl.edit")}
                            </button>
                            <button type="button" className="st-btn" {...off(busy)} aria-label={`${t("vl.remove")}: ${r.host}, ${r.identifier}`} onClick={() => mine !== "remove" && show({ on: "remove", id: r.id })} data-testid="vl-remove">
                              {t("vl.remove")}
                            </button>
                          </span>
                        )}
                        {mine === "edit" ? (
                          <LoginForm bot={botName} row={r} rows={rows} busy={busy} end={end(at)} filled={filled} draft={draft} onDraft={setDraft} onClose={close} onSave={(x) => update(r, x)} />
                        ) : (
                          say(at)
                        )}
                        {mine === "remove" && (
                          <div className="acc-confirm" role="alertdialog" aria-label={t("vl.remove")} data-testid="vl-confirm">
                            <span>{t("vl.removeAsk", { site: r.host, user: r.identifier, bot: botName })}</span>
                            <button type="button" className="st-btn danger" {...off(busy)} onClick={() => remove(r, i)} data-testid="vl-remove-yes">
                              {t("vl.remove")}
                            </button>
                            <button type="button" className="st-btn" {...off(busy)} onClick={() => !busy && close()} autoFocus>
                              {t("page.cancel")}
                            </button>
                          </div>
                        )}
                      </div>
                    </Fragment>
                  );
                })}
                {said?.at.startsWith("gone:") && Number(said.at.slice(5)) >= rows.length && say(said.at)}
                {!rows.length && <p className="svc-none" data-testid="vl-none">{t("vl.none", { bot: botName })}</p>}
              </div>
              {!blocked &&
                (open?.on === "add" ? (
                  <LoginForm bot={botName} rows={rows} busy={busy} end={end("add")} filled={filled} draft={draft} onDraft={setDraft} onClose={close} onSave={add} />
                ) : (
                  <div className="vl-acts vl-add">
                    <button type="button" className="st-btn" {...off(busy)} onClick={() => show({ on: "add" })} data-testid="vl-add">
                      {t("vl.add")}
                    </button>
                    {say("add")}
                  </div>
                ))}
              {data.others > 0 && <p className="st-note">{t("vl.others", { n: data.others, bot: botName })}</p>}
            </>
          )}
          <p className="st-note" data-testid="vl-about">{t("vl.about", { bot: botName })}</p>
          <h3 className="st-gh">{t("cn.g.managers")}</h3>
          <div className="st-grp">
            {data.managers.map((m) => {
              const at: Place = `m:${m.id}`;
              const unlocking = open?.on === "unlock" && open.id === m.id;
              // one button for both, so the focus stays on it when the state turns
              // a manager with a saved access key stays open: only the list tells whether Lock closed it
              const locked = (got: LoginsAnswer | null) => {
                const open = got?.managers.find((x) => x.id === m.id)?.unlocked;
                return { bad: !got || !!open, text: t(!got ? "vl.m.lockSent" : open ? "vl.m.kept" : "vl.m.didLock", { name: m.name, bot: botName }) };
              };
              const lock = () => (m.unlocked ? leave(() => manager(m, () => s.vault("managers.lock", { bot, name: m.id }), "vl.m.didLock", { after: locked })) : !unlocking && show({ on: "unlock", id: m.id }));
              return (
                <div key={m.id} className="vl-row" data-testid="vl-manager" data-manager={m.id}>
                  <span className="svc-name">
                    <b>{m.name}</b>
                    <span>{t(managerText(m), { cmd: PROGRAM[m.id] ?? m.id, name: m.name, n: m.items ?? 0, bot: botName })}</span>
                    {m.installed && m.enabled && m.unlocked && <span>{t("vl.m.until", { bot: botName })}</span>}
                  </span>
                  {m.installed && !blocked && (
                    <span className="vl-acts">
                      {m.enabled && (
                        <button type="button" className="st-btn" {...off(busy)} aria-label={m.unlocked ? `${t("vl.m.lock")}: ${m.name}` : t("secure.unlock", { name: m.name })} onClick={lock} data-testid={m.unlocked ? "vl-lock" : "vl-unlock"}>
                          {t(m.unlocked ? "vl.m.lock" : "secure.goUnlock")}
                        </button>
                      )}
                      <button
                        type="button"
                        role="switch"
                        aria-checked={m.enabled}
                        aria-label={t("vl.m.use", { bot: botName, name: m.name })}
                        className="acc-switch"
                        {...off(busy)}
                        onClick={() => leave(() => manager(m, () => s.vault("managers.set", { bot, name: m.id, enabled: !m.enabled }), m.enabled ? "vl.m.didOff" : "vl.m.didOn", { reread: true, refused: t("vl.e.set") }))}
                        data-testid="vl-manager-on"
                      >
                        <span />
                      </button>
                    </span>
                  )}
                  {unlocking ? (
                    <UnlockForm
                      bot={botName}
                      m={m}
                      busy={busy}
                      end={end(at)}
                      filled={filled}
                      onClose={close}
                      onUnlock={(password) =>
                        manager(m, () => s.vault("managers.unlock", { bot, name: m.id, password }), "vl.m.didUnlock", { cleared: t("vl.e.clearedOne"), refused: t("vl.e.unlock", { name: m.name }) })
                      }
                    />
                  ) : (
                    say(at)
                  )}
                </div>
              );
            })}
            {!data.managers.length && <p className="svc-none">{t("cn.why.unsupported")}</p>}
          </div>
        </>
      )}
      {blocked !== "vl.phone" && <RecentUse key={bot} bot={bot} botName={botName} rows={data && !data.needs_browser ? data.rows : null} />}
    </div>
  );
}
