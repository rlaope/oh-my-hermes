// How a turn's steps read as what the bot did, not as raw shell lines (activity details and the running line):
// consecutive steps of one tool fold into one row ("Checking the environment"), a terminal command that
// starts with a `# comment` reads as that comment (the bridge's `label`, as `browser_exec` does), and a failed step
// says its reason in one line and whether the turn carried on after it. A failed, stopped or running step never folds.
import { t, type Key } from "../../i18n";
import { parseAnsi } from "../../lib/ansi";
import type { Step } from "../../state/store";
import { fileName } from "../parts/mediaLines";
import { COMPUTER_TOOL, computerLine } from "./computerSteps";
import { browserLine, isBrowserSentence } from "./browserSteps";
import { liveVerb, stepVerb } from "./verbs";

/** Tools whose steps never fold: their rows carry their own sentence, card, screenshot or dag parts. */
const SOLO = new Set(["delegate_task", "message_agent", "clarify", COMPUTER_TOOL]);

const foldable = (name: string) => !SOLO.has(name) && !isBrowserSentence(name);

/** A finished step that worked, with nothing of its own to open (a diff, dag parts, a late end). */
const quiet = (s: Step) => s.endedAt !== undefined && s.ok !== false && !s.stopped && !s.late && !s.dag?.length && !s.diff?.length && foldable(s.name);

export type Entry = { kind: "step"; step: Step } | { kind: "group"; steps: Step[]; label?: string };

export function stepMs(step: Step, now: number): number | undefined {
  return step.durationMs ?? (step.untimed ? undefined : (step.endedAt ?? now) - step.startedAt);
}

/** A partial sum would understate a group's work. Individual rows can still show their own durations. */
export function groupMs(steps: Step[], now: number): number | undefined {
  let total = 0;
  for (const step of steps) {
    const ms = stepMs(step, now);
    if (ms === undefined) return;
    total += ms;
  }
  return total;
}

export interface FileLabel {
  name: string;
  folder?: string;
}

/** Keep the leaf first. Only different paths with the same leaf need a folder
 *  hint, even when a command splits their reads into separate groups. */
export function fileLabels(steps: Step[]): Map<Step, FileLabel> {
  const labels = new Map<Step, FileLabel>();
  const pathsBySuffix = new Map<string, Set<string>>();
  for (const step of steps) {
    if (step.name !== "read_file" && step.name !== "write_file" && step.name !== "patch") continue;
    const path = step.detail;
    // Diffs carry a summary of several files and their line counts. A clipped
    // preview can end in the middle of a directory. Keep both verbatim.
    if (step.diff?.length || !path || path.endsWith("…") || path.includes("://") || /[\\/]$/.test(path)) continue;
    const name = fileName(path);
    if (name === "." || name === "..") continue;
    const folder = path.slice(0, -name.length);
    const parent = fileName(folder.slice(0, -1)) + folder.slice(-1);
    for (const suffix of [name, parent + name]) {
      const paths = pathsBySuffix.get(suffix) ?? new Set<string>();
      paths.add(path);
      pathsBySuffix.set(suffix, paths);
    }
    if (folder) labels.set(step, { name, folder: parent });
  }
  for (const [step, label] of labels) {
    if (pathsBySuffix.get(label.name)!.size === 1) delete label.folder;
    else if (pathsBySuffix.get(label.folder + label.name)!.size > 1) label.folder = step.detail.slice(0, -label.name.length);
  }
  return labels;
}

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

/** A group's own title in the log, with no running tally. */
export function groupTitle(name: string, label?: string): string {
  if (label) return label;
  const key: Key | null =
    name === "terminal" ? "act.grp.cmd"
    : name === "read_file" ? "act.grp.file"
    : name === "web_extract" ? "act.grp.web"
    : name === "write_file" || name === "patch" || name === "lsp_rename" ? "act.grp.edit"
    : name === "search_files" || name === "web_search" ? "act.grp.search"
    : name === "skill_view" || name === "skill_use" ? "act.grp.skill"
    : null;
  return key ? t(key) : stepVerb(name);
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

/** Free-form labels can themselves contain a pasted command, path or URL.
 *  Fall back to the verb in the always-visible line. Details retain the masked label. */
export function headline(label?: string) {
  return label && !/(?:^|[\s"'=(])(?:[A-Za-z]:[\\/]|~?\/|\\\\)|:\/\/|&&|\|\||\$\(|[\x60\n\r]|^(?:git|cd|pnpm|npm|bash|sh|curl|python3?)\s/i.test(label) ? label : undefined;
}

/** The current verb, glyph and trail must agree when parallel calls finish out of order. */
export function activeStepIndex(steps: Step[]): number {
  for (let i = steps.length - 1; i >= 0; i--) {
    if (steps[i].endedAt === undefined && !steps[i].stopped) return i;
  }
  return -1;
}

/** Keep shell input, paths, queries and subagent prompts in the details. */
export function liveAction(steps: Step[]): string | null {
  const i = activeStepIndex(steps);
  if (i < 0) return null;
  const s = steps[i];
  if (s.name === "terminal") {
    // A label heads one consecutive run of successful commands.
    for (let j = i; j >= 0; j--) {
      const prev = steps[j];
      if (prev.name !== "terminal" || (j !== i && !quiet(prev))) break;
      if (prev.label) return headline(prev.label) ?? t("live.cmd");
    }
    return t("live.cmd");
  }
  if (s.name === COMPUTER_TOOL) return computerLine(s.action, s.detail, true);
  if (isBrowserSentence(s.name)) return browserLine(s.name, s.action, headline(s.detail) ?? "", true);
  return liveVerb(s.name);
}

/** A title may stand for its own group, never for unrelated work later in the turn. */
export function completedAction(steps: Step[]): string | null {
  const first = steps[0];
  if (!first?.label || first.name !== "terminal") return null;
  if (!steps.every((s, i) => s.name === first.name && quiet(s) && (i === 0 || !s.label))) return null;
  return headline(first.label) ?? null;
}

/** Show the latest distinct completed actions above the current one. The log
 *  keeps the complete chronology, including failures and parallel steps. */
export function recentActions(steps: Step[], current: string, limit = 2) {
  const recent: { id: string; name: string; title: string }[] = [];
  const active = steps[activeStepIndex(steps)];
  const seen = new Set([current]);
  for (let i = steps.length - 1; i >= 0 && recent.length < limit; i--) {
    const step = steps[i];
    if (!quiet(step)) continue;
    const name = step.name;
    if (!["read_file", "write_file", "patch", "lsp_rename", "terminal", "web_search", "search_files", "web_extract", "skill_view", "skill_use"].includes(name)) continue;
    // Walk back to the label of this run. A command finishing beside another
    // active command should never be mistaken for that active command.
    while (i > 0 && !steps[i].label && steps[i - 1].name === name && quiet(steps[i - 1])) i--;
    const label = name === "terminal" ? headline(steps[i].label) : undefined;
    if (!label && active?.name === name) continue;
    const title = groupTitle(name, label);
    if (!seen.has(title)) {
      seen.add(title);
      recent.unshift({ id: steps[i].id, name, title });
    }
  }
  return recent;
}

/** A delegate call contributes one displayed row per DAG part. Both counts
 *  use the same unit as the list. A stop does not count as a failure. */
const rowCount = (s: Step) => s.name === "delegate_task" && s.dag?.length ? s.dag.length : 1;
export const totalSteps = (steps: Step[]) => steps.reduce((n, s) => n + rowCount(s), 0);
export const failedSteps = (steps: Step[]) => steps.reduce((n, s) => n + (s.ok === false && !s.stopped ? rowCount(s) : 0), 0);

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

/** The same id follows a labelled command as later steps join its group. */
export function commandRows(entries: Entry[]): string[] {
  return entries.flatMap((e) => {
    if (e.kind === "group") {
      return e.steps[0].name === "terminal" && e.steps.some((s) => s.detail) ? [e.steps[0].id] : [];
    }
    return e.step.name === "terminal" && e.step.label && e.step.detail ? [e.step.id] : [];
  });
}

/** The bridge ends clipped previews with an ellipsis. Show the limit only
 *  when one of those commands is actually on screen. */
export function showsClippedCommand(entries: Entry[], previews: ReadonlyMap<string, boolean>): boolean {
  return entries.some((e) => e.kind === "group"
    ? e.steps[0].name === "terminal" && previews.get(e.steps[0].id) && e.steps.some((s) => s.detail.endsWith("…"))
    : e.step.name === "terminal" && e.step.detail.endsWith("…") && (!e.step.label || previews.get(e.step.id)));
}
