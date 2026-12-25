// A coding agent stopped on its permission dialog or a choice menu, read off its terminal's screen: Claude Code's
// "Do you want to proceed? ❯ 1. Yes … 4. No" and Codex's "Would you like to run the following command? › 1. Yes,
// proceed (y) …". Pure: the caller hands it the screen's visible lines (top to bottom) and the program in front.
//
// Only a dialog at the bottom of the screen is live: after its last option at most a few lines follow, all of them
// the dialog's own key hints ("Esc to cancel · Tab to amend", "Press enter to confirm or esc to cancel"). One that
// output has pushed up (answered, then more printed) is history. A half-drawn frame (options without the hint line
// under them yet) is not a dialog either, and the debounce below holds a detection until a second read agrees.
// Any other program (a shell printing the same words) never counts.

export type ScreenAskKind = "approve" | "question";

export interface ScreenAsk {
  kind: ScreenAskKind;
  /** one line: "Bash command: touch probe.txt", "Edit notes.md", "$ touch probe.txt" */
  title: string;
  /** the option labels as numbered on screen, without their numbers or key hints */
  options: string[];
  /** the same dialog reads the same key (title and options) */
  key: string;
}

/** The programs whose dialogs are read. */
export const ASK_AGENTS: readonly string[] = ["claude", "codex"];

/** The dialog's options end at most this many lines above the screen's last line with text. */
const TAIL_MAX = 3;
/** How far above the options the title and question are looked for. */
const HEAD_MAX = 16;
const TITLE_MAX = 120;
/** The rows an option's name may take after its first: a long command in a narrow terminal. */
const WRAP_MAX = 12;

const OPTION = /^\s*([❯›>])?\s*(\d{1,2})\.\s+(.*\S)\s*$/;
/** a line under the options that is the dialog's key hints */
const HINT = /\b(esc|enter|confirm|cancel|navigate|tab to)\b/i;
/** a dialog's own question line: "Do you want to proceed?", "Would you like to run the following command?" */
const QUESTION_LEAD = /^(do you want|would you like)\b.*\?$/i;
const APPROVE = /^(do you want to (proceed|make this edit|create|run|allow|approve|fetch|delete|overwrite)|would you like to (run|make|apply|allow|grant|send input)|allow |approve )/i;
/** Codex's one approval that shows all it is about: the command, as `$ …` under this question. */
const CODEX_RUN = /^would you like to run the following command\?$/i;
/** the row Codex puts in place of what it left out of a tall command: "[… 43 lines] ctrl + a view all" */
const LEFT_OUT = /…\s*\+?\d+ (more )?lines?\b|\bctrl ?\+ ?a\b/i;
/** the solid rule above a Claude Code dialog (its dashed ones frame the command inside it) */
const RULE = /^[─━]{8,}$/;

const clip = (s: string) => (s.length > TITLE_MAX ? `${s.slice(0, TITLE_MAX - 1)}…` : s);
/** "Yes, proceed (y)" -> "Yes, proceed"; "No (esc)" -> "No"; "Yes · auto mode handles…" -> "Yes" */
const label = (s: string) => s.replace(/\s+/g, " ").replace(/ · .*$/, "").replace(/\s+\((?:[a-z]|esc|enter|tab)\)$/i, "").trim();

/** The live dialog on this screen, or null. `agent` is the program in front (the row's agent, or the CLI its shell
 *  runs); anything but Claude Code or Codex reads null. Read from the bottom on demand so ordinary
 *  streaming output rules out a dialog without converting the whole xterm screen to strings. */
export function screenAsk(lines: Pick<readonly string[], "length" | "at">, agent: string | null | undefined): ScreenAsk | null {
  if (!agent || !ASK_AGENTS.includes(agent)) return null;
  // the last option: the lowest numbered line with at most TAIL_MAX hint lines (and blanks) under it
  let end = -1;
  let tail = 0;
  for (let y = lines.length - 1; y >= 0 && tail <= TAIL_MAX; y--) {
    const l = lines.at(y)!;
    if (!l.trim()) continue;
    if (OPTION.test(l)) {
      end = y;
      break;
    }
    if (!HINT.test(l)) return null;
    tail++;
  }
  // the key hints must be drawn: options with nothing under them are a frame still being drawn
  if (end < 0 || tail === 0) return null;
  // the options upward: numbered lines, with an option's wrapped lines (indented, no number) between them
  const opts: { n: number; text: string; sel: boolean; y: number }[] = [];
  let more: string[] = [];
  let cols: number[] = [];
  let y = end;
  for (; y >= 0; y--) {
    const l = lines.at(y)!;
    const m = OPTION.exec(l);
    if (m) {
      // past three rows more, only a name that goes on right under its own first word: ordinary output seldom does
      if (more.length > 3 && cols.some((c) => c !== l.indexOf(m[3]!, l.indexOf(`${m[2]}.`)))) return null;
      opts.unshift({ n: Number(m[2]), text: [m[3], ...more].join(" "), sel: !!m[1], y });
      more = [];
      cols = [];
      if (m[2] === "1") break;
      continue;
    }
    if (!l.trim() || !/^\s{3,}\S/.test(l) || more.length >= WRAP_MAX) return null;
    more.unshift(l.trim());
    cols.push(l.search(/\S/));
  }
  if (opts.length < 2 || opts[0].n !== 1 || opts.some((o, i) => o.n !== i + 1)) return null;
  if (opts.filter((o) => o.sel).length !== 1) return null;
  // the dialog's block above the options (up to its rule line), and its question: the lowest line in it that asks
  // (Claude Code puts it right above the options, Codex above its reason and command)
  const top = opts[0].y;
  const block: string[] = [];
  for (let k = top - 1; k >= Math.max(0, top - HEAD_MAX); k--) {
    const l = lines.at(k)!.trim();
    // Codex draws none: there it is a row of the command
    if (agent !== "codex" && RULE.test(l)) break;
    if (l) block.unshift(l);
  }
  // a known dialog phrase first ("Reason: Allow touch …?" under Codex's question is not the question), else the lowest
  // line ending in "?" (a question menu)
  const lastOf = (ok: (l: string) => boolean) => block.reduce((at, l, i) => (ok(l) ? i : at), -1);
  let qi = lastOf((l) => QUESTION_LEAD.test(l));
  if (qi < 0) qi = lastOf((l) => /\?$/.test(l));
  if (qi < 0) return null;
  const question = block[qi];
  const head = [...block.slice(0, qi), ...block.slice(qi + 1)];
  const options = opts.map((o) => label(o.text));
  // a dialog any of whose options would change the agent's rules or mode is an approval as a whole, whatever its
  // question says (Claude Code's plan-mode exit asks "Would you like to proceed?")
  const kind: ScreenAskKind = APPROVE.test(question) || options.some((o) => LASTING.test(o)) ? "approve" : "question";
  const title = clip(titleOf(agent, question, head));
  return { kind, title, options, key: `${title}\n${options.join("\n")}` };
}

/** The dialog's one line: what it asks about, in the agent's own words. */
function titleOf(agent: string, question: string, head: string[]): string {
  // "Do you want to make this edit to notes.md?" -> "Edit notes.md"; "Do you want to create notes.md?" -> "Create notes.md"
  const edit = /^do you want to make this edit to (.+)\?$/i.exec(question);
  if (edit) return `Edit ${edit[1]}`;
  const create = /^do you want to create (.+)\?$/i.exec(question);
  if (create) return `Create ${create[1]}`;
  if (agent === "codex") {
    // Codex shows the command it would run as "$ <command>"
    const cmd = head.find((l) => l.startsWith("$ "));
    if (cmd) return cmd;
    return question;
  }
  // Claude Code: the tool's header ("Bash command"), then its description, then the command between dashed rules
  const tool = head.find((l) => /^(bash command|edit file|create file|write file|read file|fetch|web ?fetch|web ?search|mcp|tool use)\b/i.test(l));
  if (tool) {
    const body = head.filter((l) => !/^[╌─]+$/.test(l) && !/^tip:/i.test(l) && l !== tool);
    // the command sits between two dashed rules: the line after the description
    const cmd = body.length > 1 ? body[1] : body[0];
    return cmd ? `${tool}: ${cmd}` : tool;
  }
  // a question menu: its question line, or the line above it when the question is a generic "Do you want to proceed?"
  return question;
}

/** Two reads at least this far apart must agree before a dialog counts. */
export const ASK_CONFIRM_MS = 300;

export interface AskRead {
  /** the dialog now counted, or null */
  live: ScreenAsk | null;
  /** a second read is due in this many ms to confirm a dialog first seen now */
  confirmIn?: number;
  /** true once, on the read that made a new dialog live */
  fresh?: boolean;
}

/** A dialog counts after two consecutive reads at least ASK_CONFIRM_MS apart show the same one (a half-drawn frame
 *  must not flash an ask), and stops counting on the first read that no longer shows it. */
export function createAskDebounce(gapMs = ASK_CONFIRM_MS) {
  let cand: { key: string; at: number } | null = null;
  let live: ScreenAsk | null = null;
  return {
    read(ask: ScreenAsk | null, now: number): AskRead {
      if (!ask) {
        cand = null;
        live = null;
        return { live };
      }
      if (live && live.key === ask.key) {
        live = ask;
        return { live };
      }
      live = null;
      if (cand && cand.key === ask.key) {
        const waited = now - cand.at;
        if (waited >= gapMs) {
          cand = null;
          live = ask;
          return { live, fresh: true };
        }
        return { live, confirmIn: gapMs - waited };
      }
      cand = { key: ask.key, at: now };
      return { live, confirmIn: gapMs };
    },
    reset() {
      cand = null;
      live = null;
    },
  };
}

// ---- a live numbered menu, read so it can be answered from Needs you -----------------------------------------------
// Rules from 2rami/kasaterm's prompt-menu reader (chat_view/parse.rs), written fresh: a menu counts only when exactly
// one option carries a live cursor mark (`❯`, `›` or `●`), there are at least two options written `N.` and white space
// (`1.1000` is a number, not an option), the numbers run from 1 without gaps, and the options span at most 4 rows each
// (an option's description lines). A line under the options that starts with a prompt mark and is not an option is a
// live prompt: the "menu" above it is output quoting one. The title is the first text line up to 6 rows above the
// options, the context the lines up to 16 rows above the title, back to a rule or the agent's own bullet.

export interface MenuOption {
  /** its number on screen */
  n: number;
  label: string;
  /** its description, the indented lines under it */
  note: string;
}

export interface ScreenMenu {
  title: string;
  context: string[];
  options: MenuOption[];
  /** the option the cursor is on (0-based) */
  cursor: number;
  /** its context goes back to the dialog's own top, so nothing of it is out of sight */
  whole: boolean;
  /** the screen row of the first option */
  row: number;
  /** the dialog's key hints under its options offer Esc (it can be dismissed) */
  esc: boolean;
  /** the same menu with the cursor on the same option reads the same key */
  key: string;
  /** the same menu wherever its cursor is reads the same `shape`: its context (what it is about), title and options
   *  with their notes */
  shape: string;
}

/** The terminal columns `s` takes: two for a wide character (Hangul, CJK, full-width forms, most emoji, as xterm's
 *  Unicode tables count them), none for a combining mark, one for the rest. A line's wrap is told by its columns, not
 *  its length: a Korean label that fills the line is half as long as the line is wide. */
export function columns(s: string): number {
  let n = 0;
  for (const ch of s) {
    const c = ch.codePointAt(0)!;
    if ((c >= 0x300 && c <= 0x36f) || (c >= 0x200b && c <= 0x200f) || c === 0xfe0f) continue;
    const wide =
      (c >= 0x1100 && c <= 0x115f) ||
      (c >= 0x2e80 && c <= 0x303e) ||
      (c >= 0x3041 && c <= 0x33ff) ||
      (c >= 0x3400 && c <= 0x4dbf) ||
      (c >= 0x4e00 && c <= 0x9fff) ||
      (c >= 0xa000 && c <= 0xa4cf) ||
      (c >= 0xac00 && c <= 0xd7a3) ||
      (c >= 0xf900 && c <= 0xfaff) ||
      (c >= 0xfe30 && c <= 0xfe4f) ||
      (c >= 0xff00 && c <= 0xff60) ||
      (c >= 0xffe0 && c <= 0xffe6) ||
      (c >= 0x1f300 && c <= 0x1f64f) ||
      (c >= 0x1f900 && c <= 0x1f9ff) ||
      (c >= 0x20000 && c <= 0x3fffd);
    n += wide ? 2 : 1;
  }
  return n;
}

/** How far above the last line a menu's options may start when no rule above them is found. */
const MENU_ROWS = 13;
const MENU_RULE = /^[─━—-]{8,}$/;
const MARKS = ["❯", "›", "●"];

function optionLine(line: string): { cur: boolean; n: number; label: string; rest: string } | null {
  let s = line.trim();
  if (s.startsWith("│") || s.startsWith("|")) s = s.slice(1).trimStart();
  let cur = false;
  const c = s.charAt(0);
  if (MARKS.includes(c)) {
    cur = true;
    s = s.slice(c.length).trimStart();
  }
  const m = /^(\d{1,3})\.(\s.*)$/.exec(s);
  if (!m) return null;
  let label = m[2]!.trim();
  if (label.endsWith("│") || label.endsWith("|")) label = label.slice(0, -1).trimEnd();
  // a description set off by more than one space after the name is not the name, but it is the option's: its note
  const cut = label.indexOf("  ");
  const rest = cut < 0 ? "" : label.slice(cut).trim();
  if (cut >= 0) label = label.slice(0, cut).trim();
  if (!label) return null;
  return { cur, n: Number(m[1]), label, rest };
}

/** The live numbered menu at the bottom of this screen, or null. Only for Claude Code and Codex. */
export function screenMenu(lines: readonly string[], agent: string | null | undefined): ScreenMenu | null {
  if (!agent || !ASK_AGENTS.includes(agent)) return null;
  let last = lines.length - 1;
  while (last >= 0 && !lines[last]!.trim()) last--;
  if (last < 0) return null;
  // where the menu's window starts: the nearest rule above the bottom, else MENU_ROWS rows up
  let start = Math.max(0, last - MENU_ROWS);
  for (let y = last; y >= Math.max(0, last - 30); y--) {
    if (MENU_RULE.test(lines[y]!.trim())) {
      start = y + 1;
      break;
    }
  }
  const opts: { cur: boolean; n: number; label: string; rest: string; y: number }[] = [];
  for (let y = start; y <= last; y++) {
    const o = optionLine(lines[y]!);
    if (o) opts.push({ ...o, y });
  }
  if (opts.length < 2 || opts.filter((o) => o.cur).length !== 1) return null;
  // a prompt mark under the last option that is not an option: a live prompt below quoted output
  for (let y = opts[opts.length - 1]!.y + 1; y <= last; y++) {
    let s = lines[y]!.trimStart();
    if (s.startsWith("│") || s.startsWith("|")) s = s.slice(1).trimStart();
    if ((s.startsWith("❯") || s.startsWith("›")) && !optionLine(lines[y]!)) return null;
  }
  if (opts.some((o, i) => o.n !== i + 1)) return null;
  if (opts[opts.length - 1]!.y - opts[0]!.y > opts.length * 4) return null;
  const first = opts[0]!.y;
  let title = "";
  let titleAt = first;
  // only the box character is a frame: a `|` at the end of a row is the command's pipe
  const text = (y: number) => lines[y]!.trim().replace(/^│\s*|\s*│$/g, "").trim();
  for (let y = first - 1; y >= Math.max(0, first - 6); y--) {
    const s = text(y);
    if (!s || /^[─—\-╭╰╮╯>❯›●╌]/.test(s)) continue;
    title = s;
    titleAt = y;
    break;
  }
  const width = Math.max(0, ...lines.map((l) => columns(l.trimEnd())));
  const options: MenuOption[] = opts.map((o, k) => {
    const end = k + 1 < opts.length ? opts[k + 1]!.y : Math.min(lines.length, o.y + 5);
    const numberCol = lines[o.y]!.search(/\d/);
    const more: string[] = [];
    for (let y = o.y + 1; y < end; y++) {
      const l = lines[y]!;
      const indent = l.length - l.trimStart().length;
      const s = l.trim();
      if (!s || indent <= numberCol || MENU_RULE.test(s)) break;
      more.push(s);
    }
    // a name that filled the line goes on in the next one (a long "Yes, and …" wraps); else they describe it
    if (more.length && columns(lines[o.y]!.trimEnd()) + 4 >= width) return { n: o.n, label: `${o.label} ${more.join(" ")}`, note: o.rest };
    return { n: o.n, label: o.label, note: [o.rest, ...more].filter(Boolean).join(" ") };
  });
  const context: string[] = [];
  let whole = false;
  for (let y = titleAt - 1; y >= (agent === "claude" ? 0 : Math.max(0, titleAt - 16)); y--) {
    // the rule over a Claude Code dialog starts in the first column; what the command itself draws is set in
    if (agent === "claude" && /^[─━]{8,}/.test(lines[y]!)) {
      whole = true;
      break;
    }
    const s = text(y);
    if (!s || /^[╌┄┈·]+$/.test(s)) continue;
    if (MENU_RULE.test(s) || /^[╭╰•⏺●❯›>⎿✻✢✽]/.test(s)) break;
    context.unshift(s);
  }
  // Codex draws no rule: the question over its command is the top, and a second question would be the command's own
  // words. The command ends right above the options, so a row passed over there for the title is a part of it.
  if (agent === "codex") {
    const rows = lines.slice(0, first).map((l) => l.trim());
    const asked = rows.findIndex((l) => QUESTION_LEAD.test(l));
    const under = rows.slice(asked + 1);
    whole =
      context.some((l) => CODEX_RUN.test(l)) &&
      rows.filter((l) => QUESTION_LEAD.test(l)).length === 1 &&
      under.some((l) => l.startsWith("$ ")) &&
      !under.some((l) => LEFT_OUT.test(l)) &&
      !rows.slice(titleAt + 1).some(Boolean);
  }
  const cursor = opts.findIndex((o) => o.cur);
  // what the dialog is about (the command, the file: its context, as the card shows it), its question and its options
  // with their notes: two dialogs that ask the same about another command are not the same menu
  const shape = [...context, title, ...options.map((o) => `${o.n}. ${o.label}${o.note ? ` — ${o.note}` : ""}`)].join("\n");
  const esc = lines.slice(opts[opts.length - 1]!.y + 1, last + 1).some((l) => /\besc\b/i.test(l));
  return { title, context, options, cursor, whole, row: first, esc, key: `${shape}\n@${cursor}${whole ? "" : " cut"}`, shape };
}

/** Options that change the agent's own rules, mode or what it may do from then on ("Yes, and always allow access to
 *  …", "Yes, and don't ask again for …", "Yes, allow all edits during this session", "Yes, and auto-accept edits",
 *  "Yes, clear context and auto-accept edits", "Yes, and allow example.com for this conversation", "Yes, and switch to
 *  auto mode", "No, keep planning"): any that mentions accepting, allowing, approving, always, not asking, a permission,
 *  a conversation, a session, a project, a mode or planning, or that begins "Yes, and" or "Yes, clear". */
const LASTING =
  /\b(accept|accepts|accepted|auto-accept|allow|allows|approve|approves|always|don['’]t ask|do not ask|never ask|from now on|permission|permissions|conversation|session|project|mode|modes|planning|all edits|switch to|bypass|remember|trust)\b|^\s*yes,\s*(and|clear)\b/i;
/** An option that keeps or leaves plan mode ("No, keep planning", "No, stay in plan mode"): the dialog is Claude Code's
 *  plan-mode exit, whose plain "Yes" leaves plan mode too, so none of its options is answered from the card. */
const PLAN = /\b(planning|plan mode)\b/i;
/** A dialog's title or context that says it is about a plan ("Ready to code?", "Here is Claude's plan:"): a question
 *  there is Claude Code's plan-mode exit, whose plain "Yes" leaves plan mode. */
const PLAN_ABOUT = /\bplan\b|\bready to code\b/i;
/** Options that ask for typed text ("No, and tell Codex what to do differently", "Type something.", "Chat about this",
 *  "Type here to tell Claude what to change"). */
const TYPED = /\b(tell (claude|codex|me) what|type something|type here|chat about this|something else|other\b)/i;
/** An approval's options the card may answer: a plain yes, no, proceed or cancel for this one request, or one that
 *  says it is for this once. Matched whole, before the words above: "Yes, allow once" says once. */
const ONCE = /^(yes|yes, proceed|proceed|yes, once|yes, run it|yes, just this once|just this once|yes, allow once|allow once|no|no, cancel|cancel|deny|reject)$/i;
/** A label without its key hint: "Yes, proceed (y)" -> "Yes, proceed". */
const bare = (s: string) => s.replace(/\s+\((?:[a-z]|esc|enter|tab|shift\+tab)\)$/i, "").trim();

/** Whether option `o` of a `kind` dialog is a once-only choice the Needs-you card may answer (else it is shown and
 *  answered in the terminal). Only an option positively recognised as once-only is: in an approval, a plain yes, no,
 *  proceed or cancel (ONCE); in a question, an option that neither changes the agent's rules nor asks for typed text.
 *  A question menu any of whose options (`all`) changes the agent's rules is an approval as a whole, and a plan-mode
 *  exit (an option about planning, or a question whose title or context, `about`, mentions a plan) has no option
 *  answered from the card. When unsure: not answerable. */
export function onceOnly(kind: ScreenAskKind, o: Pick<MenuOption, "label" | "note">, all: readonly Pick<MenuOption, "label" | "note">[] = [], about: readonly string[] = []): boolean {
  const lasting = (x: Pick<MenuOption, "label" | "note">) => LASTING.test(bare(x.label)) || LASTING.test(x.note);
  if ([o, ...all].some((x) => PLAN.test(x.label) || PLAN.test(x.note))) return false;
  const approve = kind === "approve" || all.some(lasting);
  if (!approve && about.some((l) => PLAN_ABOUT.test(l))) return false;
  if (approve && ONCE.test(bare(o.label)) && !LASTING.test(o.note) && !TYPED.test(o.note)) return true;
  if (approve || lasting(o) || TYPED.test(`${o.label} ${o.note}`)) return false;
  return true;
}

/** An option that refuses: it runs nothing, so it never waits. */
const refuses = (label: string) => /^(no|cancel|deny|reject)\b/i.test(label);

/** Whether option `label` allows something, so that the person must have seen all of the dialog first: any but a refusal
 *  in an approval, and a bare yes in a question too, since a dialog that is cut can read as one. */
export const allows = (kind: ScreenAskKind, label: string): boolean => !refuses(label) && (kind === "approve" || ONCE.test(bare(label)));

/** Whether only the terminal can take option `o` because this screen does not show all of its dialog. */
export const unseen = (kind: ScreenAskKind, m: ScreenMenu, o: MenuOption): boolean => !m.whole && allows(kind, o.label);

/** Whether the card may answer with option `o`: a once-only one that does not allow something the card cannot show. */
export const cardAnswers = (kind: ScreenAskKind, m: ScreenMenu, o: MenuOption): boolean =>
  onceOnly(kind, o, m.options, [m.title, ...m.context]) && !unseen(kind, m, o);

/** What the card shows of the dialog: its context, and in Codex's approval the line above the options too, where its
 *  command ends (anywhere else that line is the question). */
export const aboutOf = (kind: ScreenAskKind, m: ScreenMenu, agent: string | null | undefined): string[] =>
  agent === "codex" && (kind === "approve" || m.whole) ? [...m.context, m.title] : m.context;

/** Claude Code's folder-trust dialog ("Quick safety check: Is this a project you created or one you trust?"), whose
 *  options carry no numbers and whose first, focused option in 2.1.x is "No, exit": Enter there quits. */
export function trustDialog(lines: readonly string[], agent: string | null | undefined): boolean {
  if (agent !== "claude") return false;
  const text = lines.map((l) => l.trim());
  const asks = text.some((l) => /^(accessing workspace:|quick safety check:|do you trust the files in this folder\?)/i.test(l));
  const option = text.some((l) => /^[❯>]?\s*(\d\.\s*)?(yes, i trust this folder|yes, proceed|no, exit)\b/i.test(l));
  return asks && option;
}

/** Something on this screen waits for the person to pick: a permission dialog, a numbered menu or the trust dialog.
 *  Text typed now would answer it (or be typed into it). */
export function screenPicks(lines: readonly string[], agent: string | null | undefined): boolean {
  return !!screenAsk(lines, agent) || !!screenMenu(lines, agent) || trustDialog(lines, agent);
}

/** The keys that move a menu's cursor from row `from` to row `to`: the arrow keys as xterm sends them in the cursor
 *  mode the program set (application mode: `ESC O A`). Never a digit: in a multi-select question a digit toggles an
 *  option instead of moving to it. */
export function menuKeys(from: number, to: number, app: boolean): string {
  const n = to - from;
  const key = n > 0 ? (app ? "\x1bOB" : "\x1b[B") : app ? "\x1bOA" : "\x1b[A";
  return key.repeat(Math.abs(n));
}
