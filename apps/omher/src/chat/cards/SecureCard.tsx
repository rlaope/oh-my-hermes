// Hermes' secure prompts (docs/OMHER-BOUNDARY.md rule 121): a login, a one-time code, a manager's master password, a
// skill's key, the sudo password. What the person types stays in the input until they hand it over: it is read once,
// the input is emptied, and it goes to the bridge in that one call. Component state knows only whether the fields hold
// something. Nothing sends it again; when it did not get through, the person types it again.
import "./secure.css";
import { useEffect, useRef, useState, type FocusEvent, type KeyboardEvent } from "react";
import type { SecureKind } from "../../lib/protocol";
import { phonePage, serverLabel, useServerMode } from "../../app/remote";
import { askOpen, secureTitle, useStore, type SecureAnswer, type SecureFail, type SecureItem } from "../../state/store";
import { composing } from "../../lib/ime";
import { t, type Key } from "../../i18n";
import { useAskGate } from "./askGate";
import { EXPIRED_LABEL, Line, useFocusRequest } from "./cardParts";
import { written } from "./written";

const TEXT: Record<SecureKind, { fields: Key[]; go: Key; about: Key }> = {
  "vault.save_login": { fields: ["secure.user", "secure.password"], go: "secure.goLogin", about: "secure.aboutLogin" },
  "vault.code": { fields: ["secure.codeField"], go: "secure.goCode", about: "secure.aboutCode" },
  "vault.unlock_prompt": { fields: ["secure.master"], go: "secure.goUnlock", about: "secure.aboutUnlock" },
  secret: { fields: ["secure.key"], go: "secure.goSecret", about: "secure.aboutSecret" },
  sudo: { fields: ["secure.sudoField"], go: "secure.goSudo", about: "secure.aboutSudo" },
};
const FAIL: Record<SecureFail, Key> = {
  notSent: "secure.errNotSent", refused: "secure.errRefused", late: "secure.errLate", lost: "secure.errLost",
};
const DONE: Record<NonNullable<SecureItem["outcome"]>, { icon: string; text: Key }> = {
  taken: { icon: "✓", text: "secure.taken" },
  declined: { icon: "✕", text: "secure.declined" },
  unconfirmed: { icon: "–", text: "secure.unconfirmed" },
};

/** Why a card closed without an answer from here. One that ran out says what to do next. */
const closed = (why: SecureItem["expired"]): Key => (why === "timeout" ? "secure.timedOut" : EXPIRED_LABEL[why ?? "cancelled"]);

// A password manager would file a site's login under omher's own address. `one-time-code` is the one autocomplete value
// browsers never offer to save; the rest is what 1Password, LastPass, Bitwarden and Dashlane read to stay away.
export const KEEP_OUT = {
  autoCapitalize: "off", autoCorrect: "off", spellCheck: false,
  "data-1p-ignore": "true", "data-lpignore": "true", "data-bwignore": "true", "data-form-type": "other",
} as const;

/** This computer, or the one Hermes runs on: nobody else is on the way. A name that only starts like it is another host. */
export const loopback = (host: string) => /^(?:localhost|127(?:\.\d{1,3}){3}|\[::1\])(?::\d+)?$/.test(host);

/** Open cards that went off the screen with something typed (another chat, a scroll away): they say so when they are back. */
const cleared = new Set<string>();

/** Whole seconds Hermes still waits, for the eye only: the card closes when the bridge says so, since this page's clock can
 *  jump (sleep, a corrected time). Undefined when the bridge does not know. */
function useLeft(until: number | undefined, open: boolean): number | undefined {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    if (until === undefined || !open) return;
    setNow(Date.now());
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [until, open]);
  return until === undefined ? undefined : Math.max(0, Math.ceil((until - now) / 1000));
}

const clock = (s: number) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;

export function SecureCard({ bot, item }: { bot: string; item: SecureItem }) {
  const s = useStore();
  const server = useServerMode();
  const { ask } = item;
  const text = TEXT[ask.kind];
  const open = askOpen([], item);
  const busy = !!item.sending;
  const left = useLeft(item.until, open);
  const elsewhere = ask.computer_only && phonePage() ? "secure.phone" : globalThis.isSecureContext ? null : "secure.insecure";
  const [filled, setFilled] = useState(false);
  const [err, setErr] = useState<Key | null>(() => (cleared.has(item.id) ? "secure.cleared" : null));
  const [shown, setShown] = useState(false);
  // the card holds the keyboard: it stays (empty, read-only) when it ends then, or the rest of a password being typed
  // would land in the next field that takes the focus
  const [inside, setInside] = useState(false);
  const card = useRef<HTMLDivElement>(null);
  const line = useRef<HTMLDivElement>(null);
  const first = useRef<HTMLInputElement>(null);
  const second = useRef<HTMLInputElement>(null);
  const typed = useRef(false);
  const gate = useAskGate({ id: item.id, command: written(ask.command ?? ""), also: [ask.words, ask.name], open: open && !busy });
  useFocusRequest(bot, item.id, elsewhere ? card : first, open);

  const empty = () => {
    for (const el of [first.current, second.current]) if (el) el.value = "";
    typed.current = false;
    setFilled(false);
    setShown(false);
  };
  useEffect(() => {
    cleared.delete(item.id);
    return () => {
      if (typed.current) cleared.add(item.id);
    };
  }, [item.id]);
  useEffect(() => {
    if (!shown) return;
    // another app in front: WebKit then sends the field `blur` but no `focusout`, which React's onBlur needs
    const hide = () => setShown(false);
    const away = () => document.hidden && hide(); // a phone's page can go to the background with no blur
    window.addEventListener("blur", hide);
    document.addEventListener("visibilitychange", away);
    return () => {
      window.removeEventListener("blur", hide);
      document.removeEventListener("visibilitychange", away);
    };
  }, [shown]);
  const ended = !open && !busy;
  const locked = !open || busy;
  useEffect(() => {
    if (!ended) return;
    if (typed.current) setErr("secure.cleared"); // read when the bridge raises it again, after a dropped link
    empty();
    // a button that had the focus is disabled now, which would drop it to the page
    if (inside && !(document.activeElement instanceof HTMLInputElement)) card.current?.focus({ preventScroll: true });
  }, [ended]);
  const folded = ended && (!inside || !!item.outcome);
  useEffect(() => {
    if (folded && inside) line.current?.focus({ preventScroll: true });
  }, [folded, inside]);

  const title = secureTitle(ask);
  if (folded) {
    const done = item.outcome ? DONE[item.outcome] : { icon: "–", text: closed(item.expired) };
    return (
      <div ref={line} tabIndex={-1} role="status" className="secure-done" onBlur={() => setInside(false)}>
        <Line icon={done.icon} text={t(done.text)} detail={title} testid="card-line" />
      </div>
    );
  }

  const hand = async (answer: SecureAnswer) => {
    setErr(null);
    // the button that was pressed is disabled while it is sent, which would drop the focus to the page
    if (!(document.activeElement instanceof HTMLInputElement)) card.current?.focus({ preventScroll: true });
    const why = await s.respondSecure(item.request_id, answer, bot);
    if (why) setErr(FAIL[why]);
  };
  const enter = () => {
    const a = first.current?.value ?? "";
    const b = second.current?.value ?? "";
    if (locked || gate.held || !a.trim() || (text.fields.length > 1 && !b.trim())) return;
    empty();
    void hand(ask.kind === "vault.save_login" ? { identifier: a, password: b } : { value: a });
  };
  const key = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key !== "Enter") return;
    e.preventDefault();
    if (composing(e)) return;
    if (e.currentTarget === first.current && second.current && !second.current.value) second.current.focus();
    else enter();
  };
  const leave = (e: FocusEvent) => {
    // the whole window losing the focus is not the person leaving the card
    if (!e.currentTarget.contains(e.relatedTarget) && document.hasFocus()) setInside(false);
  };
  const who = s.bots.find((b) => b.name === bot.split(":")[0])?.display_name ?? bot;
  const id = `secure-${item.request_id}`;
  const plainHttp = ask.origin?.startsWith("http://") && !loopback(ask.host ?? "");

  return (
    <div
      ref={card}
      tabIndex={-1}
      className="card card-secure"
      data-testid="card-secure"
      data-kind={ask.kind}
      role="group"
      aria-labelledby={`${id}-title`}
      aria-describedby={`${id}-about`}
      onFocus={() => setInside(true)}
      onBlur={leave}
    >
      <div className="secure-head">
        <div className="card-title" id={`${id}-title`}>{title}</div>
        {!!left && open && (
          <span className="secure-left" role="timer" aria-label={t("secure.left", { time: clock(left) })} data-testid="secure-left">
            {clock(left)}
          </span>
        )}
      </div>
      {ask.host && (
        <div className="secure-site" data-testid="secure-site">
          <span className="secure-addr" dir="ltr">{ask.origin ?? ask.host}</span>
          {ask.reads_as && <span className="secure-warn" data-testid="secure-reads">{t("secure.readsAs", { name: ask.reads_as })}</span>}
          {plainHttp && <span className="secure-warn">{t("secure.http")}</span>}
        </div>
      )}
      {server.mode === "remote" && <div className="secure-note" data-testid="secure-server">{t("secure.on", { server: serverLabel(server) })}</div>}
      {ask.command !== undefined && (
        <div className="card-shell">
          <span aria-hidden="true">$</span>
          <pre className="card-cmd">{gate.shown}</pre>
        </div>
      )}
      {ask.words && (
        <figure className="secure-words" data-testid="secure-words">
          <figcaption>{ask.skill ? t("secure.skillSays", { skill: ask.skill }) : t("secure.botSays", { bot: who })}</figcaption>
          <blockquote>{ask.words}</blockquote>
        </figure>
      )}
      {gate.notes}
      {elsewhere ? (
        <div className="secure-note strong" data-testid="secure-elsewhere">{t(elsewhere)}</div>
      ) : (
        <div className="secure-fields">
          {text.fields.map((label, i) => {
            const plain = label === "secure.user" || label === "secure.codeField";
            const eye = label === "secure.password";
            return (
              <div
                key={label}
                className="secure-field"
                onBlur={eye ? (e) => !e.currentTarget.contains(e.relatedTarget) && setShown(false) : undefined}
              >
                <label htmlFor={`${id}-${i}`}>{t(label, { name: ask.name ?? "" })}</label>
                <span className="secure-in">
                  <input
                    ref={i === 0 ? first : second}
                    id={`${id}-${i}`}
                    className="card-in"
                    type={plain || (eye && shown) ? "text" : "password"}
                    autoComplete={label === "secure.user" ? "off" : "one-time-code"}
                    inputMode={label === "secure.codeField" ? "numeric" : undefined}
                    maxLength={4096}
                    readOnly={locked}
                    aria-invalid={err === "secure.errRefused" || undefined}
                    onInput={() => {
                      const [a, b] = [first.current?.value ?? "", second.current?.value ?? ""];
                      typed.current = !!(a || b);
                      setFilled(!!a.trim() && (text.fields.length < 2 || !!b.trim()));
                      // someone may have typed on through a dropped link: what is here now can be the rest of a password
                      if (err === "secure.cleared" && !typed.current) setErr(null);
                    }}
                    onKeyDown={key}
                    {...KEEP_OUT}
                  />
                  {eye && (
                    <button
                      type="button"
                      className="secure-eye"
                      disabled={locked}
                      aria-label={t(shown ? "secure.hidePw" : "secure.showPw")}
                      onMouseDown={(e) => e.preventDefault()} // the field keeps the focus: leaving it hides the password
                      onClick={(e) => {
                        setShown(!shown);
                        if (!e.currentTarget.parentElement!.contains(document.activeElement)) second.current?.focus();
                      }}
                      data-testid="secure-eye"
                    >
                      {t(shown ? "secure.hide" : "secure.show")}
                    </button>
                  )}
                </span>
              </div>
            );
          })}
        </div>
      )}
      <div className="secure-note" id={`${id}-about`}>
        {t(text.about, { bot: who, name: ask.name ?? ask.env_var ?? "" })}
        {ask.kind === "vault.save_login" && <> {t("secure.aboutSite")}</>}
      </div>
      <div className="card-acts ask-row" ref={gate.row} data-missed={gate.off}>
        {gate.moved}
        {!elsewhere && (
          <button
            type="button"
            className="card-btn primary"
            disabled={locked || !filled || gate.held}
            aria-disabled={gate.fresh || undefined}
            onClick={(e) => gate.takes(e) && enter()}
            data-testid="secure-enter"
          >
            {busy ? t("secure.sending") : t(text.go)}
          </button>
        )}
        {elsewhere !== "secure.phone" && (
          <button
            type="button"
            className="card-btn soft"
            disabled={locked}
            aria-disabled={gate.fresh || undefined}
            onClick={(e) => {
              if (!gate.takes(e)) return;
              empty();
              void hand({ decline: true });
            }}
            data-testid="secure-decline"
          >
            {t("secure.decline")}
          </button>
        )}
      </div>
      <div className="card-err" role="alert" data-testid="secure-err">
        {ended ? t(closed(item.expired)) : err && t(err)}
      </div>
    </div>
  );
}
