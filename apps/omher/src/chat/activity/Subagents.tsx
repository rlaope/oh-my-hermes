// The subagents of a fan-out in the chat: ONE card per delegate_task in the turn's activity, one row per subagent,
// updating in place from Hermes' subagent events. The head says how far it got ("Running · 1 of 2 done · 41s") over
// a bar of one segment per subagent; done: "Ran 2 subagents · 3m". Each row: who works (the harness's mark with the
// model maker on its corner, ringed while it runs), a short title for its task, its state and its own time; under it
// what it is doing now in plain words ("Reading bridge code"), its model and when it was last heard from. A row that
// went quiet for minutes says so instead of looking busy. A row opens to the whole task, its raw recent steps and its
// answer. The card's run name opens that run in Plans. Read-only: nothing here assigns, steers or stops a subagent.
// `SubagentLine` is the row alone, for any chat that shows subagents (SESSIONS too).
import { AV } from "../../ui/Avatar";
import { useRef, useState } from "react";
import type { AppState, ChatItem, Fanout, SubagentRow } from "../../state/store";
import { askOpen, botNames, chatTarget, getStore, subagentEnded, useStore } from "../../state/store";
import { ChatIcon, ChevronRight, LiveRing, ModelIcon, Spinner, Ticker } from "../../ui";
import { elapsed } from "../../app/time";
import { useClock } from "../../app/clock";
import { t } from "../../i18n";
import type { ChatRef } from "../../lib/runs";
import { modelName } from "../../runs/format";
import { pickRun } from "../../runs/pick";
import { useBotRuns } from "../../runs/live";
import { DiffView } from "./Work";
import { AgentChat } from "../../harness/AgentChat";
import { HarnessMark } from "../../harness/HarnessMark";
import { harness, harnessOf } from "../../harness/registry";
import { doing, doingText, isQuiet, lastHeard, progress, shortTitle } from "./subagentView";

export { fewWords } from "./subagentView";

const STATE_KEY = {
  queued: "sub.queued",
  running: "sub.running",
  thinking: "sub.thinking",
  done: "sub.done",
  failed: "sub.failed",
  cancelled: "sub.cancelled",
} as const;

/** A subagent's time: its own run time when it ended, else counted from when omher first heard of it. */
export const rowMs = (s: SubagentRow, now: number) => (s.seconds !== undefined ? s.seconds * 1000 : (s.endedAt ?? now) - s.startedAt);

/** Past this many subagents a card folds its finished rows into "+N done" (the rest stay on screen). */
export const FOLD_OVER = 6;

/** The rows a card draws open and the finished ones it folds: up to FOLD_OVER all open, in their order; past it the
 *  failed first, then the ones waiting on the person, then the ones still out, and every row that finished well
 *  (done, or cancelled) folded, in their order. */
export function foldRows(subs: SubagentRow[], waiting: Set<string>, max = FOLD_OVER): { open: SubagentRow[]; folded: SubagentRow[] } {
  if (subs.length <= max) return { open: subs, folded: [] };
  const rank = (s: SubagentRow) => (s.state === "failed" ? 0 : waiting.has(s.id) ? 1 : !subagentEnded(s) ? 2 : 3);
  const open = subs.filter((s) => rank(s) < 3).sort((a, b) => rank(a) - rank(b));
  return { open, folded: subs.filter((s) => rank(s) === 3) };
}

/** The subagents whose approval or question is open in `items` (an ask that names its subagent). */
export function waitingSubs(items: ChatItem[] | undefined): Set<string> {
  const out = new Set<string>();
  for (const it of items ?? []) if ((it.kind === "approval" || it.kind === "clarify") && it.subagent?.id && askOpen(items!, it)) out.add(it.subagent.id);
  return out;
}

/** "just now" under five seconds, else "12s ago". */
const ago = (ms: number) => (ms < 5000 ? t("time.nowShort") : t("sub.heard", { t: elapsed(ms, true) }));

export function SubagentLine({
  sub,
  now,
  live = true,
  waiting = false,
  onChat,
}: {
  sub: SubagentRow;
  now: number;
  live?: boolean;
  waiting?: boolean;
  /** Open this subagent's session as a chat (src/harness/AgentChat); the row then carries a quiet chat button. */
  onChat?: () => void;
}) {
  const ended = subagentEnded(sub);
  const [open, setOpen] = useState(false);
  // a row that was out when it mounted and has ended since: its check pops once (never on a chat that reopens)
  const wasOut = useRef(!ended);
  const fresh = ended && wasOut.current;
  const quiet = isQuiet(sub, now, live, waiting);
  // a turn that ended with the child still out and nothing more heard (the bridge dropped, the chat reopened); a
  // child whose ask is open waits on the person, and runs again once it is answered; one nothing moved for minutes
  // is quiet (Hermes may still bring it back)
  const state = !ended && !live ? "stopped" : !ended && waiting ? "waiting" : quiet ? "quiet" : sub.state;
  const busy = !ended && live && !waiting && !quiet;
  // its name and a short title for its task: "general-purpose · Read a.txt first line"; the whole task is in the
  // opened row
  const title = [sub.name, sub.goal ? shortTitle(sub.goal) : ""].filter(Boolean).join(" · ") || t("sub.untitled", { n: sub.index + 1 });
  const what = !ended && sub.step ? doing(sub.tool, sub.step) : null;
  const canOpen = !!(sub.goal || sub.steps?.length || (ended && sub.summary));
  // a CLI session's own subagent is that CLI's; anything else Hermes ran is a Hermes child on some model
  const who = harnessOf({ executor: sub.agent, model: sub.model ?? "hermes" });
  const whoLabel = [harness(who.harness).label, sub.model ? modelName(sub.model) : ""].filter(Boolean).join(" · ");
  const heard = now - lastHeard(sub);
  return (
    <div
      className={`sa-row s-${state}${open ? " open" : ""}${fresh ? " fresh" : ""}`}
      data-testid="subagent-row"
      data-state={state}
      data-sub={sub.id}
      data-agent={sub.agent}
    >
      {/* who works: the harness's mark (Hermes for its own children) with the model's maker on its corner, ringed
          while it runs; a check (or a cross) once it is back */}
      <span className="sa-face sa-mark" title={whoLabel} aria-label={whoLabel} role="img" data-testid="subagent-mark" data-harness={who.harness}>
        <LiveRing on={busy} size={AV.sm} gap={2} seed={sub.id}>
          <HarnessMark id={who.harness} size={20} />
        </LiveRing>
        {who.harness === "hermes" && sub.model && (
          <span className="sa-face-m">
            <ModelIcon model={sub.model} size={10} />
          </span>
        )}
        {ended && (
          <span className={`sa-face-end ${sub.state}`} aria-hidden="true">
            {sub.state === "done" ? "✓" : sub.state === "failed" ? "!" : "–"}
          </span>
        )}
      </span>
      <span className="sa-main">
        <span className="sa-topw">
          <button
            type="button"
            className="sa-top"
            aria-expanded={canOpen ? open : undefined}
            disabled={!canOpen}
            onClick={() => setOpen((v) => !v)}
            data-testid="subagent-open"
          >
            <span className="sa-goal" data-testid="subagent-goal">
              {title}
            </span>
            <span className={`sa-st ${state}`} data-testid="subagent-state">
              {state === "stopped"
                ? t("sub.stopped")
                : state === "waiting"
                ? t("sub.waiting")
                : state === "quiet"
                ? t("sub.quiet")
                : t(STATE_KEY[sub.state])}
            </span>
            <span className="sa-t" data-testid="subagent-time">
              {elapsed(rowMs(sub, now), live && !ended)}
            </span>
            {canOpen && (
              <span className="sa-chev" aria-hidden="true">
                <ChevronRight size={9} />
              </span>
            )}
          </button>
          {onChat && (
            <button type="button" className="sa-chat" onClick={onChat} aria-label={t("harness.openChat")} title={t("harness.openChat")} data-testid="subagent-chat">
              <ChatIcon size={13} />
            </button>
          )}
        </span>
        {!open && (ended ? sub.summary : sub.step) && (
          <span className={`sa-line${ended ? " result" : ""}`} data-testid="subagent-line">
            {ended ? (
              <span className="sa-line-t">{sub.summary}</span>
            ) : (
              // what it does now, in words; a step that cannot be put better stays its own code. A new step slides in
              <span className="sa-doing" data-testid="subagent-doing" data-raw={sub.step}>
                <Ticker text={what ? doingText(what) : sub.step!}>{what ? doingText(what) : <code>{sub.step}</code>}</Ticker>
              </span>
            )}
            {!ended && live && (
              <span className="sa-heard" data-testid="subagent-heard">
                {sub.model && <span className="sa-who">{modelName(sub.model)}</span>}
                {ago(heard)}
              </span>
            )}
          </span>
        )}
        {open && (
          <span className="sa-det" data-testid="subagent-detail">
            {sub.goal && (
              <span className="sa-sec">
                <span className="sa-sec-h">{t("sub.task")}</span>
                <span className="sa-task" data-testid="subagent-task">
                  {sub.goal}
                </span>
              </span>
            )}
            {!!sub.steps?.length && (
              <span className="sa-sec">
                <span className="sa-sec-h">{t("sub.recent")}</span>
                {sub.steps.map((s, i) =>
                  s.diff?.length ? (
                    <EditStep key={i} text={s.text} diff={s.diff} />
                  ) : (
                    <span key={i} className="sa-step" data-testid="subagent-step">
                      <code>{s.text}</code>
                    </span>
                  ),
                )}
              </span>
            )}
            {ended && sub.summary && (
              <span className="sa-sec">
                <span className="sa-sec-h">{t("sub.result")}</span>
                <span className="sa-ans" data-testid="subagent-answer">
                  {sub.summary}
                </span>
              </span>
            )}
            {sub.model && <span className="sa-model">{modelName(sub.model)}</span>}
          </span>
        )}
      </span>
    </div>
  );
}

/** A subagent's file edit: its line opens to the same diff a session's own edit shows. */
function EditStep({ text, diff }: { text: string; diff: NonNullable<NonNullable<SubagentRow["steps"]>[number]["diff"]> }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" className={`sa-step sa-edit${open ? " open" : ""}`} aria-expanded={open} onClick={() => setOpen((o) => !o)} data-testid="subagent-step">
        <code>{text}</code>
        <span className="sa-chev" aria-hidden>
          <ChevronRight size={9} />
        </span>
      </button>
      {open && <DiffView files={diff} />}
    </>
  );
}

/** The bot whose sessions hold the subagents of the chat `key`: the bot of a main chat, of a thread or of a folder
 *  chat (`fold:<bot>:<session>`). Null for a chat no listed bot is behind: a Claude Code or Codex session
 *  (`agent:<id>`) keeps its subagents in that agent's own files, which a read by goal does not reach, so its rows
 *  offer no "Open as chat" where they would only say the bot is unknown. */
export function subagentBot(s: AppState, key: string): string | null {
  const bot = chatTarget(key, botNames(s)).bot;
  return s.bots.some((b) => b.name === bot) ? bot : null;
}

/** The conversation a run link in the chat `key` is in: a dag run's short name means that conversation's run. */
export function linkFrom(s: AppState, key: string): ChatRef {
  const { bot, session } = chatTarget(key, botNames(s));
  return { bot, thread: session ?? null };
}

/** One subagent's own session as a chat, under its card. `chat` is the key of the chat the card is in: a thread's or
 *  a folder chat's is `fold:<bot>:<session>`, and the session is read from the bot that key is of (the bridge knows
 *  bots, not chat keys, and finds the subagent in that bot's sessions by its goal or its `[dag:run/node]` mark). */
export function SubagentChat({ chat, sub }: { chat: string; sub: SubagentRow }) {
  const s = useStore();
  const bot = subagentBot(s, chat);
  if (!bot) return null;
  return (
    <div className="sa-chatw" data-testid="subagent-chat-view">
      <AgentChat
        bot={bot}
        botName={s.bots.find((b) => b.name === bot)?.display_name}
        target={sub.dag ? { goal: `[dag:${sub.dag.run}/${sub.dag.node}]` } : { goal: sub.goal, since: Math.floor(sub.startedAt / 1000) - (sub.seconds ?? 0) - 120 }}
        title={sub.goal}
        facts={{ executor: sub.agent, model: sub.model }}
        running={!subagentEnded(sub)}
      />
    </div>
  );
}

/** `bot`: the key of the chat the card is in (the bot's name in its main chat, `fold:<bot>:<session>` in a thread or
 *  a folder chat). */
export function FanoutCard({ fan, live, bot }: { fan: Fanout; live: boolean; bot: string }) {
  const subs = fan.subs;
  const total = Math.max(fan.count, subs.length);
  const done = subs.filter(subagentEnded).length;
  const running = live && done < total;
  // the app's one clock (a quarter second): this card, the activity line above it and Plans read the same instant
  const now = useClock(running);
  // a row reads "waiting" while its own ask is open in this chat
  const store = useStore();
  const waiting = waitingSubs(store.chats[bot]?.items);
  // the fan-out's elapsed time: from its first subagent's start (one that ended with its own time began that long
  // before it ended, which can be before omher heard of it) to now, or to its last end; never less than its longest row
  const begun = Math.min(fan.startedAt, ...subs.map((s) => (s.seconds !== undefined && s.endedAt !== undefined ? s.endedAt - s.seconds * 1000 : s.startedAt)));
  const ends = subs.map((s) => s.endedAt ?? s.startedAt + rowMs(s, now));
  const span = elapsed(Math.max((running ? now : Math.max(begun, ...ends)) - begun, ...subs.map((s) => rowMs(s, now))), running);
  const failed = subs.filter((s) => s.state === "failed").length;
  const quiet = subs.filter((s) => isQuiet(s, now, live, waiting.has(s.id))).length;
  // every row still out waits on the person (its approval or question is open): the head says so, not "Running"
  const out = subs.filter((s) => !subagentEnded(s));
  const waits = running && out.length > 0 && out.length === total - done && out.every((s) => waiting.has(s.id));
  const bar = progress(subs, total, waiting, now, live);
  const run = subs.find((s) => s.dag)?.dag?.run ?? null;
  const from = linkFrom(store, bot);
  const open = () => getStore().actions.openRun(run ?? (fan.delegation ? `delegate:${fan.delegation}` : null), from);
  // the plan's own title, as its header in Plans says it ("Codex coexistence (live)"); the run's short name until
  // the runs are read
  const owner = subagentBot(store, bot);
  const runs = useBotRuns(owner ?? bot).runs;
  const plan = run && (pickRun(runs ?? [], run, from.thread, store.chats[from.bot]?.sessionId).run?.title || run);
  // one subagent's own session, opened in place under the card as a chat (Kami › that subagent › …)
  const [chat, setChat] = useState<SubagentRow | null>(null);
  // many subagents: the ones that need a look stay open, the finished ones fold into "+N done"
  const [unfold, setUnfold] = useState(false);
  const rows = foldRows(subs, waiting);
  return (
    <div
      className="sa-card"
      data-testid="fanout-card"
      data-state={running ? "running" : "done"}
      data-waiting={waits || undefined}
      data-failed={failed > 0 || undefined}
      data-delegation={fan.delegation}
    >
      <div className="sa-head">
        {waits ? (
          <span className="sa-ic waiting" aria-hidden="true" />
        ) : running ? (
          <Spinner size={10} label={t("ui.working")} />
        ) : (
          <span className={`sa-ic${failed ? " failed" : ""}`} aria-hidden="true" />
        )}
        <span className={`sa-sum${waits ? " waiting" : ""}`} data-testid="fanout-summary">
          {waits
            ? t("sub.waitingDone", { n: total, done, t: span })
            : running
            ? t("sub.runningDone", { n: total, done, t: span })
            : t(total === 1 ? "sub.ran1" : "sub.ranN", { n: total, t: span })}
          {/* a failure says so at once, not only once every subagent is back */}
          {failed > 0 && (
            <span className="sa-nfail" data-testid="fanout-failed">
              {` · ${t("sub.nfailed", { n: failed })}`}
            </span>
          )}
          {quiet > 0 && (
            <span className="sa-nquiet" data-testid="fanout-quiet">
              {` · ${t("sub.nquiet", { n: quiet })}`}
            </span>
          )}
        </span>
        {(run || fan.delegation) && (
          <button type="button" className="sa-open" onClick={open} data-testid="fanout-open" data-run={run ?? undefined} title={run ? t("plans.open", { name: run }) : undefined}>
            {plan ?? t("plans.tab")}
          </button>
        )}
      </div>
      {/* how far it got: one segment per subagent; a running one shimmers, a returned one fills */}
      {total > 1 && (
        <div
          className="sa-bar"
          role="progressbar"
          aria-label={t("sub.progress", { n: total, done: bar.done })}
          aria-valuemin={0}
          aria-valuemax={total}
          aria-valuenow={bar.done}
          data-testid="fanout-bar"
        >
          {bar.segs.map((s, i) => (
            <span key={i} className={`sa-seg ${s}`} data-seg={s} />
          ))}
        </div>
      )}
      <div className="sa-rows">
        {(unfold ? [...rows.open, ...rows.folded] : rows.open).map((s) => (
          <SubagentLine key={s.id} sub={s} now={now} live={live} waiting={waiting.has(s.id)} onChat={owner ? () => setChat(chat?.id === s.id ? null : s) : undefined} />
        ))}
        {rows.folded.length > 0 && (
          <button type="button" className="sa-more" aria-expanded={unfold} onClick={() => setUnfold((v) => !v)} data-testid="fanout-more">
            {unfold ? t("sub.lessDone") : t("sub.moreDone", { n: rows.folded.length })}
          </button>
        )}
      </div>
      {chat && <SubagentChat chat={bot} sub={chat} />}
    </div>
  );
}
