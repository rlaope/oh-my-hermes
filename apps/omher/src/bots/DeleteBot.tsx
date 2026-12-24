// Delete bot (BOUNDARY rule 76): a dialog that first shows what goes, read-only (its sessions, skills and scheduled
// jobs from `bots.info`, the messengers rule 43's read shows connected, its folder), then a field where the person types
// the bot's profile name; Delete stays off until it matches exactly. Delete sends `bots.delete` with that name, and the
// bridge runs Hermes' own `hermes -p default profile delete -y <name>`; omher deletes no file itself. Not offered for
// `default`, for a bot on another computer and on a server; refused while omher runs a turn for the bot, and by the
// bridge while the bot's own gateway runs. Afterwards omher forgets what it kept of the bot (remove.ts).
import { useEffect, useRef, useState, type RefObject } from "react";
import { createPortal } from "react-dom";
import type { Bot, BotInfo } from "../lib/protocol";
import { getStore, useStore } from "../state/store";
import { t, tx } from "../i18n";
import { Spinner } from "../ui";
import { isTopDialog } from "../lib/topDialog";
import { useReturnFocus } from "../lib/returnFocus";
import { useServerMode } from "../app/remote";
import { botRead, platformName } from "../platforms/platforms";
import { withBridge } from "../addbot/bots";
import { confirmMatches, deleteBlock, type DeleteBlock } from "./spec";
import { afterDelete } from "./remove";
import "./bots.css";

const FOCUSABLE = "button:not([disabled]), input:not([disabled]), [tabindex]:not([tabindex='-1'])";

/** Hermes' own command, as the dialog shows it (the bridge builds the argv itself). */
export const deleteCmd = (bot: string) => `hermes -p default profile delete -y ${bot}`;

/** Why Delete is not offered at all here (null: it is): `working` still opens the dialog, which says why it waits. */
export function useDeleteBlock(bot: Bot): DeleteBlock | null {
  const s = useStore();
  const server = useServerMode().mode === "remote";
  const working = bot.running || !!s.chats[bot.name]?.turn;
  return deleteBlock(bot, { server, working });
}

/** The folder Hermes keeps the bot in, written with the separator the Hermes home uses. */
export function profileFolder(home: string | undefined, bot: string): string {
  if (!home) return "";
  const sep = home.includes("\\") && !home.includes("/") ? "\\" : "/";
  return `${home.replace(/[\\/]+$/, "")}${sep}profiles${sep}${bot}`;
}

/** The sidebar row beside the bot's: the next one, or the one before the last; Add a bot when it is the only one. */
function rowBeside(bot: string): HTMLElement | null {
  const rows = [...document.querySelectorAll<HTMLElement>("button.bot")];
  const at = rows.findIndex((r) => r.dataset.testid === `bot-${bot}`);
  return rows[at + 1] ?? rows[at - 1] ?? document.querySelector<HTMLElement>(".side-add-bot");
}

/** `opener`: the button that opened it, for a browser that did not focus it on the press. `next`: what takes the
 *  keyboard once the bot is deleted; the sidebar row beside it when not given. */
export function DeleteBotDialog({
  bot,
  onClose,
  opener,
  next,
}: {
  bot: Bot;
  onClose: () => void;
  opener?: RefObject<HTMLElement | null>;
  next?: () => HTMLElement | null;
}) {
  const s = useStore();
  const block = useDeleteBlock(bot);
  const [info, setInfo] = useState<BotInfo | null | undefined>(undefined);
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const box = useRef<HTMLDivElement>(null);
  const field = useRef<HTMLInputElement>(null);
  const close = useRef(onClose);
  close.current = onClose;
  useReturnFocus(box, () => opener?.current ?? null, next ?? (() => rowBeside(bot.name)));

  useEffect(() => {
    let live = true;
    s.botInfo(bot.name).then(
      (r) => live && setInfo(r),
      () => live && setInfo(null),
    );
    // the keyboard starts on the name field, never on Delete
    field.current?.focus();
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bot.name]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.key !== "Escape" && e.key !== "Tab") || !isTopDialog(box.current)) return;
      e.stopImmediatePropagation();
      if (e.key === "Escape") {
        e.preventDefault();
        if (!busy) close.current();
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
  }, [busy]);

  const platforms = (botRead(s.platforms, bot.name).entry?.platforms ?? []).filter((p) => p.status !== "disabled");
  const folder = profileFolder(s.hello?.hermes.home, bot.name);
  const ok = confirmMatches(typed, bot.name) && !block && !busy;

  const count = (n: number | undefined) => (n === undefined ? "—" : n.toLocaleString());
  const go = async () => {
    if (!ok) return;
    setBusy(true);
    setErr("");
    try {
      const r = await withBridge((b) => b.request("bots.delete", { bot: bot.name, confirm: typed }));
      if (r.outcome === "ok") {
        await afterDelete(getStore(), bot.name);
        close.current();
        return;
      }
      setErr([t("del.failed", { name: bot.display_name }), r.line].filter(Boolean).join("\n"));
    } catch (e) {
      const m = typeof e === "object" && e && "message" in e ? String((e as { message: unknown }).message) : String(e);
      setErr(m || t("del.failed", { name: bot.display_name }));
    } finally {
      setBusy(false);
    }
  };

  return createPortal(
    <div className="upd-veil" data-testid="delete-veil" onMouseDown={(e) => e.target === e.currentTarget && !busy && onClose()}>
      <div ref={box} className="upd-dlg del-dlg" role="dialog" aria-modal="true" aria-labelledby="del-dlg-t" data-testid="delete-dialog">
        <h2 id="del-dlg-t" className="upd-dlg-t">
          {t("del.title", { name: bot.display_name })}
        </h2>
        <p className="del-intro" data-testid="delete-intro">
          {info && info.sessions !== undefined && info.skills !== undefined
            ? t("del.intro", { name: bot.display_name, sessions: count(info.sessions), skills: count(info.skills) })
            : t("del.introPlain", { name: bot.display_name })}
        </p>
        {info === undefined ? (
          <div className="del-facts">
            <Spinner size={12} label={t("id.loading")} />
          </div>
        ) : (
          <dl className="del-facts" data-testid="delete-facts">
            <dt>{t("del.sessions")}</dt>
            <dd data-testid="delete-sessions">{count(info?.sessions)}</dd>
            <dt>{t("del.skills")}</dt>
            <dd data-testid="delete-skills">{count(info?.skills)}</dd>
            <dt>{t("del.jobs")}</dt>
            <dd data-testid="delete-jobs">{count(info?.routines)}</dd>
            <dt>{t("del.platforms")}</dt>
            <dd data-testid="delete-platforms">{platforms.length ? platforms.map((p) => platformName(p.platform)).join(", ") : t("del.none")}</dd>
            {folder && (
              <>
                <dt>{t("del.folder")}</dt>
                <dd>
                  <code data-testid="delete-folder">{folder}</code>
                </dd>
              </>
            )}
          </dl>
        )}
        {block === "working" && (
          <p className="del-why" role="status" data-testid="delete-why">
            {t("del.why.working", { name: bot.display_name })}
          </p>
        )}
        <label className="del-type" htmlFor="del-dlg-name">
          {tx("del.typeLabel", { name: <code>{bot.name}</code> })}
        </label>
        <input
          id="del-dlg-name"
          ref={field}
          className="del-input"
          data-testid="delete-name"
          value={typed}
          spellCheck={false}
          autoCapitalize="off"
          autoComplete="off"
          disabled={busy}
          onChange={(e) => setTyped(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.nativeEvent.isComposing) void go();
          }}
        />
        <details className="del-cmd" data-testid="delete-cmd">
          <summary>{t("del.showCmd")}</summary>
          <p>{tx("del.runs", { cmd: <code>{deleteCmd(bot.name)}</code> })}</p>
        </details>
        {err && (
          <p className="del-err" role="alert" data-testid="delete-error">
            {err}
          </p>
        )}
        <div className="upd-dlg-f">
          <button type="button" className="upd-dlg-btn" onClick={onClose} disabled={busy} data-testid="delete-cancel">
            {t("del.cancel")}
          </button>
          <button type="button" className={`upd-dlg-btn del-go${ok ? " armed" : ""}`} onClick={() => void go()} disabled={!ok} data-testid="delete-go">
            {busy ? t("del.deleting") : t("del.go", { name: bot.display_name })}
          </button>
        </div>
      </div>
    </div>,
    document.body,
  );
}
