import { useEffect, useRef, useState, type MouseEvent, type ReactNode } from "react";
import type { Bot, PlatformsRead } from "../lib/protocol";
import { RowPlatforms } from "../platforms/PlatformSection";
import { askText, liveLabel, type Ask, type Chat } from "../state/store";
import { Avatar, LiveRing, OmhBookIcon, Ticker, TypingDots } from "../ui";
import { parseOmhRecallStatus } from "../chat/activity/recallStatus";
import { AskLine } from "./Needs";
import { elapsed, shortTime } from "../app/time";
import { liveSpan } from "../lib/runs";
import { doneMark, isStalled, markEnd, quietMinutes, type LastDone } from "../state/workStatus";
import { useNow, useWakeAt } from "../elsewhere/useNow";
import { fileName, splitMedia } from "../chat/parts/mediaLines";
import { listText, t } from "../i18n";
import { THINKING, WORKING } from "../state/store";
import { useRestart } from "./restart";
import { RestartLine } from "./RestartLine";
import { useMates } from "./restart";
import { SshMarker } from "../peers/SshMarker";
import type { RowDrag } from "./useRowDrag";
import { NewThreadIcon } from "../threads/NewThreadIcon";
import { termLinkText } from "../sessions/termShare";
import { DeleteBotDialog, useDeleteBlock } from "../bots/DeleteBot";

/** The newest thing said in a bot's threads: when, and the line. The bot row shows it when it is newer than the main
 *  chat's own last line. A thread with nothing said yet gives nothing: its title is listed right under the bot, so
 *  the bot row keeps its main chat's line (tidy, 2026-11-16). */
export function threadsLatest(rows: { thread: string; title: string; preview?: string; last?: number; started_at: number }[], chatOf: (thread: string) => Chat | undefined): { text: string; ts: number } | null {
  let best: { text: string; ts: number } | null = null;
  for (const r of rows) {
    const items = chatOf(r.thread)?.items ?? [];
    let said: { text: string; ts: number } | null = null;
    for (let i = items.length - 1; i >= 0; i -= 1) {
      const it = items[i];
      if (it.kind === "assistant" || it.kind === "user") {
        said = { text: plain(it.text), ts: it.ts };
        break;
      }
    }
    if (!said?.text) continue;
    const ts = Math.max(r.last ?? 0, said.ts);
    if (!ts || (best && best.ts >= ts)) continue;
    best = { text: said.text, ts };
  }
  return best;
}

/** The live step the activity line shows ("Reading gateway.log", "Running pnpm test"); "Thinking…" until there
 *  is one ("Working…" is only the placeholder of a turn found running on open). */
const liveText = (status: string | undefined) => (status && status !== WORKING ? status : t("row.thinking"));

/** One-line preview: the live step while running, else the last assistant text. */
export function preview(bot: Bot, chat: Chat | undefined): { text: string; live: boolean; ts: number | null } {
  if (bot.status === "offline") return { text: t("row.offline"), live: false, ts: null };
  if (chat?.turn) return { text: liveText(chat.turn.status), live: true, ts: chat.turn.startedAt / 1000 };
  const items = chat?.items ?? [];
  for (let i = items.length - 1; i >= 0; i -= 1) {
    const it = items[i];
    if (it.kind === "assistant") return { text: plain(it.text), live: false, ts: it.ts };
  }
  const last = items[items.length - 1];
  if (bot.running) return { text: liveText(""), live: true, ts: null };
  return { text: bot.description || "", live: false, ts: last ? last.ts : null };
}

/** The live step as the activity line shows it: the command or path of the latest tool in a code span. */
function LiveStep({ chat, text }: { chat: Chat | undefined; text: string }) {
  const l = chat?.turn ? liveLabel(chat.turn) : null;
  const recall = !l?.code ? parseOmhRecallStatus(text) : null;
  return (
    <Ticker text={recall ? recall.text : text}>
      {l?.code ? (
        <>
          {l.verb} <code>{l.code}</code>
        </>
      ) : recall ? (
        <span className="omh-recall-status" data-testid="omh-recall-status">
          <OmhBookIcon size={12} className="omh-recall-ic" />
          <span className="omh-recall-t">{recall.text}</span>
        </span>
      ) : (
        text
      )}
    </Ticker>
  );
}

/** Markdown-ish text to one plain line; a file the bot sent shows as its name, and an omher terminal link as that
 *  terminal's title (as its chip reads), never the raw `omher://terminal/…` address. */
/** The sidebar's done mark (workStatus.ts): ✓ and the turn's length in green, or a red ! and "stopped" / "failed".
 *  It fills the row's time slot, which keeps its own test id (`slotId`); the mark inside has `testId`. */
export function DoneMark({ done, testId, slotId, className }: { done: LastDone; testId: string; slotId: string; className: string }) {
  const ok = done.outcome === "done" || done.outcome === "ended";
  const len = elapsed(done.ms);
  return (
    <span className={`${className} done ${ok ? "ok" : "bad"}`} data-testid={slotId} title={ok ? t("work.doneTitle", { t: len }) : len}>
      <span data-testid={testId} data-outcome={done.outcome}>
        {ok ? t("work.done", { t: len }) : <><b aria-hidden>!</b> {done.outcome === "interrupted" ? t("work.stopped") : t("work.failed")}</>}
      </span>
    </span>
  );
}

export const plain = (raw: string) => {
  const { text, paths } = splitMedia(raw);
  return text ? flat(termLinkText(text)) : paths.map(fileName).join(", ");
};
const flat = (t: string) =>
  t
    .replace(/```[\s\S]*?```/g, " ")
    // list markers at a line's start ("- Fix PR", "* a", "+ b", "1. c", "- [ ] task"): the preview read "…work: - Fi…"
    .replace(/^[ \t]*(?:[-*+]|\d{1,3}[.)])[ \t]+(?:\[[ xX]\][ \t]+)?/gm, "")
    .replace(/[`*_>#]/g, "")
    .replace(/\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/\s+/g, " ")
    .trim();

const MENU_W = 188;
const MENU_H = 272;

export interface RowMenu {
  /** "New thread · <name>": a new, empty thread under this bot, opened with the composer focused. */
  onNewThread?: () => void;
  pinned: boolean;
  onPin: () => void;
  onEdit: () => void;
  /** Restart that bot (Start when it is offline), through Hermes' own command; restart.ts holds what follows.
   *  Absent for a bot on another computer: the bridge refuses bots.restart for it (rule 31), so no item. */
  onRestart?: () => void;
  /** The bot is offline: the row reads "Start". */
  offline?: boolean;
  /** Take the bot out of the sidebar list (the profile stays; it is offered under + again). Absent for the last
   *  listed bot: the item shows disabled, with a tooltip saying why. */
  onRemove?: () => void;
}

/** Right-click or ⋯ menu of a bot row: New thread · <name> first, in a group of its own (its icon, a divider under
 *  it: it is work with the bot, not managing the bot; owner, 2026-11-18), then Pin to top, Edit bot, Restart (Start
 *  when offline), Remove from list. Nothing that would create, stop or delete a Hermes profile, and no "restart all". */
function Menu({ menu, onClose, name, bot, at, onDelete }: { menu: RowMenu; onClose: (restoreFocus?: boolean) => void; name: string; bot: string; at: { x: number; y: number }; onDelete?: () => void }) {
  const ref = useRef<HTMLDivElement>(null);
  // Restart restarts the gateway process that serves this bot: say who else goes down with it, before the press
  const mates = useMates(bot);
  useEffect(() => {
    ref.current?.querySelector<HTMLButtonElement>("button")?.focus();
    const onDown = (e: globalThis.MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) onClose(false);
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [onClose]);
  const run = (fn: () => void) => () => {
    onClose(true);
    fn();
  };
  const items: [string, (() => void) | undefined][] = [
    ...(menu.onNewThread ? ([[t("thread.new", { name }), menu.onNewThread]] as [string, () => void][]) : []),
    [menu.pinned ? t("row.unpin") : t("row.pin"), menu.onPin],
    [t("row.edit"), menu.onEdit],
    ...(menu.onRestart ? ([[menu.offline ? t("row.start") : t("row.restart"), menu.onRestart]] as [string, () => void][]) : []),
    [t("row.remove"), menu.onRemove],
  ];
  return (
    <div
      ref={ref}
      className="row-menu"
      style={{ left: at.x, top: at.y }}
      role="menu"
      aria-label={t("row.actions", { name })}
      data-testid="row-menu"
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          e.preventDefault();
          onClose(true);
          return;
        }
        if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
        e.preventDefault();
        const btns = [...(ref.current?.querySelectorAll<HTMLButtonElement>("button:not([aria-disabled])") ?? [])];
        const at = btns.indexOf(document.activeElement as HTMLButtonElement);
        btns[(at + (e.key === "ArrowDown" ? 1 : btns.length - 1)) % btns.length]?.focus();
      }}
    >
      {items.map(([label, fn], at) => {
        // the fixed items keep their places (Restart is 2, Remove 3; 2 when there is no Restart) after the New thread line
        const i0 = at - (menu.onNewThread ? 1 : 0);
        const i = !menu.onRestart && i0 === 2 ? 3 : i0;
        return i === -1 && fn ? (
          <div key={label} role="none" className="row-mg">
            <button type="button" role="menuitem" className="row-mi row-mi-new" onClick={run(fn)} data-testid="row-new-thread">
              <NewThreadIcon size={14} />
              <span className="row-mi-l">{label}</span>
            </button>
            <div role="separator" className="row-sep" data-testid="row-menu-sep" />
          </div>
        ) : i === 2 && mates.length && fn ? (
          <button key={label} type="button" role="menuitem" className="row-mi two" onClick={run(fn)} data-testid="row-restart">
            {label}
            <span className="row-mi-sub" data-testid="row-restart-with">
              {t("row.restartWith", { list: listText(mates.map((m) => m.display_name)) })}
            </span>
          </button>
        ) : (
          <button
            key={label}
            type="button"
            role="menuitem"
            className="row-mi"
            onClick={fn ? run(fn) : undefined}
            aria-disabled={!fn || undefined}
            title={!fn && i === 3 ? t("row.removeLast") : undefined}
            data-testid={i === 2 ? "row-restart" : i === 3 ? "row-remove" : undefined}
          >
            {label}
          </button>
        );
      })}
      {/* Delete bot… (BOUNDARY rule 76): last, after a separator, in red words; never for `default`, a bot on another
          computer or on a server */}
      {onDelete && (
        <>
          <div role="separator" className="row-sep" />
          <button type="button" role="menuitem" className="row-mi row-mi-del" onClick={run(onDelete)} data-testid="row-delete">
            {t("del.menu")}
          </button>
        </>
      )}
    </div>
  );
}

export function BotRow({
  bot,
  chat,
  unread,
  active,
  asks = [],
  pinned = false,
  menu,
  onSelect,
  drag,
  children,
  groupId,
  latest,
  platforms = null,
}: {
  bot: Bot;
  chat: Chat | undefined;
  unread: number;
  active: boolean;
  /** Approvals and questions of this bot still waiting on the person. */
  asks?: Ask[];
  pinned?: boolean;
  menu?: RowMenu;
  onSelect: () => void;
  /** Hold-and-drag reordering (useRowDrag); absent while the list is filtered. */
  drag?: RowDrag | null;
  /** The bot's threads, nested under the row (a `role=group` inside this treeitem). */
  children?: ReactNode;
  /** The id of that group, when there is one (aria-owns / aria-expanded). */
  groupId?: string;
  /** The newest activity in the bot's threads (threadsLatest): the row's time and line when newer than its chat's. */
  latest?: { text: string; ts: number } | null;
  /** What OMH last said of every bot's messaging platforms (`bots.platforms`, rules 43 and 45); null shows nothing. */
  platforms?: PlatformsRead | null;
}) {
  // The menu is fixed to the window (the bot list scrolls and would clip it): opened at the pointer on a
  // right-click, under the ⋯ button otherwise, kept inside the sidebar's width and the window's height.
  const [at, setAt] = useState<{ x: number; y: number } | null>(null);
  const open = at !== null;
  const block = useDeleteBlock(bot);
  const [deleting, setDeleting] = useState(false);
  const wrap = useRef<HTMLDivElement>(null);
  const more = useRef<HTMLButtonElement>(null);
  const place = (x: number, y: number) => {
    const side = wrap.current?.closest(".side")?.getBoundingClientRect();
    const right = (side?.right ?? window.innerWidth) - 6;
    setAt({ x: Math.max(6, Math.min(x, right - MENU_W)), y: Math.min(y, window.innerHeight - MENU_H - 6) });
  };
  const own = preview(bot, chat);
  const p = latest && !own.live && bot.status !== "offline" && latest.ts > (own.ts ?? 0) ? { text: latest.text, live: false, ts: latest.ts } : own;
  const rs = useRestart(bot.name);
  const restarting = rs.step === "restarting";
  const running = bot.running || !!chat?.turn;
  const needs = asks.length;
  const quietText = (): string => {
    const st = chat?.turn?.status;
    return st && st !== WORKING && st !== THINKING ? st : t("work.waitModel");
  };
  // the time slot: how long a busy bot has been at it, to the second ("12s", "6m 05s"), "waiting" while an ask is open, else the time
  const busySince = running && !needs ? chat?.turn?.startedAt ?? null : null;
  // a finished turn's mark stays until the chat is opened, at most DONE_MARK_MS: one wake-up when it lapses, no tick
  const now = useNow(busySince !== null, 1_000);
  useWakeAt(running ? null : markEnd(chat?.lastDone, now));
  const done = !running && !needs ? doneMark(chat, now) : null;
  // no news for a while (no tool step running, nothing asked): the ring stops and the slot says how long
  const stalled = busySince !== null && isStalled(chat, now);
  // a quiet row reads one state: the last step (or "waiting on the model"), no typing dots
  const text = needs ? askText(asks[asks.length - 1].item) : stalled && p.live ? quietText() : p.text;
  const live = p.live && !needs && !stalled;
  const onContext = (e: MouseEvent) => {
    if (!menu) return;
    e.preventDefault();
    // the ContextMenu key or Shift+F10 reports no pointer (0, 0): the menu opens under the row, as ⋯ does
    if (e.clientX || e.clientY) return place(e.clientX, e.clientY);
    const row = wrap.current?.getBoundingClientRect();
    if (row) place(row.right - MENU_W, row.bottom + 2);
  };
  return (
    <div
      ref={wrap}
      className={`bot-w${menu?.onNewThread ? " can-new" : ""}${open ? " menu-open" : ""}${drag?.lifted ? " lifted" : ""}${drag?.active ? " sliding" : ""}`}
      style={drag?.dy ? { transform: `translateY(${drag.dy}px)` } : undefined}
      onContextMenu={onContext}
      onPointerDown={drag?.onPointerDown}
      onKeyDown={drag?.onKeyDown}
      data-testid={`bot-row-${bot.name}`}
      role="treeitem"
      aria-level={1}
      aria-selected={active}
      aria-expanded={groupId ? true : undefined}
      aria-label={bot.display_name}
    >
      <button
        type="button"
        className={`bot${active ? " active" : ""}${unread && !needs ? " unread" : ""}${needs ? " needs" : ""}`}
        onClick={onSelect}
        aria-current={active ? "true" : undefined}
        data-testid={`bot-${bot.name}`}
      >
        {/* answering: a thin rotating ring around the face; an open ask stops it (the amber dot takes over) */}
        <LiveRing on={(running && !needs) || restarting} still={stalled && !restarting} size={34} gap={3.5} label={restarting ? t("rs.restarting") : t("row.answering")} seed={bot.name}>
          <Avatar bot={bot.name} size={34} />
        </LiveRing>
        <span className="bot-m">
          <span className="bot-r1">
            <span className={bot.host ? "bot-n has-ssh" : "bot-n"}>
              {bot.host ? <span className="bot-nt">{bot.display_name}</span> : bot.display_name}
              {bot.host && <SshMarker bot={bot} testId={`ssh-mark-${bot.name}`} />}
              {pinned && <span className="bot-pin" data-testid="pinned" aria-label={t("row.pinned")} title={t("row.pinned")} />}
            </span>
            {restarting ? (
              <span className="bot-t busy" data-testid="bot-time" data-restarting="true">
                {bot.status === "offline" ? t("rs.starting") : t("rs.restarting")}
              </span>
            ) : needs > 0 ? (
              <span className="bot-t wait" data-testid="bot-time">
                {t("row.waiting")}
              </span>
            ) : stalled && chat ? (
              <span className="bot-t quiet" data-testid="bot-time">
                <span data-testid="bot-stalled">{t("work.quiet", { m: quietMinutes(chat, now) })}</span>
              </span>
            ) : busySince !== null ? (
              <span className="bot-t busy" data-testid="bot-time">
                {liveSpan((now - busySince) / 1000)}
              </span>
            ) : done ? (
              <DoneMark done={done} testId="bot-done" slotId="bot-time" className="bot-t" />
            ) : (
              p.ts !== null && (
                <span className="bot-t" data-testid="bot-time">
                  {shortTime(p.ts)}
                </span>
              )
            )}
          </span>
          <span className="bot-r2">
            <span className={`bot-p${live ? " live" : ""}${needs ? " ask" : ""}`} data-testid="bot-sub">
              {needs ? (
                <AskLine text={text} />
              ) : live ? (
                <LiveStep chat={chat} text={text} />
              ) : p.live ? (() => {
                const recall = parseOmhRecallStatus(text);
                return recall ? (
                  <span className="omh-recall-status" data-testid="omh-recall-status">
                    <OmhBookIcon size={12} className="omh-recall-ic" />
                    <span className="omh-recall-t">{recall.text}</span>
                  </span>
                ) : (
                  text
                );
              })() : (
                text
              )}
            </span>
            {live && <TypingDots size={3} testId="bot-typing" />}
            <RowPlatforms bot={bot.name} read={platforms} />
            {needs > 0 ? (
              // a plain amber dot, no number: a count here would read as unread (the strip carries the count)
              <span className="needs-dot" data-testid="needs" role="status" aria-label={t("row.needsAnswer")} title={t("row.needsAnswer")} />
            ) : (
              unread > 0 && (
                <span className="badge" data-testid="unread">
                  {unread}
                </span>
              )
            )}
          </span>
        </span>
      </button>
      {menu?.onNewThread && (
        // a new thread one press away on hover, beside ⋯ (the same action as the menu's first line)
        <button
          type="button"
          className="bot-new"
          aria-label={t("thread.new", { name: bot.display_name })}
          title={t("thread.new", { name: bot.display_name })}
          data-testid={`bot-new-${bot.name}`}
          onClick={menu.onNewThread}
        >
          <NewThreadIcon size={14} />
        </button>
      )}
      {menu && (
        <button
          type="button"
          ref={more}
          className="bot-more"
          aria-label={t("row.more", { name: bot.display_name })}
          aria-haspopup="menu"
          aria-expanded={open}
          data-testid={`bot-more-${bot.name}`}
          onClick={(e) => {
            if (open) return setAt(null);
            const r = e.currentTarget.getBoundingClientRect();
            const row = wrap.current?.getBoundingClientRect();
            place(r.right - MENU_W, (row?.bottom ?? r.bottom) + 2);
          }}
        >
          <svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
            <circle cx="5" cy="12" r="1.8" />
            <circle cx="12" cy="12" r="1.8" />
            <circle cx="19" cy="12" r="1.8" />
          </svg>
        </button>
      )}
      {menu && at && (
        <Menu
          menu={menu}
          at={at}
          name={bot.display_name}
          bot={bot.name}
          onDelete={block === null || block === "working" ? () => setDeleting(true) : undefined}
          onClose={(restoreFocus) => {
            setAt(null);
            // the menu's focused item goes with it: the keyboard returns to ⋯ (or the row) instead of the page
            if (restoreFocus) (more.current ?? wrap.current?.querySelector<HTMLElement>("button.bot"))?.focus();
          }}
        />
      )}
      {deleting && <DeleteBotDialog bot={bot} onClose={() => setDeleting(false)} />}
      <RestartLine bot={bot} testId={`restart-line-${bot.name}`} pop />
      {children}
    </div>
  );
}
