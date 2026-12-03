// How a turn's steps read as what the bot did, not as raw shell lines (activity details and the running line):
// consecutive steps of one tool fold into one row ("Checking the environment — 6 commands"), a terminal command that
// starts with a `# comment` reads as that comment (the bridge's `label`, as `browser_exec` does), and a failed step
// says its reason in one line and whether the turn carried on after it. A failed, stopped or running step never folds.
import { t, type Key } from "../../i18n";
import { parseAnsi } from "../../lib/ansi";
import type { Step } from "../../state/store";
import { COMPUTER_TOOL } from "./computerSteps";
import { isBrowserSentence } from "./browserSteps";
import { liveVerb, stepVerb } from "./verbs";

/** Tools whose steps never fold: their rows carry their own sentence, card, screenshot or dag parts. */
const SOLO = new Set(["delegate_task", "message_agent", "clarify", COMPUTER_TOOL]);

const foldable = (name: string) => !SOLO.has(name) && !isBrowserSentence(name);

/** A finished step that worked, with nothing of its own to open (a diff, dag parts, a late end). */
const quiet = (s: Step) => s.endedAt !== undefined && s.ok !== false && !s.stopped && !s.late && !s.dag?.length && !s.diff?.length && foldable(s.name);

export type Entry = { kind: "step"; step: Step } | { kind: "group"; steps: Step[]; label?: string };

/** The step rows: runs of 2+ quiet steps of one tool as one group each. A labelled step starts a new run (its label
 *  names the steps after it that have none); every other step stands alone. */
export function groupSteps(steps: Step[]): Entry[] {
  const out: Entry[] = [];
  let run: Step[] = [];
  const flush = () => {
    if (run.length > 1) out.push({ kind: "group", steps: run, ...(run[0].label ? { label: run[0].label } : {}) });
    else if (run.length === 1) out.push({ kind: "step", step: run[0] });
    run = [];
  };
  for (const s of steps) {
    if (!quiet(s)) {
      flush();
      out.push({ kind: "step", step: s });
      continue;
    }
    if (run.length && (run[0].name !== s.name || s.label)) flush();
    run.push(s);
  }
  flush();
  return out;
}

/** A group's own words: "Ran 6 commands", or its label and the count, "Checking the environment — 6 commands". */
export function groupTitle(name: string, n: number, label?: string): string {
  if (label) return t("act.grp.labeled", { label, count: t(name === "terminal" ? "act.cnt.cmd" : "act.cnt.step", { n }) });
  const key: Key | null =
    name === "terminal" ? "act.grp.cmd"
    : name === "read_file" || name === "web_extract" ? "act.grp.file"
    : name === "write_file" || name === "patch" ? "act.grp.edit"
    : name === "search_files" || name === "web_search" ? "act.grp.search"
    : null;
  return key ? t(key, { n }) : t("act.grp.other", { verb: stepVerb(name), n });
}

/** The running line for the turn's latest step, when it says more than "<verb> <path>": its label, or the run it
 *  belongs to and which one it is ("Checking the environment · #3", "Reading · #3"). A terminal step never shows its
 *  shell line here ("Running a command", "Running a command · #3"); null for another tool's first plain step. */
export function liveStepLabel(steps: Step[]): string | null {
  const last = steps[steps.length - 1];
  if (!last || !foldable(last.name)) return null;
  if (last.label) return last.label;
  let n = 1;
  let label: string | undefined;
  for (let i = steps.length - 2; i >= 0; i--) {
    const s = steps[i];
    if (s.name !== last.name || !quiet(s)) break;
    n += 1;
    if (s.label) {
      label = s.label;
      break;
    }
  }
  if (!label && n < 2) return last.name === "terminal" ? t("live.cmd") : null;
  return t("live.nth", { verb: label ?? (last.name === "terminal" ? t("live.cmd") : liveVerb(last.name)), n });
}

/** Steps that failed (a stop is not a failure). */
export const failedSteps = (steps: Step[]) => steps.filter((s) => s.ok === false && !s.stopped).length;

/** Words that mark the line of an error worth showing first. */
const ERRORISH = /\b(error|errors|fail|failed|failure|fatal|exception|denied|traceback|cannot|can't)\b|not found|no such/i;

/** The one line a failed step shows under its row: the first line that reads as an error, else the first line with
 *  text, without colour codes; "" when the text has none. */
export function whyLine(text: string): string {
  const plain = parseAnsi(text, 16_384).spans.map((s) => s.text).join("");
  const lines = plain.split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
  return lines.find((l) => ERRORISH.test(l)) ?? lines[0] ?? "";
}

/** What came after a failed step: the turn went on (a later step ran), or the turn ended right after it; nothing while
 *  it is still the latest step of a running turn. An estimate, worded softly. */
export function recovery(steps: Step[], i: number, live: boolean): "carried" | "unrecovered" | null {
  if (i < steps.length - 1) return "carried";
  return live ? null : "unrecovered";
}

/** Raw commands the details hide behind a group or a label: the count the "Show N raw commands" switch names. */
export function hiddenRaw(entries: Entry[]): number {
  const cmd = (s: Step) => s.name === "terminal" && !!s.detail;
  return entries.reduce((k, e) => k + (e.kind === "group" ? e.steps.filter(cmd).length : e.step.label && cmd(e.step) ? 1 : 0), 0);
}
