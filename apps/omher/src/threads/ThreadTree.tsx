// A bot's threads, nested under its row in the sidebar: each one a chat you open, not a subtask (tidy, 2026-11-16).
// A rounded card per thread (fill on hover, the open chat's fill when selected, a › on hover), a chat bubble with the
// state as a small badge on its corner (spinner, amber dot, check, x; idle has none), two lines: title and the time of
// its last activity / who said the last thing ("Kami: …", "You: …"), what it is doing now, or the question it asks.
// A thin rail from the bot's avatar with a short rounded elbow into each card keeps the hierarchy (owner, 2026-11-15).
// Two levels only: bot > thread. Hover shows x, which asks first (ConfirmRemove), then stops and archives the thread.
// No "+ New thread" line under the cards (owner, 2026-11-19: a line that is always there under the bot is too much;
// it reversed 2026-11-18). A new thread opens from the bot row's + on hover, its right-click menu, or ./thread.
import { useRef, useState } from "react";
import { getStore, askText, selectAsks, useStore, type AppState } from "../state/store";
import { shortTime } from "../app/time";
import { liveSpan } from "../lib/runs";
import { useNow, useWakeAt } from "../elsewhere/useNow";
import { DoneMark, plain } from "../sidebar/BotRow";
import { doneMark, liveWorkStatus, markEnd } from "../state/workStatus";
import { t } from "../i18n";
import { StatusGlyph } from "./StatusGlyph";
import { threadStatus, type ThreadStatus } from "./status";
import { threadKey, THREADS_SHOWN, type ThreadRow } from "./types";
import { serverMode, useServerMode } from "../app/remote";
import { ConfirmRemove } from "./ConfirmRemove";
import { HarnessStack } from "../harness/HarnessMark";
import type { HarnessFacts } from "../harness/registry";
import { subagentEnded, type ActivityItem, type Chat, type SubagentRow, type Turn } from "../state/store";
import { PrMark, prMarkText, shownPrs, useRowsInView, useThreadPrs } from "./ThreadPrs";
import { Avatar } from "../ui";
import "./threads.css";

/** Every subagent still running in `chat` (across the active turn, the last turn, and any earlier activity item
 *  whose background fan-out outlived its turn). */
export function liveSubagents(chat: Chat | undefined): SubagentRow[] {
  if (!chat) return [];
  const seenTurns = new Set<string>();
  const turns: Turn[] = [];
  const pushTurn = (turn: Turn | null | undefined) => {
    if (!turn || seenTurns.has(turn.id)) return;
    seenTurns.add(turn.id);
    turns.push(turn);
  };
  pushTurn(chat.turn);
  pushTurn(chat.lastTurn);
  for (const it of chat.items ?? []) {
    if (it.kind === "activity") pushTurn((it as ActivityItem).turn);
  }
  const seenSubs = new Set<string>();
  const out: SubagentRow[] = [];
  for (const turn of turns) {
    for (const f of turn.fanouts ?? []) {
      for (const sub of f.subs) {
        if (!subagentEnded(sub) && !seenSubs.has(sub.id)) {
          seenSubs.add(sub.id);
          out.push(sub);
        }
      }
    }
  }
  return out;
}

/** Whether `chat` still has live work running: either its main turn is active or a child subagent is still out. */
export function threadHasLiveWork(chat: Chat | undefined): boolean {
  return !!chat?.turn || liveSubagents(chat).length > 0;
}

/** Epoch ms when the thread's current live work started (active turn, else earliest running subagent), or null. */
export function threadLiveStartedAt(chat: Chat | undefined): number | null {
  if (chat?.turn) return chat.turn.resumed ? null : chat.turn.startedAt;
  const subs = liveSubagents(chat);
  if (!subs.length) return null;
  let earliest = subs[0]!.startedAt;
  for (let i = 1; i < subs.length; i += 1) {
    if (subs[i]!.startedAt < earliest) earliest = subs[i]!.startedAt;
  }
  return earliest;
}

/** Count of running notify/watch background processes still waiting to wake this thread (rule 100). */
export function threadWaitingBg(chat: Chat | undefined, row?: ThreadRow): number {
  if (chat) return Math.max(0, chat.bgWaiting ?? 0);
  return Math.max(0, row?.bg_waiting ?? 0);
}

/** A thread's state from what the store holds: its chat (turn, live subagents, waiting background processes, last turn,
 *  open asks) and the bridge's list row. */
export function rowStatus(state: AppState, bot: string, row: ThreadRow): ThreadStatus {
  const key = threadKey(bot, row.thread);
  const chat = state.chats[key];
  const asks = selectAsks(state).filter((a) => a.bot === key).length;
  return threadStatus({
    running: chat ? threadHasLiveWork(chat) : row.running,
    waitingBg: threadWaitingBg(chat, row),
    asks: chat ? asks : row.needs ? 1 : 0,
    lastOutcome: chat?.lastTurn?.outcome ?? null,
  });
}

/** Who works in a thread now: its subagents still out (in the running turn, or ones that outlived an earlier turn),
 *  as harness facts (a CLI's own name, else a Hermes child on its model). Empty when nobody is out. */
export function threadHarness(chat: Chat | undefined): HarnessFacts[] {
  return liveSubagents(chat).map((sub) => ({ executor: sub.agent ?? null, model: sub.model ?? "hermes" }));
}

/** Cached rows default to zero messages. Only a successful open can confirm an empty conversation. */
export function threadEmptyText(chat: Chat | undefined): string {
  return chat?.loaded && !chat.openError ? t("thread.empty") : "";
}

const swarmTitle = /^Swarm [a-f0-9]{8} · (.+)$/;

// Keep the full attempt key in the accessible name and tooltip. The visible
// title gives the job room instead of cutting it off after the key.
export function threadDisplayTitle(title: string) {
  const task = swarmTitle.exec(title)?.[1];
  if (!task) return title;
  const name = task === "Plan tasks" ? t("swarm.plan")
    : task === "Verify results" ? t("swarm.review")
    : task === "Final report" ? t("swarm.synthesis") : task;
  return t("swarm.short") + " · " + name;
}

// SwarmTransport names attempts with an eight-character key. Match the payload as well:
// people can give an ordinary conversation the same title. Never infer success from a prompt.
function swarmPreview(title: string, raw: string, assistant: boolean): string | undefined {
  if (!swarmTitle.test(title)) return;
  if (!assistant) {
    // thread.list flattens and truncates the coordinator's first message.
    const prompt = raw.slice(0, 120).trimStart().replace(/\s+/g, " ");
    if (prompt.startsWith("OMH Swarm · plan Plan only.")) return t("swarm.plan");
    if (prompt.startsWith("OMH Swarm · work Perform only this ticket")) return t("swarm.work");
    if (prompt.startsWith("OMH Swarm · review Independently check every assignment")) return t("swarm.review");
    if (prompt.startsWith("OMH Swarm · synthesis Synthesize the reviewed deliverables")) return t("swarm.synthesis");
    return;
  }
  if (raw.length > 24_000) return;
  const text = raw.trim().replace(/^```(?:json)?\s*|```$/gi, "");
  if (!text.startsWith("{")) return;
  try {
    const reply = JSON.parse(text);
    if (title.endsWith(" · Plan tasks") && Array.isArray(reply.tasks) && reply.tasks.length &&
        reply.tasks.every((task: unknown) => task && typeof task === "object" && "title" in task && typeof task.title === "string")) {
      return plain(reply.tasks.map((task: { title: string }) => task.title).join(" · ")) || t("swarm.plan");
    }
    if (typeof reply.evidence !== "string") return;
    if (title.endsWith(" · Verify results") && (reply.verdict === "pass" || reply.verdict === "fail")) {
      return reply.verdict === "fail" ? t("swarm.blocked") : plain(reply.evidence) || t("swarm.review");
    }
    if (typeof reply.result === "string" && (reply.status === "done" || reply.status === "blocked")) {
      return reply.status === "blocked" ? t("swarm.blocked") : plain(reply.result) || t("swarm.work");
    }
  } catch {
    // Keep ordinary free-form messages intact.
  }
}

/** A thread's second line and the time of its last activity, from what the store holds (no new reads): the question
 *  it asks, what it is doing now, else who said the last thing and what, else the bridge's preview of it. */
export function rowPreview(state: AppState, bot: string, row: ThreadRow, nowMs: number): { text: string; kind: "ask" | "live" | "said" | "none"; ts: number } {
  const key = threadKey(bot, row.thread);
  const chat = state.chats[key];
  const name = state.bots.find((b) => b.name === bot)?.display_name ?? bot;
  const items = chat?.items ?? [];
  let said: (typeof items)[number] | undefined;
  // the task the bot handed over (splitTask) is the bot's words, never the person's
  for (let i = items.length - 1; i >= 0 && !said; i -= 1) if (["assistant", "user", "splitTask"].includes(items[i]!.kind)) said = items[i];
  const ts = Math.max(row.last ?? 0, row.started_at ?? 0, said?.ts ?? 0);
  const asks = selectAsks(state).filter((a) => a.bot === key);
  // plain text on every kind: an ask names its command in backticks ("Allow `pnpm build:docs`?")
  if (asks.length) return { text: plain(askText(asks[asks.length - 1]!.item)), kind: "ask", ts };
  if (chat?.turn?.resumed) return { text: liveWorkStatus(chat.turn), kind: "live", ts };
  const liveStart = threadLiveStartedAt(chat);
  if (liveStart !== null) return { text: t("thread.working", { name, time: liveSpan((nowMs - liveStart) / 1000) }), kind: "live", ts };
  if (said && (said.kind === "assistant" || said.kind === "user" || said.kind === "splitTask")) {
    const summary = said.kind !== "splitTask" && swarmPreview(row.title, said.text, said.kind === "assistant");
    if (summary) return { text: summary, kind: "said", ts };
    const text = plain(said.kind === "splitTask" ? said.task : said.text);
    if (text) return { text: t("thread.said", { name: said.kind === "user" ? t("thread.you") : name, text }), kind: "said", ts };
  }
  // Hermes' preview is the thread's first user row: the bot's task in a thread the bot opened
  const summary = row.preview && swarmPreview(row.title, row.preview, false);
  if (summary) return { text: summary, kind: "said", ts };
  const preview = row.preview ? plain(row.preview) : "";
  if (preview) return { text: t("thread.said", { name: row.split ? name : t("thread.you"), text: preview }), kind: "said", ts };
  return { text: threadEmptyText(chat), kind: "none", ts };
}

/** The rows a bot's tree shows: the first THREADS_SHOWN (every one after "Show N more"), and the open thread wherever
 *  it is. */
export function shownThreads(rows: ThreadRow[], openThread: string | null, all: boolean): ThreadRow[] {
  return all || rows.length <= THREADS_SHOWN ? rows : rows.filter((r, i) => i < THREADS_SHOWN || r.thread === openThread);
}

/** The thread of `bot` open in the chat, if any. */
const openThreadOf = (state: AppState, bot: string) => (state.ui.view === "chat" && state.selectedBot === bot ? state.ui.thread : null);

/** Unread answers in the threads of `bot` that its tree does not show (past "Show N more"). Its bot row and the
 *  "Show N more" line count them, so every answer in the Dock or taskbar count has a row that shows it. */
export function hiddenThreadUnread(state: AppState, bot: string, all: boolean): number {
  const rows = state.threads[bot] ?? [];
  const shown = new Set(shownThreads(rows, openThreadOf(state, bot), all).map((r) => r.thread));
  return rows.reduce((n, r) => (shown.has(r.thread) ? n : n + (state.unread[threadKey(bot, r.thread)] ?? 0)), 0);
}

/** A speech bubble, the thread's own mark. */
function Bubble() {
  return (
    <svg className="th-bub" width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
      <path d="M3.2 2.5h9.6a1.7 1.7 0 0 1 1.7 1.7v5.6a1.7 1.7 0 0 1-1.7 1.7H7.4L4.5 13.8v-2.3H3.2a1.7 1.7 0 0 1-1.7-1.7V4.2a1.7 1.7 0 0 1 1.7-1.7Z" fill="none" stroke="currentColor" strokeWidth="1.25" strokeLinejoin="round" />
    </svg>
  );
}

/** Under a bot whose thread.list failed after its retries: one quiet line, its rows (if any) kept above it, and Retry
 *  that reads the list again (owner, 2026-12-12: a line with Retry, no spinner, nothing else). */
export function ThreadsFailed({ bot, name }: { bot: string; name: string }) {
  const s = useStore();
  return (
    <div className="th-fail" role="status" data-testid={`threads-failed-${bot}`}>
      <span>{t("thread.listFailed")}</span>
      <span aria-hidden="true"> · </span>
      <button type="button" className="th-fail-retry" onClick={() => void s.retryThreads(bot)} title={t("thread.listRetryTip", { name })} data-testid={`threads-retry-${bot}`}>
        {t("thread.listRetry")}
      </button>
    </div>
  );
}

/** A bot's threads (nothing when it has none). `all`: "Show N more" was pressed (the sidebar holds it, so the bot
 *  row knows which threads are out of view). */
export function ThreadTree({ bot, id, all, onAll }: { bot: string; id: string; all: boolean; onAll: (all: boolean) => void }) {
  const s = useStore();
  const rows = s.threads[bot] ?? [];
  // a working thread's "· 2m 05s" counts to the second (read before any return: the tree stays mounted from 0 threads to 1)
  // a finished thread's done mark lapses after DONE_MARK_MS: a slow tick while one shows
  const busy = rows.some((r) => threadHasLiveWork(s.chats[threadKey(bot, r.thread)]));
  const nowMs = useNow(busy, 1_000);
  // one wake-up when the next unseen mark lapses, no tick
  const ends = rows.map((r) => { const c = s.chats[threadKey(bot, r.thread)]; return threadHasLiveWork(c) ? null : markEnd(c?.lastDone, nowMs); });
  useWakeAt(ends.reduce<number | null>((a, e) => (e !== null && (a === null || e < a) ? e : a), null));
  const name = s.bots.find((b) => b.name === bot)?.display_name ?? bot;
  const remote = !!s.bots.find((b) => b.name === bot)?.host;
  const openThread = openThreadOf(s, bot);
  // the open thread stays in view even when it is past the first five
  const shown = shownThreads(rows, openThread, all);
  // the pull request each thread produced (rule 40): rows in view are read, and their mark follows the answers
  const tree = useRef<HTMLUListElement>(null);
  const prs = useThreadPrs();
  useRowsInView(tree, bot, shown.map((r) => r.thread).join("\n"));
  if (!rows.length) return null;
  const hidden = rows.length - shown.length;
  const more = hidden > 0 || (all && rows.length > THREADS_SHOWN);
  const hiddenUnread = hiddenThreadUnread(s, bot, all);
  return (
    <ul ref={tree} className="th-tree" role="group" id={id} aria-label={t("thread.list", { name })} data-testid={`threads-${bot}`}>
      {shown.map((r, i) => {
        const st = rowStatus(s, bot, r);
        const title = r.title || t("thread.untitled");
        const displayTitle = threadDisplayTitle(title);
        const last = i === shown.length - 1 && !more;
        const pv = rowPreview(s, bot, r, nowMs);
        // the turn that ended while the person looked elsewhere: ✓ and its length (or ! stopped / failed) in the time's place
        const done = st === "needs_you" || st === "running" || st === "waiting" ? null : doneMark(s.chats[threadKey(bot, r.thread)], nowMs);
        const ts = pv.ts;
        const pr = shownPrs(s.chats[threadKey(bot, r.thread)]?.items, prs.get(bot, r.thread))[0];
        // answers the person has not read (the Dock or taskbar counts them): a count as the bot row shows one; an open
        // question takes its place, as on the bot row (the amber mark says it)
        const unread = st === "needs_you" ? 0 : (s.unread[threadKey(bot, r.thread)] ?? 0);
        const label = pr ? `${t("thread.linkOpen", { title })} · ${prMarkText(pr)}` : t("thread.linkOpen", { title });
        return (
          <li
            key={r.thread}
            role="treeitem"
            aria-level={2}
            aria-selected={openThread === r.thread}
            className={`th-row${last ? " th-last" : ""}${openThread === r.thread ? " on" : ""}${unread > 0 ? " unread" : ""}`}
            data-state={st}
            data-thread={r.thread}
            data-testid={`thread-row-${r.thread}`}
          >
            <span className="th-branch" aria-hidden="true" />
            <button
              type="button"
              className={pv.text ? "th-open" : "th-open th-title-only"}
              onClick={() => void s.openThread(bot, r.thread)}
              aria-label={unread > 0 ? `${label} · ${t("thread.unread", { n: unread })}` : label}
              // Expose the original when the visible title has been shortened.
              onMouseEnter={(e) => {
                const el = e.currentTarget.querySelector<HTMLElement>(".th-title");
                e.currentTarget.title = displayTitle !== title || (el && el.scrollWidth > el.clientWidth) ? title : "";
              }}
              data-testid="thread-open"
            >
              <span className="th-ic" data-testid="thread-icon">
                <Bubble />
                <StatusGlyph status={st} />
                {/* opened by the bot from its main chat (P2-9): its face, small, on the bubble's top corner */}
                {r.split && (
                  <span className="th-by" role="img" aria-label={t("thread.byBot", { name })} title={t("thread.byBot", { name })} data-testid="thread-by-bot">
                    <Avatar bot={bot} size={10} />
                  </span>
                )}
              </span>
              <span className="th-title">{displayTitle}</span>
              {/* who works in it: ONE mark, in the time's place while it shows (the first harness out; the tooltip names
                  them all, the thread's chat shows each), so the title keeps its room at the sidebar's default width */}
              <span className="th-harness">
                <HarnessStack items={threadHarness(s.chats[threadKey(bot, r.thread)])} size={12} max={1} more={false} />
              </span>
              {done ? (
                <DoneMark done={done} testId="thread-done" slotId="thread-time" className="th-time" />
              ) : ts > 0 && (
                <span className="th-time" data-testid="thread-time">
                  {shortTime(ts, nowMs)}
                </span>
              )}
              {pv.text && (
                <span className={`th-sub th-sub-${pv.kind}`} data-testid="thread-sub">
                  {pv.text}
                </span>
              )}
              {pr && <PrMark pr={pr} remote={remote} />}
              {unread > 0 && (
                <span className="badge th-unread" data-testid="thread-unread" aria-hidden="true">
                  {unread}
                </span>
              )}
              <span className="th-go" aria-hidden="true" data-testid="thread-go">
                <svg width="10" height="10" viewBox="0 0 10 10">
                  <path d="M3.8 2.2 6.6 5 3.8 7.8" fill="none" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
              </span>
            </button>
            <RemoveThreadButton bot={bot} row={r} status={st} />
          </li>
        );
      })}
      {more && (
        <li role="none" className="th-row th-more th-last">
          <span className="th-branch" aria-hidden="true" />
          <button
            type="button"
            className="th-open"
            onClick={() => onAll(!all)}
            aria-expanded={all}
            aria-label={hiddenUnread > 0 ? `${t("thread.more", { n: hidden })} · ${t("thread.unread", { n: hiddenUnread })}` : undefined}
            data-testid="thread-more"
          >
            <span className="th-title">{all ? t("thread.less") : t("thread.more", { n: hidden })}</span>
            {hiddenUnread > 0 && (
              <span className="badge th-unread th-more-unread" data-testid="thread-more-unread" aria-hidden="true">
                {hiddenUnread}
              </span>
            )}
          </button>
        </li>
      )}
    </ul>
  );
}

// A Space can show two profiles with the same stored session id. Bind consent to
// the full row and connection, and check the live store even between render frames.
function archiveTarget(s: AppState, bot: string, row: ThreadRow, status: ThreadStatus, server = serverMode()) {
  const owners = s.bots.filter((b) => b.name === bot);
  const owner = owners[0];
  if (!owner || owners.length !== 1 || owner.status === "offline" || !bot || !row.thread || row.pending ||
      s.conn !== "open" || !s.ownerScopeSettled || s.threadsFailed[bot] ||
      (server.mode === "remote" && !server.host) || (bot.includes(":") && !owner.host) ||
      (owner.host && (!owner.host.host || !owner.host.peer || !bot.startsWith(`${owner.host.peer}:`)))) return null;
  return JSON.stringify([s.connectionId, s.ownerScope, server, owner.host, bot, row.thread, row.started_at, row.cwd, row.title, status]);
}

export function RemoveThreadButton({ bot, row, status }: { bot: string; row: ThreadRow; status: ThreadStatus }) {
  const s = useStore();
  const target = archiveTarget(s, bot, row, status, useServerMode());
  if (!target) return null;
  return <ArchiveTrigger key={target} target={target} bot={bot} row={row} status={status} />;
}

function ArchiveTrigger({ target, bot, row, status }: { target: string; bot: string; row: ThreadRow; status: ThreadStatus }) {
  const [at, setAt] = useState<DOMRect | null>(null);
  const title = `${row.title || t("thread.untitled")} · ${bot}`;
  const confirm = async () => {
    const store = getStore();
    const now = store.getState();
    const rows = now.threads[bot]?.filter((r) => r.thread === row.thread);
    if (rows?.length !== 1 || archiveTarget(now, bot, rows[0]!, rowStatus(now, bot, rows[0]!)) !== target) {
      setAt(null);
      return;
    }
    try {
      await store.actions.removeThread(bot, row.thread);
    } catch (e) {
      const message = t("thread.removeFailed", { error: e instanceof Error ? e.message : String((e as { message?: string })?.message ?? e) });
      store.actions.systemNote(message, bot);
      return message;
    }
  };
  return (
    <>
      <button
        type="button"
        className="th-x"
        aria-label={t("thread.remove", { title })}
        title={t("thread.remove", { title })}
        data-testid="thread-x"
        onClick={(e) => setAt(e.currentTarget.getBoundingClientRect())}
      >
        <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true">
          <path d="M2.5 2.5 7.5 7.5M7.5 2.5 2.5 7.5" fill="none" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" />
        </svg>
      </button>
      {at && (
        <ConfirmRemove
          at={at}
          subject={`${bot} · ${row.title || t("thread.untitled")}`}
          running={status === "running" || status === "needs_you"}
          waiting={status === "waiting"}
          onCancel={() => setAt(null)}
          onConfirm={confirm}
        />
      )}
    </>
  );
}
