// The Needs-you panel's reading of the store: the selected bot's open questions (its main chat and its threads),
// the ones answered in this app run (they fold, as the chat card does), and the steps of a several-question ask. The answer state itself lives on the store's clarify item (`sending`,
// `draft`, `answer`), so the panel and the chat card always show the same thing.
import type { ClarifyAnswers, ClarifyQuestion } from "../lib/protocol";
import { askOpen, type AppState, type ChatItem, type ClarifyDraft, type ClarifyItem, type ClarifyPick } from "../state/store";
import { threadKey, type ThreadRow } from "../threads/types";
import { answerOf, EMPTY } from "../chat/cards/answers";
import { parseChoice } from "../chat/cards/choices";

export interface NeedAsk {
  /** The chat the ask is in: the bot's main chat or one of its threads (`fold:<bot>:<thread>`). */
  key: string;
  item: ClarifyItem;
  /** What the bot wrote just before the question (the store's `clarify-note-<id>` row), "" when nothing. */
  note: string;
  thread: ThreadRow | null;
}

/** The answered questions the panel keeps at most, folded under the open ones. */
export const ANSWERED_MAX = 10;

/** The clarify asks of `bot` and its threads that `keep` takes, newest first. */
function selectAsks(state: AppState, bot: string, keep: (items: ChatItem[], it: ClarifyItem) => boolean): NeedAsk[] {
  const places: [string, ThreadRow | null][] = [[bot, null], ...(state.threads[bot] ?? []).map((r): [string, ThreadRow] => [threadKey(bot, r.thread), r])];
  const out: NeedAsk[] = [];
  for (const [key, thread] of places) {
    const items = state.chats[key]?.items;
    if (!items) continue;
    for (const it of items) {
      if (it.kind !== "clarify" || !keep(items, it)) continue;
      const row = items.find((i) => i.kind === "assistant" && i.id === `clarify-note-${it.request_id}`);
      out.push({ key, item: it, note: row?.kind === "assistant" ? row.text.trim() : "", thread });
    }
  }
  return out.sort((a, b) => b.item.ts - a.item.ts);
}

/** The open questions of `bot` and its threads, newest first. */
export function selectNeeds(state: AppState, bot: string): NeedAsk[] {
  return selectAsks(state, bot, askOpen);
}

/** The questions of `bot` and its threads answered in this app run (the store holds an ask only from its
 *  `clarify.request`), newest first, at most `ANSWERED_MAX`: the panel folds each to "✓ question → answer". */
export function selectAnswered(state: AppState, bot: string): NeedAsk[] {
  return selectAsks(state, bot, (_, it) => it.answer !== undefined).slice(0, ANSWERED_MAX);
}

/** The questions of an ask: an interview's, or its one question. */
export function questionsOf(it: ClarifyItem): ClarifyQuestion[] {
  if (it.questions && it.questions.length > 1) return it.questions;
  return [{ qid: "q", question: it.question, choices: it.choices?.filter((c) => c.trim()), multi_select: !!it.multi }];
}

export const multiOf = (q: ClarifyQuestion) => !!q.multi_select && !!q.choices?.some((c) => c.trim());
export const EMPTY_DRAFT: ClarifyDraft = { picks: {}, done: [] };

/** The line still open: the first question not answered yet, or null once every line is answered. */
export function openLine(qs: ClarifyQuestion[], d: ClarifyDraft): ClarifyQuestion | null {
  return qs.find((q) => !d.done.includes(q.qid)) ?? null;
}

/** `qid` answered with `pick`: it folds, and the next open line opens. */
export function answerLine(d: ClarifyDraft, qid: string, pick: ClarifyPick): ClarifyDraft {
  return { picks: { ...d.picks, [qid]: pick }, done: d.done.includes(qid) ? d.done : [...d.done, qid] };
}

/** Change on a folded line: it opens again with its pick kept; the lines after it keep theirs. */
export function changeLine(d: ClarifyDraft, qid: string): ClarifyDraft {
  return { ...d, done: d.done.filter((x) => x !== qid) };
}

/** What goes to Hermes: each line's pick, as the chat card's Submit sends it, and no answer (null) for a line with
 *  none (Hermes' clarify reads null as skipped). A line reopened with Change keeps its pick, so it still counts. */
export function stepAnswers(qs: ClarifyQuestion[], d: ClarifyDraft): ClarifyAnswers {
  return Object.fromEntries(qs.map((q) => [q.qid, answerOf(d.picks[q.qid] ?? EMPTY, multiOf(q))]));
}

/** The choice the panel marks Recommended: the one Hermes marked, else the first (Hermes' clarify puts it first). */
export function recommendedAt(choices: string[]): number {
  const marked = choices.findIndex((c) => parseChoice(c).recommended);
  return marked >= 0 ? marked : choices.length > 1 ? 0 : -1;
}
