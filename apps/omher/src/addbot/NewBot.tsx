// Add bot › New bot (BOUNDARY rule 44), one centred dialog: a picture (the built-in faces or an upload), the name, a
// role (one of OMH's bot templates as a chip, or a line of the person's own) and a speech style; nothing is made before
// Create. The bridge runs Hermes' own `hermes -p default profile create <name> --no-alias [--description <role>]` and
// reads back the folder Hermes made; omher writes nothing in the profile but the picture the person picked (rule 9's
// `bots.set_avatar`), and the bridge has OMH turn itself on there (`omh apply --profile <name>`). Then the new bot's main
// chat gets one message (firstMessage): a template's apply line, and the role and style for the bot to write into its
// own SOUL.md with its own tools and approvals. A bot that cannot see the template skill yet (that run failed) waits for
// the person's Apply template, here or on its page. Logins stay shared (Hermes' default; the page never sends
// `--isolated-auth`), and connecting a messenger lives on the bot's page, not here (owner, 2026-11-30).
// "Create and make another" keeps role and style, clears the name and picks the next unused face.
import { useEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import type { BotCreate, BotTemplate, BotTemplates } from "../lib/protocol";
import { getStore, useStore } from "../state/store";
import { t, tx, type Key } from "../i18n";
import { CloseIcon, Spinner } from "../ui";
import { isTopDialog } from "../lib/topDialog";
import { useReturnFocus } from "../lib/returnFocus";
import { faceSrc, POOL, type FaceId } from "../ui/Avatar";
import { squarePicture } from "../settings/BotIdentity";
import { addToList, withBridge } from "./bots";
import {
  applyMessage,
  checkLine,
  checkName,
  createParams,
  firstMessage,
  LINE_MAX,
  normalizeName,
  oneLine,
  roleMessage,
  skillSyncCmd,
  STYLES,
  type NameCheck,
  type Style,
} from "./templates";
import { applyTemplate, hasApplySkill, sendOnce, setPendingTemplate } from "./pending";
import { defaultFace, facePicture, facesInUse, nextFace } from "./faces";
import { addPendingStep, type PendingStep } from "../bots/spec";

const CREATE_CMD = "hermes profile create";
/** OMH's own update, for an OMH too old to give templates at all. */
const UPDATE_CMD = "omh update";
/** Hermes' own listing, for the person to check an unconfirmed create (omher never runs it). */
const LIST_CMD = "hermes profile list";
/** Hermes' own command for the `<name>` wrapper `--no-alias` left out (hermes_cli/subcommands/profile.py `alias`). */
const aliasCmd = (bot: string) => `hermes profile alias ${bot}`;

type Step =
  | { kind: "form"; line?: string; made?: string }
  | { kind: "creating" }
  | { kind: "done"; bot: string; applied: boolean; sent?: boolean; notes: string[]; held?: boolean; picture?: string; omhOff?: boolean }
  | { kind: "unconfirmed"; line: string }
  | { kind: "waiting"; bot: string; template: string; again?: boolean };

const NAME_LINE: Record<Exclude<NameCheck, "ok" | "empty">, Key> = {
  rule: "ab.nameRule",
  reserved: "ab.nameReserved",
  omh: "ab.nameOmh",
  taken: "ab.nameTaken",
};

const STYLE_KEY: Record<Style, Key> = { polite: "nb.style.polite", casual: "nb.style.casual", english: "nb.style.english", own: "nb.style.own" };

/** The words for a create that did not finish, in the UI language; only Hermes' own output (`line` of reason
 *  `hermes`, `said`) is shown as Hermes wrote it. */
export function createLine(r: BotCreate, name: string): string {
  if (r.outcome === "unconfirmed") {
    const said = r.said ? `\n${r.said}` : "";
    if (r.reason === "left") return t("ab.unconfirmedLeft", { name, what: (r.leftovers ?? []).join(", ") }) + said;
    return t("ab.unconfirmedRunning", { name }) + said;
  }
  if (r.reason === "no_hermes") return t("ab.noHermes");
  if (r.reason === "hermes" && r.line) return r.line;
  if (r.reason === "exit") return t("ab.exitCode", { code: String(r.code ?? "") });
  return t("ab.createFailed");
}

/** A bridge refusal of `bots.create` by its stable code; anything else keeps the bridge's own message. */
export function refusalLine(e: { code?: string; message?: string }, name: string): string {
  if (e.code === "exists") return t("ab.nameOnDisk", { name });
  if (e.code === "busy") return t("ab.createBusy");
  if (e.code === "bad_request") {
    // the bridge refuses a name with this one code for each of Hermes' rules: say which one it broke
    const check = checkName(name, []);
    return t(check === "reserved" || check === "omh" ? NAME_LINE[check] : "ab.nameRule", { name });
  }
  return e.message || t("ab.createFailed");
}

const FOCUSABLE = "button:not([disabled]), input:not([disabled]), [tabindex]:not([tabindex='-1'])";

/** The sidebar `+`: New bot as a centred dialog over a dimmed app (the update dialog's veil), never inside the sidebar
 *  popover. Esc and a click on the veil close it; Tab stays inside it. Its footer links to the two other ways of adding
 *  a bot: one already on this computer, and one over SSH. */
export function NewBotDialog({ onClose, onHere, onSsh }: { onClose: () => void; onHere?: () => void; onSsh?: () => void }) {
  const box = useRef<HTMLDivElement>(null);
  const close = useRef(onClose);
  close.current = onClose;
  useReturnFocus(box, () => document.querySelector<HTMLElement>(".side-add-bot"));
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.key !== "Escape" && e.key !== "Tab") || !isTopDialog(box.current)) return;
      e.stopImmediatePropagation();
      if (e.key === "Escape") {
        e.preventDefault();
        close.current();
        return;
      }
      const els = [...(box.current?.querySelectorAll<HTMLElement>(FOCUSABLE) ?? [])];
      if (!els.length) return;
      const at = document.activeElement;
      if (e.shiftKey && at === els[0]) {
        e.preventDefault();
        els[els.length - 1]!.focus();
      } else if (!e.shiftKey && at === els[els.length - 1]) {
        e.preventDefault();
        els[0]!.focus();
      }
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, []);
  const links = (
    <span className="nb-links">
      {onHere && (
        <button type="button" className="bp-link" data-testid="addbot-tab-here" onClick={onHere}>
          {t("ab.tabHere")}
        </button>
      )}
      {onSsh && (
        <button type="button" className="bp-link" data-testid="addbot-ssh" title={t("ab.sshSub")} onClick={onSsh}>
          {t("ab.ssh")}
        </button>
      )}
    </span>
  );
  return createPortal(
    <div className="upd-veil nb-veil" data-testid="addbot-veil" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div ref={box} className="upd-dlg nb-dlg" role="dialog" aria-modal="true" aria-labelledby="nb-dlg-t" data-testid="addbot">
        <div className="nb-head">
          <h2 id="nb-dlg-t" className="upd-dlg-t">
            {t("ab.new")}
          </h2>
          <button type="button" className="nb-x" aria-label={t("ab.close")} title={t("ab.close")} data-testid="addbot-x" onClick={onClose}>
            <CloseIcon />
          </button>
        </div>
        <NewBot onDone={onClose} links={links} />
      </div>
    </div>,
    document.body,
  );
}

export function NewBot({ onDone, links }: { onDone: () => void; links?: ReactNode }) {
  const s = useStore();
  const [list, setList] = useState<BotTemplates | null>(null);
  const [pick, setPick] = useState<string>("");
  const [role, setRole] = useState("");
  const [style, setStyle] = useState<Style | null>(null);
  const [ownStyle, setOwnStyle] = useState("");
  const [raw, setRaw] = useState("");
  // the face the person picked (null: whatever the name gets), or their own picture as a data URL
  const [face, setFace] = useState<FaceId | null>(null);
  const [upload, setUpload] = useState<string | null>(null);
  const [picErr, setPicErr] = useState("");
  const [step, setStep] = useState<Step>({ kind: "form" });
  // one create and one apply at a time: a double click or two Enters in one tick start nothing twice
  const creating = useRef(false);
  const [applying, setApplying] = useState(false);
  const applyingRef = useRef(false);
  const file = useRef<HTMLInputElement>(null);
  const nameField = useRef<HTMLInputElement>(null);

  useEffect(() => {
    let live = true;
    withBridge((b) => b.request("bots.templates", {}))
      .then((r) => live && setList(r))
      .catch(() => live && setList({ omh: "unavailable", templates: [] }));
    return () => {
      live = false;
    };
  }, []);

  const name = normalizeName(raw);
  const local = s.bots.filter((b) => !b.host).map((b) => b.name);
  const check = checkName(name, local);
  const busy = step.kind === "creating";
  const roleLine = oneLine(role);
  const roleCheck = checkLine(roleLine);
  const roleBad = roleCheck === "long" || roleCheck === "dash";
  const ownBad = style === "own" && [...oneLine(ownStyle)].length > LINE_MAX;
  // the face Create keeps when the person picked none: the one the name gets
  const auto = defaultFace(check === "ok" ? name : "", facesInUse(local));
  const shown = face ?? auto;
  const ready = check === "ok" && !roleBad && !ownBad && !busy;

  const create = async (again: boolean) => {
    if (!ready || creating.current) return;
    creating.current = true;
    const template = pick;
    const text = roleMessage(roleLine, style, ownStyle);
    const chosen = upload ?? (face && face !== auto ? face : null);
    setStep({ kind: "creating" });
    try {
      const r = await withBridge((b) => b.request("bots.create", createParams(name, roleLine)));
      if (r.outcome === "unconfirmed") {
        // Hermes did not say it finished: nothing is listed, applied or sent; the person checks with Hermes
        setStep({ kind: "unconfirmed", line: createLine(r, name) });
        return;
      }
      if (r.outcome !== "ok" || !r.bot) {
        setStep({ kind: "form", line: createLine(r, name) });
        return;
      }
      const bot = r.bot;
      const notes = r.notes ?? [];
      // the picture first, so the new row shows it; a failed write leaves the face the name gets (said below)
      let picture: string | undefined;
      if (chosen) {
        try {
          await getStore().actions.setAvatar(bot, chosen === upload ? upload : await facePicture(chosen as FaceId));
        } catch {
          picture = t("nb.pictureFailed");
          // a built-in face waits on the bot's page (Retry); an uploaded picture is not kept anywhere
          if (chosen !== upload) addPendingStep(bot, { id: "picture", face: chosen as FaceId });
        }
      }
      // the role and style message, kept for the bot's page when it does not go out below
      const message: PendingStep = { id: "message", role: roleLine, style, own: oneLine(ownStyle) };
      if (template && r.incomplete) {
        // Hermes made it but a setup step failed (its words below): the template waits on the bot's page
        setPendingTemplate(bot, template);
        if (text) addPendingStep(bot, message);
        await addToList(getStore(), bot, { open: !again });
        setStep({ kind: "done", bot, applied: false, notes, held: true, picture, omhOff: r.omh_off });
        return;
      }
      const skill = !!template && (await hasApplySkill(bot).catch(() => false));
      await addToList(getStore(), bot, { open: !again && (!template || skill) });
      // exactly one first message: the apply line with the role and style after it, or the role and style alone (a
      // template the bot cannot see yet waits for Apply template, which sends its line by itself later)
      let sent = false;
      if (template && skill) sent = await applyTemplate(bot, template, text);
      else {
        if (template) setPendingTemplate(bot, template);
        if (text) sent = await sendOnce(bot, text);
      }
      if (text && !sent) addPendingStep(bot, message);
      const applied = skill && sent;
      if (template && !applied && !again) {
        setStep({ kind: "waiting", bot, template });
        return;
      }
      if (again && !r.omh_off && !r.incomplete) return reset(bot); // a warning about this bot shows before the next one
      setStep({ kind: "done", bot, applied, sent, notes, picture, omhOff: r.omh_off });
    } catch (e) {
      setStep({ kind: "form", line: refusalLine((e ?? {}) as { code?: string; message?: string }, name) });
    } finally {
      creating.current = false;
    }
  };

  /** "Create and make another": the bot is made; role and style stay, the name clears and the next unused face is
   *  picked. */
  const reset = (made: string) => {
    const used = [...facesInUse(getStore().getState().bots.filter((b) => !b.host).map((b) => b.name))];
    setFace(nextFace(used, shown));
    setUpload(null);
    setRaw("");
    setStep({ kind: "form", made });
  };
  // after "Create and make another", the name field takes the keyboard once it is enabled again
  const made = step.kind === "form" ? step.made : undefined;
  useEffect(() => {
    if (made) nameField.current?.focus();
  }, [made]);

  const applyNow = async (bot: string, template: string) => {
    if (applyingRef.current) return;
    applyingRef.current = true;
    setApplying(true);
    try {
      if (await applyTemplate(bot, template)) onDone();
      else setStep({ kind: "waiting", bot, template, again: true });
    } finally {
      applyingRef.current = false;
      setApplying(false);
    }
  };

  const onFile = async (f: File | undefined) => {
    if (!f) return;
    setPicErr("");
    try {
      setUpload(await squarePicture(f));
      setFace(null);
    } catch (e) {
      setPicErr(e instanceof Error ? e.message : String(e));
    }
  };

  const alias = (bot: string) => (
    <div className="ab-hint" data-testid="addbot-alias">
      {tx("ab.alias", { cmd: <code>{aliasCmd(bot)}</code> })}
    </div>
  );

  if (step.kind === "unconfirmed") {
    return (
      <div className="ab-new" data-testid="addbot-unconfirmed">
        <div className="ab-h">{t("ab.new")}</div>
        <div className="ab-err">{step.line}</div>
        <div className="ab-hint">{tx("ab.checkList", { cmd: <code>{LIST_CMD}</code> })}</div>
        <div className="ab-actions">
          <button type="button" className="ab-btn ab-primary" data-testid="addbot-close" onClick={onDone}>
            {t("ab.close")}
          </button>
        </div>
      </div>
    );
  }

  if (step.kind === "done") {
    return (
      <div className="ab-new" data-testid="addbot-done">
        <div className="ab-h">{t("ab.new")}</div>
        <div className="ab-line">
          {t(step.held ? "ab.held" : step.applied ? "ab.createdApplied" : step.sent ? "nb.createdSent" : "ab.created", { name: step.bot })}
        </div>
        {step.notes.length > 0 && (
          <div className="ab-err" data-testid="addbot-notes">
            {step.notes.join("\n")}
          </div>
        )}
        {step.picture && <div className="ab-err">{step.picture}</div>}
        {step.omhOff && <div className="ab-err">{tx("ab.stillNoSkill", { name: step.bot, cmd: <code>{skillSyncCmd(step.bot)}</code> })}</div>}
        <div className="ab-hint" data-testid="addbot-reply-note">
          {t("nb.connectLater")}
        </div>
        {alias(step.bot)}
        <div className="ab-actions">
          <button type="button" className="ab-btn ab-primary" data-testid="addbot-close" onClick={onDone}>
            {t("ab.close")}
          </button>
        </div>
      </div>
    );
  }

  if (step.kind === "waiting") {
    const { bot, template } = step;
    return (
      <div className="ab-new" data-testid="addbot-waiting">
        <div className="ab-h">{t("ab.new")}</div>
        <div className="ab-line">
          {tx(step.again ? "ab.stillNoSkill" : "ab.needOmh", { name: bot, cmd: <code>{skillSyncCmd(bot)}</code> })}
        </div>
        <div className="ab-hint">{t("ab.later")}</div>
        <div className="ab-hint">{tx("ab.orSend", { msg: <code>{applyMessage(template)}</code> })}</div>
        {alias(bot)}
        <div className="ab-actions">
          <button type="button" className="ab-btn" onClick={() => void (getStore().actions.selectBot(bot), onDone())}>
            {t("ab.openChat")}
          </button>
          <button
            type="button"
            className="ab-btn ab-primary"
            data-testid="addbot-apply"
            disabled={applying}
            onClick={() => void applyNow(bot, template)}
          >
            {t("ab.apply")}
          </button>
        </div>
      </div>
    );
  }

  const templates: BotTemplate[] = list?.omh === "ok" ? list.templates : [];
  const chip = (on: boolean) => `nb-chip${on ? " on" : ""}`;
  return (
    <div className="ab-new nb" data-testid="addbot-new">
      <div className="nb-body">
        <div className="nb-pic">
          <div className="nb-sec">{t("nb.picture")}</div>
          <div className="nb-big" aria-hidden="true">
            {upload ? <img src={upload} alt="" className="nb-own" /> : <img src={faceSrc(shown)} alt="" draggable={false} />}
          </div>
          <div className="nb-faces" role="radiogroup" aria-label={t("nb.picture")} data-testid="addbot-faces">
            {POOL.map((f) => (
              <button
                key={f}
                type="button"
                role="radio"
                aria-checked={!upload && shown === f}
                aria-label={t("nb.face", { n: POOL.indexOf(f) + 1 })}
                className={`nb-face${!upload && shown === f ? " on" : ""}`}
                data-testid={`addbot-face-${f}`}
                disabled={busy}
                onClick={() => (setFace(f), setUpload(null))}
              >
                <img src={faceSrc(f)} alt="" width={28} height={28} draggable={false} />
              </button>
            ))}
            <button
              type="button"
              role="radio"
              aria-checked={!!upload}
              className={`nb-face nb-up${upload ? " on" : ""}`}
              data-testid="addbot-upload"
              aria-label={t("nb.upload")}
              title={t("nb.upload")}
              disabled={busy}
              onClick={() => file.current?.click()}
            >
              {upload ? <img src={upload} alt="" width={28} height={28} className="nb-own" /> : <ImagePlus />}
            </button>
            <input ref={file} type="file" accept="image/png,image/jpeg,image/webp" hidden onChange={(e) => void onFile(e.target.files?.[0])} />
          </div>
          {picErr && <div className="ab-err">{picErr}</div>}
        </div>

        <div className="nb-fields">
          {step.kind === "form" && step.made && (
            <div className="ab-line nb-made" data-testid="addbot-made" role="status">
              {t("nb.made", { name: step.made })}
            </div>
          )}
          <label className="nb-sec" htmlFor="addbot-name">
            {t("ab.name")}
          </label>
          <input
            id="addbot-name"
            ref={nameField}
            className="ab-input nb-name"
            data-testid="addbot-name"
            value={raw}
            placeholder={t("ab.namePh")}
            spellCheck={false}
            autoCapitalize="off"
            autoComplete="off"
            autoFocus
            disabled={busy}
            onChange={(e) => setRaw(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.nativeEvent.isComposing) void create(false);
            }}
          />
          {check === "ok" && raw.trim() !== name && (
            <div className="ab-hint" data-testid="addbot-id">
              {tx("nb.idWill", { id: <code>{name}</code> })}
            </div>
          )}
          {check !== "ok" && check !== "empty" && (
            <div className="ab-err" data-testid="addbot-name-error">
              {t(NAME_LINE[check], { name })}
            </div>
          )}

          <div className="nb-sec">{t("nb.role")}</div>
          <div className="nb-chips" role="radiogroup" aria-label={t("nb.role")} data-testid="addbot-gallery">
            <button type="button" role="radio" aria-checked={pick === ""} className={chip(pick === "")} data-testid="addbot-template-none" onClick={() => setPick("")}>
              {t("ab.noTemplate")}
            </button>
            {templates.map((tp) => (
              <button
                key={tp.id}
                type="button"
                role="radio"
                aria-checked={pick === tp.id}
                className={chip(pick === tp.id)}
                data-testid={`addbot-template-${tp.id}`}
                title={tp.summary}
                onClick={() => setPick(tp.id)}
              >
                {tp.title}
              </button>
            ))}
            {!list && (
              <span className="ab-hint" data-testid="addbot-templates-loading">
                <Spinner /> {t("ab.loading")}
              </span>
            )}
          </div>
          {pick && templates.find((tp) => tp.id === pick) && (
            <div className="ab-hint" data-testid="addbot-template-sub">
              {templates.find((tp) => tp.id === pick)!.summary}
              {templates.find((tp) => tp.id === pick)!.schedules.length > 0 &&
                ` ${t("ab.paused", { n: templates.find((tp) => tp.id === pick)!.schedules.length })}`}
            </div>
          )}
          {list && list.omh !== "ok" && (
            <div className="ab-hint" data-testid={`addbot-omh-${list.omh}`}>
              {list.omh === "missing" ? t("ab.omhMissing") : tx("ab.omhUnavailable", { cmd: <code>{UPDATE_CMD}</code> })}
            </div>
          )}
          <input
            className="ab-input nb-line"
            data-testid="addbot-role"
            value={role}
            maxLength={LINE_MAX * 2}
            placeholder={t("nb.rolePh")}
            aria-label={t("nb.role")}
            disabled={busy}
            onChange={(e) => setRole(e.target.value)}
          />
          {roleBad && (
            <div className="ab-err" data-testid="addbot-role-error">
              {t(roleCheck === "dash" ? "nb.roleDash" : "nb.roleLong", { n: LINE_MAX })}
            </div>
          )}

          <div className="nb-sec">{t("nb.style")}</div>
          <div className="nb-chips nb-one-row" role="radiogroup" aria-label={t("nb.style")} data-testid="addbot-styles">
            {STYLES.map((st) => (
              <button
                key={st}
                type="button"
                role="radio"
                aria-checked={style === st}
                className={chip(style === st)}
                data-testid={`addbot-style-${st}`}
                onClick={() => setStyle(style === st ? null : st)}
              >
                {t(STYLE_KEY[st])}
              </button>
            ))}
          </div>
          {style === "own" && (
            <input
              className="ab-input nb-line"
              data-testid="addbot-style-text"
              value={ownStyle}
              maxLength={LINE_MAX * 2}
              placeholder={t("nb.stylePh")}
              aria-label={t("nb.style.own")}
              disabled={busy}
              onChange={(e) => setOwnStyle(e.target.value)}
            />
          )}
          {ownBad && <div className="ab-err">{t("nb.roleLong", { n: LINE_MAX })}</div>}

          {step.kind === "form" && step.line && (
            <div className="ab-err" data-testid="addbot-create-error">
              {step.line}
            </div>
          )}
          <div className="nb-notes">
            <div className="ab-hint" data-testid="addbot-mirror">
              {t("ab.mirror")}
            </div>
            <div className="ab-hint">{tx("nb.createWhat", { cmd: <code>{CREATE_CMD}</code> })}</div>
          </div>
        </div>
      </div>
      <div className="ab-actions nb-foot">
        {links}
        <button type="button" className="ab-btn" data-testid="addbot-create-another" disabled={!ready} onClick={() => void create(true)}>
          {t("nb.createAnother")}
        </button>
        <button type="button" className="ab-btn ab-primary" data-testid="addbot-create" disabled={!ready} onClick={() => void create(false)}>
          {busy ? t("ab.creating", { name }) : t("ab.create")}
        </button>
      </div>
      <span hidden data-testid="addbot-first-preview">{firstMessage(pick, roleLine, style, ownStyle)}</span>
    </div>
  );
}

/** Upload: a picture with a plus, drawn like the app's other line icons. */
function ImagePlus() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M9 2.5H3.5a1 1 0 0 0-1 1v9a1 1 0 0 0 1 1h9a1 1 0 0 0 1-1V7" />
      <path d="m2.8 11.5 3.2-3.2 2.3 2.3 1.6-1.6 3.4 3.4" />
      <circle cx="6" cy="6" r="1" />
      <path d="M12.5 1.5v4M10.5 3.5h4" />
    </svg>
  );
}
