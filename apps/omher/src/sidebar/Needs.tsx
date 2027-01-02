// "Needs you": approvals and questions waiting on the person in any bot or SESSIONS chat, pinned above the BOTS list. One line
// ("2 need you · Friren and Hermes": the count, then who waits, in the list's order; the asks themselves are in the list and
// would never fit the sidebar's width, ⌘J is in the tooltip); clicking it expands the list in place, pushing BOTS down (never over it, so the open bot stays in
// view): each ask with the bot's face, a type tag (Approve / Question), the ask on up to two lines, and its age. An
// item opens that bot's chat with the card scrolled into view and focused. ⌘J does the same for the next ask. Esc
// or a click outside closes the list. Past three asks the list ends on the third, whole, and a "+2 more" row shows
// the rest (then the list scrolls).
// A Claude Code or Codex in a TERMINALS row stopped on its permission dialog or a choice menu is an ask too
// (sessions/termAsks.ts), in the same time order: the row's agent mark, the dialog's one line; its item opens that
// row with the keyboard in its terminal, where 1/2/3 or Enter answer it. When its menu read whole, the entry also
// shows the dialog's context and its options: a click on a once-only option (or 1, 2, 3 while the entry has the focus)
// answers it from here (sessions.ts `answerTermAsk`: arrow keys and Enter, only while that same menu is on screen),
// Dismiss sends Esc where the dialog offers it, and an option that would change the agent's own rules or wants typed
// text is shown but answered in the terminal.
// A thread whose pull request is open with failing checks is listed too, after the asks, with its own reason
// ("checks failing on #12", tag Checks); its item opens the thread. It is a display only: the thread's own state is
// untouched, and ⌘J still steps through the asks alone. It leaves when the checks pass or the PR is merged or closed.
// Two TERMINALS rows whose agents edited the same file within 10 minutes are listed too, one entry per pair, after the
// asks (sessions/editOverlap.ts, rule 64): the files, Focus for each row and Dismiss. A display only, like a failing
// pull request: ⌘J steps through the asks alone and the Dock count does not include it.
// The restore question after an unclean end, left for later (app/restoreAsk.ts), is listed first, with its own tag
// (Restore) and the number of saved terminals it holds; its item opens the question again.
// A Kanban task blocked on the person (items/blocked.ts: status `blocked`, a bot of this computer, its block typed as
// waiting on the person) is an ask too, in the same time order: the bot's face, the tag Blocked and its block reason on up to
// two lines like an ask (the task's title when Hermes gave none, "Blocked · reason not typed" for an untyped legacy
// block; the title in the tooltip); its item opens Tasks › Items on that bot
// with the item page, where Unblock is. ⌘J steps
// through it and the Dock counts it.
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { useNow } from "../elsewhere/useNow";
import { t } from "../i18n";
import { askFrom, askText, isSessionChat, useStore, type Ask } from "../state/store";
import { SessionFace } from "../sessions/SessionFace";
import { AgentMark } from "../sessions/AgentMark";
import { TermRowMark } from "../sessions/TermRowMark";
import { termAskKey, useTermAsks, type TermAsk } from "../sessions/termAsks";
import { allows } from "../sessions/term/screenAsk";
import { getSessions } from "../sessions/sessions";
import { choiceIndexForKey } from "../chat/cards/choices";
import { AV, Avatar, ChevronDown } from "../ui";
import type { FailingThread } from "../threads/prs";
import { useOverlapPairs } from "../sessions/editOverlap";
import { OverlapEntry, overlapName } from "../sessions/OverlapMark";
import { reopen, useRestoreAsk } from "../app/restoreAsk";
import { blockedKey, useBlockedAsks, useBoardNow, type BlockedAsk } from "../items/blocked";
import { useLinger } from "../app/useLinger";

/** An ask as one plain line, with `code` spans set in mono instead of showing raw backticks. */
export function AskLine({ text }: { text: string }) {
  const parts = text.split("`");
  if (parts.length < 3 || parts.length % 2 === 0) return <>{text}</>;
  return <>{parts.map((p, i) => (i % 2 ? <code key={i}>{p}</code> : p))}</>;
}

/** "now", "40s", "3m", "2h". */
export function age(ts: number, nowMs: number): string {
  const s = Math.max(0, Math.floor(nowMs / 1000 - ts));
  if (s < 10) return t("time.nowShort");
  if (s < 60) return t("unit.s", { n: s });
  if (s < 3600) return t("unit.m", { n: Math.floor(s / 60) });
  return t("unit.h", { n: Math.floor(s / 3600) });
}

/** The collapsed strip's line: the count, then who waits, each name once and in the order the list shows them
 *  ("2 need you · Friren, Hermes"); past two names the rest is a count ("Friren, Hermes +2"), so the line fits the
 *  sidebar. The asks' own words stay in the list: in the strip's width they never showed. */
export function stripText(n: number, who: string[]): { count: string; rest: string } {
  const names = [...new Set(who.filter(Boolean))];
  const shown = names.slice(0, 2).join(t("needs.sep")) + (names.length > 2 ? ` +${names.length - 2}` : "");
  return { count: n === 1 ? t("needs.one") : t("needs.many", { n }), rest: names.length ? ` · ${shown}` : "" };
}

/** The strip's words with each " · " held to the word after it in one unbreakable box: where the sidebar cuts the
 *  line, the ellipsis then never follows a lone separator ("web-app ·…"). The text stays the same. */
export function glued(text: string): ReactNode[] {
  return text.split(" · ").flatMap((part, i) => {
    if (i === 0) return [part];
    const [, word, rest] = /^(\S*)([\s\S]*)$/.exec(part)!;
    return [" ", <span key={i} className="needs-sep">{`· ${word}`}</span>, rest];
  });
}

/** A terminal ask's context and options, answered from the list (sessions.ts `answerTermAsk`). A click the screen no
 *  longer matches sends nothing and the entry shows what is there now. */
export function TermAskActs({ x }: { x: TermAsk }) {
  const m = x.menu;
  const about = (x.context ?? []).join("\n");
  const what = `${x.id}\n${about}`;
  const ctx = useRef<HTMLSpanElement>(null);
  const [cut, setCut] = useState(false);
  const [opened, setOpened] = useState<string | null>(null);
  const all = opened === what;
  // what the box does not show whole is opened first: until then nothing in it is allowed
  useLayoutEffect(() => {
    const el = ctx.current;
    if (!el) return;
    const look = () => setCut(el.scrollHeight > el.clientHeight + 1);
    look();
    const seen = new ResizeObserver(look);
    seen.observe(el);
    return () => seen.disconnect();
  }, [about, all]);
  if (!m) return null;
  const answer = (pick: number | "dismiss") => void getSessions().answerTermAsk(x.session, m.key, pick);
  const waits = (label: string) => !!about && cut && !all && allows(x.kind, label);
  return (
    <div
      className="needs-acts"
      role="group"
      aria-label={x.title}
      data-testid="needs-term-acts"
      data-term={x.session}
      onKeyDown={(e) => {
        const i = choiceIndexForKey(e, m.options.length);
        if (i < 0 || !m.options[i]!.once || waits(m.options[i]!.label)) return;
        e.preventDefault();
        answer(i);
      }}
    >
      {about && (
        <span ref={ctx} className={`needs-ctx${all ? " all" : ""}`} data-testid="needs-term-context">
          {about}
        </span>
      )}
      {about && cut && !all && (
        <button type="button" className="needs-opt" data-testid="needs-term-all" onClick={() => setOpened(what)}>
          {t("tshare.showAll")}
        </button>
      )}
      {m.partial && (
        <span className="needs-ctx" role="note" data-testid="needs-term-partial">
          {t("needs.termPartial")}
        </span>
      )}
      {x.unsent && (
        <span className="needs-ctx" role="status" data-testid="needs-term-unsent">
          {t("needs.termNotSent")}
        </span>
      )}
      {m.options.map((o, i) => (
        <button
          key={o.n}
          type="button"
          className={`needs-opt${i === m.cursor ? " cur" : ""}`}
          data-testid="needs-term-opt"
          data-n={o.n}
          disabled={!o.once || waits(o.label)}
          title={m.partial && !o.once && allows(x.kind, o.label) ? t("needs.termPartial") : !o.once ? t("needs.termInTerminal") : waits(o.label) ? t("tshare.readAll") : o.note || undefined}
          onClick={() => answer(i)}
        >
          <span className="needs-opt-n">{o.n}</span>
          {o.label}
        </button>
      ))}
      {m.esc && (
        <button type="button" className="needs-opt dismiss" data-testid="needs-term-dismiss" onClick={() => answer("dismiss")}>
          {t("needs.termDismiss")}
        </button>
      )}
    </div>
  );
}

/** Asks the list shows before its "+N more" row: three two-line entries fit without cutting one. */
const SHOW = 3;

/** What the list shows before "+N more": the restore question's entry first (it counts toward the three), then the
 *  asks, the same-file pairs and the failing pull requests, in that order; `more` is what is left. */
export function needsShown<E, O, P>(restore: boolean, entries: E[], overlaps: O[], prs: P[], all: boolean): { shown: E[]; shownOverlaps: O[]; shownPrs: P[]; more: number } {
  const room = SHOW - (restore ? 1 : 0);
  const fits = all || entries.length + overlaps.length + prs.length <= room;
  const shown = fits ? entries : entries.slice(0, room);
  const shownOverlaps = fits ? overlaps : overlaps.slice(0, Math.max(0, room - shown.length));
  const shownPrs = fits ? prs : prs.slice(0, Math.max(0, room - shown.length - shownOverlaps.length));
  return { shown, shownOverlaps, shownPrs, more: entries.length + overlaps.length + prs.length - shown.length - shownOverlaps.length - shownPrs.length };
}

/** A failing pull request's line in the strip and the list: "checks failing on #12". */
export const prReason = (f: Pick<FailingThread, "pr">) => t("needs.prFailing", { n: f.pr.number });

/** Who a failing pull request's entry names: the thread's title, else the bot's name. */
export function prWho(s: { threads: Record<string, { thread: string; title: string }[]> }, f: Pick<FailingThread, "bot" | "thread">, botName: string): string {
  return (s.threads[f.bot] ?? []).find((r) => r.thread === f.thread)?.title || botName;
}

export function NeedsStrip({ asks, prs = [] }: { asks: Ask[]; prs?: FailingThread[] }) {
  const s = useStore();
  const [open, setOpen] = useState(false);
  const [all, setAll] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const terms = useTermAsks();
  const ask = useRestoreAsk();
  // the restore question waits here only while its card is closed and no undo window is counting down
  const restore = ask && !ask.open && ask.goneUntil === null ? ask : null;
  const overlaps = useOverlapPairs();
  const blocked = useBlockedAsks();
  // the open list reads the board at once when no minute's poll has yet
  useBoardNow(open);
  const now = useNow(asks.length + terms.length + blocked.length > 0, 5_000);
  // bot asks, terminal agents' asks and blocked Kanban tasks, oldest first
  const entries: ({ bot: Ask } | { term: TermAsk } | { kanban: BlockedAsk })[] = [
    ...asks.map((a) => ({ bot: a, ts: a.ts })),
    ...terms.map((x) => ({ term: x, ts: x.ts })),
    ...blocked.map((k) => ({ kanban: k, ts: k.ts })),
  ].sort((a, b) => a.ts - b.ts);
  const total = (restore ? 1 : 0) + entries.length + overlaps.length + prs.length;
  useEffect(() => {
    if (!open) setAll(false);
  }, [open]);
  // "+N more" leaves with the click: the focus goes to the first entry it showed; a same-file pair's header is no
  // button, so its first button (Focus) takes it
  useEffect(() => {
    if (!all) return;
    const item = ref.current?.querySelectorAll<HTMLElement>(".needs-item")[SHOW];
    (item?.matches("button") ? item : item?.closest(".needs-term")?.querySelector<HTMLButtonElement>("button"))?.focus();
  }, [all]);
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [open]);
  useEffect(() => {
    if (!total) setOpen(false);
  }, [total]);
  // the line folds away (height, margins, opacity; sidebar.css .needs-w.leaving) so the rows below glide up into its
  // place instead of jumping a row in one frame; a still copy of its last text, no controls, under reduced motion none
  const lingering = useLinger(total > 0, 220);
  const last = useRef<{ count: string; rest: string } | null>(null);
  if (!total) {
    const was = last.current;
    return lingering && was ? (
      <div className="needs-w leaving" aria-hidden="true">
        <div className="needs-strip">
          <span className="needs-ic" />
          <span className="needs-t">
            {was.count}
            <span className="needs-who">{glued(was.rest)}</span>
          </span>
        </div>
      </div>
    ) : null;
  }
  const name = (bot: string) => askFrom(s, bot);
  const n = total;
  const { shown, shownOverlaps, shownPrs, more } = needsShown(!!restore, entries, overlaps, prs, all);
  // who waits, in the list's order (the restore question, the asks oldest first, then the rows editing the same file,
  // then the failing pull requests)
  const agents = getSessions().getState().agents;
  const line = stripText(n, [...(restore ? [t("restore.who")] : []), ...entries.map((e) => ("bot" in e ? name(e.bot.bot) : "kanban" in e ? name(e.kanban.bot) : e.term.name)), ...overlaps.flatMap((p) => [overlapName(p.a, agents), overlapName(p.b, agents)]), ...prs.map((f) => prWho(s, f, name(f.bot)))]);
  last.current = line;
  const key = /Mac|iPhone|iPad/.test(navigator.platform) ? "⌘J" : "Ctrl+J";
  return (
    <div
      className={`needs-w${open ? " open" : ""}`}
      ref={ref}
      onKeyDown={(e) => {
        if (e.key !== "Escape" || !open) return;
        e.preventDefault();
        setOpen(false);
        ref.current?.querySelector<HTMLButtonElement>(".needs-strip")?.focus();
      }}
    >
      <button
        type="button"
        className="needs-strip"
        data-testid="needs-strip"
        aria-expanded={open}
        aria-haspopup="true"
        onClick={() => setOpen((v) => !v)}
        title={`${line.count}${line.rest} (${key})`}
        aria-keyshortcuts={key === "⌘J" ? "Meta+J" : "Control+J"}
      >
        <span className="needs-ic" aria-hidden="true" />
        <span className="needs-t" data-testid="needs-line">
          {line.count}
          <span className="needs-who">{glued(line.rest)}</span>
        </span>
        <span className="needs-chev" aria-hidden="true">
          <ChevronDown size={10} />
        </span>
      </button>
      {open && (
        <div
          className="needs-list"
          role="list"
          aria-label={t("needs.list")}
          data-testid="needs-list"
        >
          {restore && (
            <button
              type="button"
              role="listitem"
              className="needs-item"
              data-testid="needs-restore"
              onClick={() => {
                setOpen(false);
                reopen();
              }}
            >
              <span className="ss-face" style={{ width: 20, height: 20 }} aria-hidden="true" />
              <span className="needs-m">
                <span className="needs-r1">
                  <span className="needs-b">{t("restore.who")}</span>
                  <span className="needs-tag" data-testid="needs-tag">
                    {t("restore.tag")}
                  </span>
                </span>
                <span className="needs-q">{t("restore.waiting", { n: restore.rows.length })}</span>
              </span>
            </button>
          )}
          {shown.map((e) => {
            if ("kanban" in e) {
              const k = e.kanban;
              // the question itself first: in the sidebar's width a title before it cut the reason off; a legacy block
              // Hermes kept no kind for says so, its reason in the tooltip
              const line = k.typed ? k.reason || k.title : t("needs.untyped");
              return (
                <button
                  key={`kanban:${k.task}`}
                  type="button"
                  role="listitem"
                  className="needs-item"
                  data-testid="needs-blocked"
                  data-task={k.task}
                  onClick={() => {
                    setOpen(false);
                    void s.jumpToAsk(blockedKey(k), k.task);
                  }}
                >
                  <Avatar bot={k.bot} size={AV.sm} />
                  <span className="needs-m">
                    <span className="needs-r1">
                      <span className="needs-b">{name(k.bot)}</span>
                      <span className="needs-tag" data-testid="needs-tag">
                        {t("needs.blocked")}
                      </span>
                      <span className="needs-age">{age(k.ts, now)}</span>
                    </span>
                    <span className="needs-q" title={k.reason ? `${k.title} · ${k.reason}` : k.title}>
                      {line}
                    </span>
                  </span>
                </button>
              );
            }
            if ("term" in e) {
              const x = e.term;
              return (
                <div key={termAskKey(x.session)} className="needs-term">
                  <button
                    type="button"
                    role="listitem"
                    className="needs-item"
                    data-testid="needs-item"
                    data-term={x.session}
                    data-from={x.from}
                    onKeyDown={(ev) => {
                      // 1, 2, 3 on the entry pick as they do on its options (never typed into the terminal)
                      const m = x.menu;
                      const i = m ? choiceIndexForKey(ev, m.options.length) : -1;
                      if (i < 0 || !m!.options[i]!.once) return;
                      ev.preventDefault();
                      // its button, which does nothing while the command is not shown whole
                      ev.currentTarget.parentElement?.querySelector<HTMLButtonElement>(`[data-testid="needs-term-opt"][data-n="${m!.options[i]!.n}"]`)?.click();
                    }}
                    onClick={() => {
                      setOpen(false);
                      void s.jumpToAsk(termAskKey(x.session), x.id);
                    }}
                  >
                    <span className="ss-face" style={{ width: 20, height: 20 }} data-testid="session-face">
                      {/* a program's own report (rule 79) may come from any program, a plain shell's script too */}
                      {x.from === "report" ? <TermRowMark agent={x.agent === "shell" ? null : x.agent} size={11} /> : <AgentMark agent={x.agent} size={11} />}
                    </span>
                    <span className="needs-m">
                      <span className="needs-r1">
                        <span className="needs-b">{x.name}</span>
                        <span className="needs-tag" data-testid="needs-tag">
                          {x.kind === "approve" ? t("needs.approve") : t("needs.question")}
                        </span>
                        <span className="needs-age">{age(x.ts, now)}</span>
                      </span>
                      <span className="needs-q" title={x.title}>
                        {x.title}
                      </span>
                    </span>
                  </button>
                  <TermAskActs x={x} />
                </div>
              );
            }
            const a = e.bot;
            return (
              <button
                key={`${a.bot}:${a.item.id}`}
                type="button"
                role="listitem"
                className="needs-item"
                data-testid="needs-item"
                onClick={() => {
                  setOpen(false);
                  void s.jumpToAsk(a.bot, a.item.id);
                }}
              >
                {isSessionChat(a.bot) ? <SessionFace chatKey={a.bot} size={20} /> : <Avatar bot={a.bot} size={AV.sm} />}
                <span className="needs-m">
                  <span className="needs-r1">
                    <span className="needs-b">{name(a.bot)}</span>
                    <span className="needs-tag" data-testid="needs-tag">
                      {t(a.item.kind === "approval" ? "needs.approve" : a.item.kind === "secure" ? "needs.secure" : "needs.question")}
                    </span>
                    <span className="needs-age">{age(a.ts, now)}</span>
                  </span>
                  <span className="needs-q" title={askText(a.item)}>
                    <AskLine text={askText(a.item)} />
                  </span>
                </span>
              </button>
            );
          })}
          {shownOverlaps.map((p) => (
            <OverlapEntry key={`overlap:${p.key}`} pair={p} onFocus={() => setOpen(false)} />
          ))}
          {shownPrs.map((f) => (
            <button
              key={`pr:${f.bot}:${f.thread}`}
              type="button"
              role="listitem"
              className="needs-item"
              data-testid="needs-pr"
              data-thread={f.thread}
              onClick={() => {
                setOpen(false);
                void s.openThread(f.bot, f.thread);
              }}
            >
              <Avatar bot={f.bot} size={AV.sm} />
              <span className="needs-m">
                <span className="needs-r1">
                  <span className="needs-b">{prWho(s, f, name(f.bot))}</span>
                  <span className="needs-tag needs-tag-pr" data-testid="needs-tag">
                    {t("needs.checks")}
                  </span>
                </span>
                <span className="needs-q" title={prReason(f)}>
                  {prReason(f)}
                </span>
              </span>
            </button>
          ))}
          {more > 0 && (
            <button type="button" className="needs-more" onClick={() => setAll(true)} data-testid="needs-more">
              {t("needs.more", { n: more })}
            </button>
          )}
        </div>
      )}
    </div>
  );
}
