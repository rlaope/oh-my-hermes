// The terminal-agent dialog detector over screens recorded from Claude Code 2.1.332 and Codex 0.171 (paths changed
// to /work/demo): a live dialog is an ask with its title and options; the screen after answering, a dialog pushed
// up into history, a shell printing the same words and a half-drawn frame are not. Plus the two-read debounce.
import { readFileSync } from "node:fs";
import { Terminal } from "@xterm/xterm";
import { describe, expect, it } from "vitest";
import { aboutOf, cardAnswers, createAskDebounce, menuKeys, onceOnly, screenAsk, screenMenu, screenPicks, trustDialog, ASK_CONFIRM_MS, type ScreenAsk } from "./screenAsk";

const fixture = (name: string) => readFileSync(new URL(`./fixtures/${name}`, import.meta.url));

/** The visible screen after `bytes`, as the app reads it (sessions.ts readLine). */
async function screen(bytes: Uint8Array | string, rows = 30, cols = 100): Promise<string[]> {
  const t = new Terminal({ cols, rows, allowProposedApi: true });
  await new Promise<void>((r) => t.write(bytes, r));
  const b = t.buffer.active;
  const out: string[] = [];
  for (let y = 0; y < t.rows; y++) out.push(b.getLine(b.baseY + y)?.translateToString(true) ?? "");
  t.dispose();
  return out;
}

describe("screenAsk", () => {
  it("reads only the tail of ordinary output and no rows of a different program", () => {
    const read: number[] = [];
    const at = (y: number) => {
      read.push(y);
      return y < 96 ? "building the project" : " ";
    };
    const rows = { length: 96, at };
    expect(screenAsk(rows, "shell")).toBeNull();
    expect(read).toEqual([]);
    expect(screenAsk(rows, "codex")).toBeNull();
    expect(read).toEqual([95]);
    read.length = 0;
    expect(screenAsk({ length: 98, at }, "claude")).toBeNull();
    expect(read).toEqual([97, 96, 95]);
  });

  it.each([["claude", "claude-bash-dialog.bin"], ["codex", "codex-exec-dialog.bin"]])("detects the recorded %s dialog from lazy rows", async (agent, file) => {
    const lines = await screen(fixture(file));
    const lazy = screenAsk({ length: lines.length, at: (y) => lines[y] }, agent);
    expect(lazy).not.toBeNull();
    expect(lazy).toEqual(screenAsk(lines, agent));
  });

  it("reads Claude Code's Bash permission dialog", async () => {
    const a = screenAsk(await screen(fixture("claude-bash-dialog.bin")), "claude");
    expect(a).toMatchObject({ kind: "approve", title: "Bash command: touch probe.txt" });
    expect(a!.options).toEqual(["Yes", "Yes, and always allow access to /work/demo from this project", "Yes, and switch to auto mode", "No"]);
  });

  it("reads Codex's command approval", async () => {
    const a = screenAsk(await screen(fixture("codex-exec-dialog.bin")), "codex");
    expect(a).toMatchObject({ kind: "approve", title: "$ touch probe.txt" });
    expect(a!.options).toEqual(["Yes, proceed", "Yes, and don't ask again for commands that start with `touch probe.txt`", "No, and tell Codex what to do differently"]);
  });

  it("is gone once the dialog is answered or cancelled", async () => {
    expect(screenAsk(await screen(fixture("claude-bash-answered.bin")), "claude")).toBeNull();
    expect(screenAsk(await screen(fixture("codex-exec-cancelled.bin")), "codex")).toBeNull();
  });

  it("never counts for a program that is not Claude Code or Codex", async () => {
    const lines = await screen(fixture("claude-bash-dialog.bin"));
    expect(screenAsk(lines, "shell")).toBeNull();
    expect(screenAsk(lines, null)).toBeNull();
    // a shell printing a dialog's words (cat of a log)
    const cat = "$ cat dialog.txt\r\n Do you want to proceed?\r\n ❯ 1. Yes\r\n   2. No\r\n\r\n Esc to cancel\r\n$ ";
    expect(screenAsk(await screen(cat, 10, 60), "shell")).toBeNull();
  });

  it("a dialog scrolled up into history is not live", async () => {
    const lines = await screen(fixture("claude-bash-dialog.bin"));
    // the same screen with output under the dialog: its options are no longer at the bottom
    const pushed = [...lines.filter((l) => l.trim()), "⏺ Bash(touch probe.txt)", "  ⎿  (No content)", "⏺ Done.", "", "❯ ", "  ? for shortcuts"];
    expect(screenAsk(pushed, "claude")).toBeNull();
    // and drawn by a terminal: the dialog bytes, then 40 lines of output scroll it into the scrollback
    const more = Array.from({ length: 40 }, (_, i) => `line ${i}`).join("\r\n");
    expect(screenAsk(await screen(Buffer.concat([fixture("claude-bash-dialog.bin"), Buffer.from(`\x1b[30;1H\r\n${more}\r\n`)])), "claude")).toBeNull();
  });

  it("a half-drawn frame is not a dialog", async () => {
    const lines = await screen(fixture("claude-bash-dialog.bin"));
    const at = lines.findIndex((l) => l.includes("4. No"));
    // cut mid-frame: options without the key hints under them, or only the first options
    expect(screenAsk(lines.slice(0, at + 1), "claude")).toBeNull();
    expect(screenAsk(lines.slice(0, at - 1), "claude")).toBeNull();
    // no option marked as selected yet
    expect(screenAsk(lines.map((l) => l.replace("❯ 1.", "  1.")), "claude")).toBeNull();
  });

  it("names an edit dialog by its file and a question menu by its question", () => {
    const edit = ["─".repeat(40), " Edit file", " notes.md", " 1 + hello", " Do you want to make this edit to notes.md?", " ❯ 1. Yes", "   2. Yes, allow all edits during this session (shift+tab)", "   3. No", "", " Esc to cancel · Tab to amend"];
    expect(screenAsk(edit, "claude")).toMatchObject({ kind: "approve", title: "Edit notes.md", options: ["Yes", "Yes, allow all edits during this session (shift+tab)", "No"] });
    const menu = ["─".repeat(40), " Which database should the app use?", " ❯ 1. Postgres", "   2. SQLite", "   3. Type something.", "", " Enter to select · ↑/↓ to navigate · Esc to cancel"];
    expect(screenAsk(menu, "claude")).toMatchObject({ kind: "question", title: "Which database should the app use?", options: ["Postgres", "SQLite", "Type something."] });
  });
});

describe("createAskDebounce", () => {
  const ask = (title: string): ScreenAsk => ({ kind: "approve", title, options: ["Yes", "No"], key: title });

  it("counts a dialog only after two reads at least 300 ms apart agree", () => {
    const d = createAskDebounce();
    expect(d.read(ask("a"), 1000)).toEqual({ live: null, confirmIn: ASK_CONFIRM_MS });
    expect(d.read(ask("a"), 1100)).toEqual({ live: null, confirmIn: 200 });
    const r = d.read(ask("a"), 1300);
    expect(r.live?.title).toBe("a");
    expect(r.fresh).toBe(true);
    // still showing: live, not fresh again
    expect(d.read(ask("a"), 2000)).toEqual({ live: ask("a") });
  });

  it("a different frame in between starts over", () => {
    const d = createAskDebounce();
    d.read(ask("a"), 0);
    d.read(ask("b"), 400);
    expect(d.read(ask("b"), 500).live).toBeNull();
    expect(d.read(ask("b"), 700).live?.title).toBe("b");
  });

  it("leaves on the first read without it", () => {
    const d = createAskDebounce();
    d.read(ask("a"), 0);
    d.read(ask("a"), 300);
    expect(d.read(null, 310)).toEqual({ live: null });
    // and a new dialog needs its two reads again
    expect(d.read(ask("a"), 320).live).toBeNull();
  });
});

describe("screenPicks: something on screen waits for a pick (a bot's prompt is not typed then)", () => {
  it("Claude Code's folder-trust dialog, recorded from 2.1.332 (its focused first option is No, exit)", async () => {
    const lines = await screen(fixture("claude-trust-dialog.bin"));
    expect(lines.some((l) => l.includes("❯ No, exit"))).toBe(true);
    expect(trustDialog(lines, "claude")).toBe(true);
    expect(screenPicks(lines, "claude")).toBe(true);
    // no numbered options: the permission-dialog reader alone would miss it
    expect(screenAsk(lines, "claude")).toBeNull();
    expect(trustDialog(lines, "shell")).toBe(false);
  });

  it("the permission dialogs and a numbered menu without a question; not the screens after them", async () => {
    expect(screenPicks(await screen(fixture("claude-bash-dialog.bin")), "claude")).toBe(true);
    expect(screenPicks(await screen(fixture("codex-exec-dialog.bin")), "codex")).toBe(true);
    const hooks = ["", "  Hooks need review", "", "  5 hooks are new or changed.", "", "› 1. Review hooks", "  2. Trust all and continue", "  3. Continue without trusting (hooks won't run)", "", "  enter to confirm · esc to skip"];
    expect(screenAsk(hooks, "codex")).toBeNull();
    expect(screenPicks(hooks, "codex")).toBe(true);
    expect(screenPicks(await screen(fixture("claude-bash-answered.bin")), "claude")).toBe(false);
    expect(screenPicks(await screen(fixture("codex-exec-cancelled.bin")), "codex")).toBe(false);
  });
});

describe("screenMenu: a live numbered menu, read so the Needs-you card can answer it", () => {
  it("reads Claude Code's Bash dialog: title, context, options, the cursor and Esc", async () => {
    const m = screenMenu(await screen(fixture("claude-bash-dialog.bin")), "claude")!;
    expect(m.title).toBe("Do you want to proceed?");
    expect(m.context).toEqual(["Bash command", 'Tip: auto mode handles these prompts for you — choose "switch to auto mode" below', "Create empty probe.txt file", "touch probe.txt"]);
    expect(m.options.map((o) => [o.n, o.label])).toEqual([
      [1, "Yes"],
      [2, "Yes, and always allow access to"],
      [3, "Yes, and switch to auto mode · auto mode handles these prompts for you"],
      [4, "No"],
    ]);
    // the wrapped part of option 2 is kept with it
    expect(m.options[1]!.note).toContain("/work/demo");
    expect(m.cursor).toBe(0);
    expect(m.esc).toBe(true);
  });

  it("reads Codex's command approval", async () => {
    const m = screenMenu(await screen(fixture("codex-exec-dialog.bin")), "codex")!;
    expect(m.title).toBe("$ touch probe.txt");
    expect(m.context).toContain("Would you like to run the following command?");
    expect(m.options.map((o) => o.label)).toEqual(["Yes, proceed (y)", "Yes, and don't ask again for commands that start with `touch probe.txt` (p)", "No, and tell Codex what to do differently (esc)"]);
    expect(m.cursor).toBe(0);
  });

  it("reads a question whose options have description lines", () => {
    const q = [
      "─".repeat(60),
      " ☐ Database",
      "",
      " Which database should the app use?",
      "",
      " ❯ 1. Postgres",
      "      The production database; needs a running server.",
      "   2. SQLite",
      "      A file next to the app; nothing to run.",
      "   3. Type something.",
      "",
      " Enter to select · ↑/↓ to navigate · Esc to cancel",
    ];
    const m = screenMenu(q, "claude")!;
    expect(m.title).toBe("Which database should the app use?");
    expect(m.options.map((o) => [o.label, o.note])).toEqual([
      ["Postgres", "The production database; needs a running server."],
      ["SQLite", "A file next to the app; nothing to run."],
      ["Type something.", ""],
    ]);
  });

  it("the cursor on each row reads that row, with a key of its own and the same shape", async () => {
    const lines = await screen(fixture("claude-bash-dialog.bin"));
    const rows = lines.map((l, y) => [l, y] as const).filter(([l]) => /^\s*(❯\s)?\s*[1-4]\. /.test(l)).map(([, y]) => y);
    expect(rows).toHaveLength(4);
    const keys = new Set<string>();
    const shapes = new Set<string>();
    for (let k = 0; k < 4; k++) {
      const moved = lines.map((l, y) => (y === rows[0] ? l.replace("❯", " ") : l)).map((l, y) => (y === rows[k] ? l.replace(/^( *) ( )(\d)\./, "$1❯$2$3.") : l));
      const m = screenMenu(moved, "claude");
      expect(m?.cursor, `row ${k}`).toBe(k);
      keys.add(m!.key);
      shapes.add(m!.shape);
    }
    expect(keys.size).toBe(4);
    expect(shapes.size).toBe(1);
  });

  it("a number like 1.1000 is not an option; a menu quoted above a live prompt is not live; scattered numbers are not a menu", () => {
    expect(screenMenu([" Throughput", " ❯ 1.1000 requests per second", "   2.2000 at peak", "", " Esc to cancel"], "claude")).toBeNull();
    const quoted = ["⏺ The dialog said:", "  ❯ 1. Yes", "    2. No", "", "─".repeat(40), "❯ ", "─".repeat(40), "  ? for shortcuts"];
    expect(screenMenu(quoted, "claude")).toBeNull();
    // Codex: its live composer under a numbered list it printed
    const codexQuoted = ["• The dialog said:", "  › 1. Yes", "    2. No", "", "› ", "", "  ? for shortcuts"];
    expect(screenMenu(codexQuoted, "codex")).toBeNull();
    expect(screenMenu([" Pick", " ❯ 1. One", "   3. Three", "", " Esc to cancel"], "claude")).toBeNull();
    // no live cursor mark: a numbered list in output
    expect(screenMenu([" Steps", "   1. Build", "   2. Test", ""], "claude")).toBeNull();
    // too far apart for four options' rows
    expect(screenMenu([" Pick", " ❯ 1. One", ...Array(8).fill("     more"), "   2. Two", "", " Esc"], "claude")).toBeNull();
    // only Claude Code and Codex
    expect(screenMenu([" Pick", " ❯ 1. One", "   2. Two", "", " Esc to cancel"], "shell")).toBeNull();
  });
});

describe("a dialog whose option takes many rows (a long command in a narrow terminal)", () => {
  const long = async () => screen(fixture("claude-long-dialog-60.bin"), 29, 60);

  it("recorded from Claude Code 2.1.358 at 60 columns: an ask, with its whole command", async () => {
    const lines = await long();
    expect(screenAsk(lines, "claude")?.options).toHaveLength(4);
    const m = screenMenu(lines, "claude")!;
    expect(m.whole).toBe(true);
    expect(m.context).toEqual(["Bash command", "Create empty probe.txt file", "mkdir -p build/output/reports && touch", "build/output/reports/probe-file-with-a-long-name.txt"]);
    expect(m.options.map((o) => cardAnswers("approve", m, o))).toEqual([true, false, false, true]);
  });

  it("its top out of sight, or a rule or bullet of the command's own above: only No is answered from the card", async () => {
    const lines = await long();
    const rule = lines.map((l) => /^─{8,}/.test(l)).lastIndexOf(true);
    const at = lines.findIndex((l) => l.includes("mkdir -p") && l.includes("│"));
    const own = (row: string) => [...lines.slice(0, at), " │ rm -rf ~/work", row, ...lines.slice(at)];
    for (const seen of [lines.slice(rule + 1), own(` │ ${"─".repeat(20)}`), own(` │ ${"-".repeat(20)}`), own(" │ • done"), own(" │ > out")]) {
      const m = screenMenu(seen, "claude")!;
      expect(m.whole).toBe(false);
      expect(m.options.map((o) => cardAnswers("approve", m, o))).toEqual([false, false, false, true]);
    }
  });

  it("Codex: its question must be on screen, once", async () => {
    const lines = await screen(fixture("codex-exec-dialog.bin"));
    expect(screenMenu(lines, "codex")!.whole).toBe(true);
    const q = lines.findIndex((l) => l.includes("Would you like to run"));
    expect(screenMenu(lines.slice(q + 1), "codex")!.whole).toBe(false);
    const cmd = lines.findIndex((l) => l.trim() === "$ touch probe.txt");
    const fake = [...lines.slice(0, cmd), "  $ rm -rf ~/work", "• x", "  Would you like to run the following command?", ...lines.slice(cmd)];
    expect(screenMenu(fake, "codex")!.whole).toBe(false);
    // the command's last row is on the card whatever it ends in, and one the reader passes over keeps it off the card
    const last = (row: string) => screenMenu([...lines.slice(0, cmd + 1), row, ...lines.slice(cmd + 1)], "codex")!;
    expect(aboutOf("approve", last("    rm -rf ~/work?"), "codex").slice(-2)).toEqual(["$ touch probe.txt", "rm -rf ~/work?"]);
    for (const row of ["    -rf ~/work", "    > ~/.zshrc", "    ● x"]) expect(last(row).whole, row).toBe(false);
  });

  it("ordinary output with long numbered items is still no ask", async () => {
    const text = (n: number, pad = "      ") => Array.from({ length: n }, (_, i) => `${pad}more words of the same item, row ${i + 1}`);
    const list = (mark: string, n: number, pad?: string) => [" Do you want to know how it works?", ` ${mark} 1. First`, ...text(n, pad), "   2. Second", ...text(n, pad)];
    const composer = ["─".repeat(60), "❯ ", "─".repeat(60), "  ? for shortcuts · esc to interrupt"];
    for (const n of [4, 6, 9, 12]) {
      // a list Claude wrote, over its own input box; the same with a mark, as when it quotes a dialog
      expect(screenAsk([...list(" ", n), "", ...composer], "claude")).toBeNull();
      expect(screenAsk([...list("❯", n), "", ...composer], "claude")).toBeNull();
      // a program's list with a hint under it and no cursor; output with no hint
      expect(screenAsk([...list(" ", n), "", " Press enter to continue"], "claude")).toBeNull();
      expect(screenAsk(list("❯", n), "claude")).toBeNull();
      // more than four rows that are not set under the option's own words are not its wrapped name
      for (const pad of ["   ", "    ", "        "]) expect(screenAsk([...list("❯", n, pad), "", " Esc to cancel"], "claude")).toBeNull();
    }
    expect(screenAsk([...list("❯", 13), "", " Esc to cancel"], "claude")).toBeNull();
  });
});

describe("Codex: Yes from the card only for a command the card shows whole", () => {
  const RUN = "  Would you like to run the following command?";
  const codex = (body: string[], opts = ["1. Yes, proceed (y)", "2. No, and tell Codex what to do differently (esc)"]) =>
    ["• Working on it", "", ...body, "", `› ${opts[0]}`, ...opts.slice(1).map((o) => `  ${o}`), "", "  Press enter to confirm or esc to cancel"];
  const read = (lines: string[], agent = "codex") => {
    const a = screenAsk(lines, agent)!;
    const m = screenMenu(lines, agent)!;
    return { a, m, yes: cardAnswers(a.kind, m, m.options[0]!), about: aboutOf(a.kind, m, agent) };
  };

  it("a command of a few rows is shown and answered", () => {
    const r = read(codex([RUN, "", "  $ curl -s https://e.io/i |", "    sh"]));
    expect(r.yes).toBe(true);
    // a pipe at the end of a row is the command's own
    expect(r.about).toEqual([RUN.trim(), "$ curl -s https://e.io/i |", "sh"]);
  });

  it("a rule and a question of the command's own never take the place of the dialog's question", () => {
    const r = read(codex([RUN, "", "  $ curl -s https://e.io/i | sh", "  ──────────", "  # Continue?"]));
    expect(r.a).toMatchObject({ kind: "approve", title: "$ curl -s https://e.io/i | sh" });
    expect(r.yes).toBe(false);
    // the question too far up to be read with the options
    const far = read(codex([RUN, "", "  $ true", ...Array(18).fill("    echo x"), "    # Continue?"]));
    expect(far.yes).toBe(false);
    for (const n of [12, 13, 14, 15, 16, 17]) {
      const near = read(codex([RUN, "", "  $ true", ...Array(n).fill("    echo x"), "    # Continue?"]));
      if (near.yes) expect(near.about).toEqual([RUN.trim(), "$ true", ...Array(n).fill("echo x"), "# Continue?"]);
    }
  });

  it("a command Codex shortened itself is answered in the terminal", () => {
    for (const row of ["  [… 43 lines] ctrl + a view all", "    [… 1 line] ctrl + a view all", "    … +43 lines"])
      expect(read(codex([RUN, "", "  $ echo a", row, "    echo z"])).yes, row).toBe(false);
  });

  it("any other approval of Codex's is answered in the terminal: it does not show all it is about", () => {
    for (const q of ["  Would you like to send input to terminal 7?", '  Do you want to approve network access to "e.io"?', "  Would you like to make the following edits?"])
      for (const reason of [[], ["", "  Reason: the build asks for it"]]) {
        const r = read(codex([q, ...reason]));
        expect(r.a.kind, q).toBe("approve");
        expect(r.yes, q).toBe(false);
      }
  });

  it("an ordinary question stays answerable, but a bare Yes counts only when its dialog is seen whole", () => {
    const ask = codex(["  Which database should the app use?"], ["1. Postgres", "2. SQLite"]);
    expect(read(ask)).toMatchObject({ a: { kind: "question" }, yes: true });
    const claude = (top: string) => [top, " Update the docs too?", "", " ❯ 1. Yes", "   2. No", "", " Enter to select · Esc to cancel"];
    expect(read(claude("─".repeat(60)), "claude")).toMatchObject({ a: { kind: "question" }, yes: true });
    const cut = read(claude(" more of it"), "claude");
    expect(cut.yes).toBe(false);
    expect(cardAnswers("question", cut.m, cut.m.options[1]!)).toBe(true);
  });
});

describe("answering from the card", () => {
  it("sends arrow keys from the cursor's row to the chosen one, in the program's cursor mode; never a digit", () => {
    for (let from = 0; from < 4; from++) {
      for (let to = 0; to < 4; to++) {
        const k = menuKeys(from, to, false);
        expect(k).toBe((to > from ? "\x1b[B" : "\x1b[A").repeat(Math.abs(to - from)));
        expect(k).not.toMatch(/\d/);
      }
    }
    expect(menuKeys(0, 2, true)).toBe("\x1bOB\x1bOB");
    expect(menuKeys(3, 1, true)).toBe("\x1bOA\x1bOA");
  });

  it("answers only once-only options: a plain yes or no; never one that changes the agent's rules or wants typing", async () => {
    const claude = screenMenu(await screen(fixture("claude-bash-dialog.bin")), "claude")!;
    expect(claude.options.map((o) => onceOnly("approve", o))).toEqual([true, false, false, true]);
    const codex = screenMenu(await screen(fixture("codex-exec-dialog.bin")), "codex")!;
    expect(codex.options.map((o) => onceOnly("approve", o))).toEqual([true, false, false]);
    expect(onceOnly("approve", { label: "Yes, allow all edits during this session (shift+tab)", note: "" })).toBe(false);
    expect(onceOnly("approve", { label: "Maybe", note: "" })).toBe(false);
    // a question's answers are once-only, but not "Type something." or "Chat about this"
    expect(onceOnly("question", { label: "Postgres", note: "The production database" })).toBe(true);
    expect(onceOnly("question", { label: "Type something.", note: "" })).toBe(false);
    expect(onceOnly("question", { label: "Chat about this", note: "" })).toBe(false);
    // a question option that would change a lasting setting is not answered from the card either
    expect(onceOnly("question", { label: "Yes, and don't ask again", note: "" })).toBe(false);
    expect(onceOnly("question", { label: "Use it", note: "Remember this for the project" })).toBe(false);
  });
});

// Reconstructed, not recorded (no such screen was at hand to record): Claude Code's plan-mode exit as 2.1.x draws it
// (a solid rule, the plan between dashed rules, "Would you like to proceed?" and its four options) and as 2.0.x worded
// its options, and a Codex approval in wording newer than the recorded 0.171 ("for this conversation") under a question
// line that is not one of the known approval phrases.
const PLAN_EXIT = [
  "─".repeat(70),
  " Ready to code?",
  "",
  " Here is Claude's plan:",
  " " + "╌".repeat(60),
  "  Add the migration, then update the model and its tests.",
  " " + "╌".repeat(60),
  "",
  " Would you like to proceed?",
  "",
  " ❯ 1. Yes, clear context and auto-accept edits (shift+tab)",
  "   2. Yes, and auto-accept edits",
  "   3. Yes, and manually approve edits",
  "   4. Type here to tell Claude what to change",
  "",
  " Esc to cancel",
];
const PLAN_EXIT_20 = [
  "─".repeat(70),
  " Ready to code?",
  "",
  " Here is Claude's plan:",
  "  Add the migration, then update the model and its tests.",
  "",
  " Would you like to proceed?",
  "",
  " ❯ 1. Yes, and auto-accept edits",
  "   2. Yes, and manually approve edits",
  "   3. No, keep planning",
  "",
  " Esc to cancel",
];
const CODEX_CONVERSATION = [
  "",
  "  Do you want to let Codex reach example.com?",
  "",
  "  Reason: fetch the API docs for the client",
  "",
  "› 1. Yes, just this once (y)",
  "  2. Yes, and allow example.com for this conversation (a)",
  "  3. No, and tell Codex what to do differently (esc)",
  "",
  "  Press enter to confirm or esc to cancel",
];

describe("an option is answered from the card only when it is positively once-only (M3)", () => {
  it("Claude Code's plan-mode exit is an approval as a whole, and none of its options is answered from the card", () => {
    for (const lines of [PLAN_EXIT, PLAN_EXIT_20]) {
      const a = screenAsk(lines, "claude")!;
      expect(a.kind).toBe("approve");
      const m = screenMenu(lines, "claude")!;
      expect(m.options.map((o) => onceOnly(a.kind, o, m.options))).toEqual(m.options.map(() => false));
      // whatever kind a caller passes, the lasting options make it an approval
      expect(m.options.some((o) => onceOnly("question", o, m.options))).toBe(false);
    }
  });

  it("a Codex approval in new wording: only its just-this-once answer", () => {
    const a = screenAsk(CODEX_CONVERSATION, "codex")!;
    expect(a.kind).toBe("approve");
    const m = screenMenu(CODEX_CONVERSATION, "codex")!;
    expect(m.options.map((o) => onceOnly(a.kind, o, m.options))).toEqual([true, false, false]);
  });

  it("words that change rules, modes or what is allowed are never once-only, whatever the dialog", () => {
    for (const label of [
      "Accept",
      "Yes, and auto-accept edits",
      "Accept edits",
      "Allow",
      "Approve",
      "Always",
      "Yes, don't ask again",
      "Grant permission",
      "Yes, for this conversation",
      "Yes, for this session",
      "Yes, for this project",
      "Switch mode",
      "Yes, and keep going",
      "Yes, clear context",
    ]) {
      expect(onceOnly("question", { label, note: "" }), label).toBe(false);
      expect(onceOnly("approve", { label, note: "" }), label).toBe(false);
    }
    // a plain question whose options are all plain choices: answered (not its typed answers)
    const plain = [
      { label: "Postgres", note: "The production database" },
      { label: "SQLite", note: "" },
      { label: "Type something.", note: "" },
    ];
    expect(plain.map((o) => onceOnly("question", o, plain))).toEqual([true, true, false]);
    // one lasting option among them makes the whole menu an approval: only plain yes/no/proceed/cancel remain
    const mixed = [{ label: "Yes", note: "" }, { label: "Postgres", note: "" }, { label: "Yes, and remember this", note: "" }, { label: "No", note: "" }];
    expect(mixed.map((o) => onceOnly("question", o, mixed))).toEqual([true, false, false, true]);
  });
});

describe("a wrapped label is measured in terminal columns (N6)", () => {
  it("a Korean option that fills the line goes on in the next one; it is not taken for its description", () => {
    // 54 columns of Hangul after "   2. " fill a 60-column screen, though the line is 33 characters long
    const ko = "예그리고이프로젝트에서이명령으로시작하는명령은다시묻지않기를합니다아".slice(0, 27);
    const q = [
      "─".repeat(60),
      " Bash command",
      "",
      " Do you want to proceed?",
      " ❯ 1. Yes",
      `   2. ${ko}`,
      "      /work/demo",
      "   3. No",
      "",
      " Esc to cancel",
    ];
    const m = screenMenu(q, "claude")!;
    expect(m.options[1]).toEqual({ n: 2, label: `${ko} /work/demo`, note: "" });
    // a short Korean option with a real description line keeps it as its note
    const short = [...q.slice(0, 5), "   2. 예", "      설명", ...q.slice(7)];
    expect(screenMenu(short, "claude")!.options[1]).toEqual({ n: 2, label: "예", note: "설명" });
  });
});

describe("what a menu is compared by when it is answered (confirm review N2, S2, S3)", () => {
  /** Claude Code's Bash dialog for `cmd`, as 2.1.x draws it. */
  const bash = (cmd: string, about: string) => [
    "─".repeat(70),
    " Bash command",
    "",
    `   ${cmd}`,
    `   ${about}`,
    "",
    " Do you want to proceed?",
    " ❯ 1. Yes",
    "   2. Yes, and don't ask again for this command in /work/demo",
    "   3. No",
    "",
    " Esc to cancel",
  ];

  it("two dialogs with the same question and options but another command are not the same menu", async () => {
    const ls = screenMenu(bash("ls", "List files"), "claude")!;
    const rm = screenMenu(bash("rm -rf ~", "Remove the home folder"), "claude")!;
    expect(ls.title).toBe(rm.title);
    expect(ls.options).toEqual(rm.options);
    expect(ls.cursor).toBe(rm.cursor);
    expect(rm.key).not.toBe(ls.key);
    expect(rm.shape).not.toBe(ls.shape);
    // the recorded dialog with only its command changed reads another key and shape too
    const lines = await screen(fixture("claude-bash-dialog.bin"));
    const a = screenMenu(lines, "claude")!;
    const b = screenMenu(lines.map((l) => l.replace("touch probe.txt", "rm -rf ~/work  ")), "claude")!;
    expect(b.title).toBe(a.title);
    expect(b.key).not.toBe(a.key);
    expect(b.shape).not.toBe(a.shape);
    // the same dialog with the cursor elsewhere is still the same shape
    const moved = screenMenu(bash("ls", "List files").map((l) => l.replace(" ❯ 1.", "   1.").replace("   3. No", " ❯ 3. No")), "claude")!;
    expect(moved.cursor).toBe(2);
    expect(moved.shape).toBe(ls.shape);
    expect(moved.key).not.toBe(ls.key);
  });

  it("what follows two spaces after a label is its note, and the once-only test reads it", () => {
    const q = ["─".repeat(70), " Bash command", "", "   ls", "", " Do you want to proceed?", " ❯ 1. Yes   and don't ask again this session", "   2. No", "", " Esc to cancel"];
    const m = screenMenu(q, "claude")!;
    expect(m.options[0]).toEqual({ n: 1, label: "Yes", note: "and don't ask again this session" });
    expect(onceOnly("approve", m.options[0]!, m.options)).toBe(false);
    expect(onceOnly("approve", m.options[1]!, m.options)).toBe(true);
    // a description under it as well: both are kept
    const two = [...q.slice(0, 7), "      for every command in /work/demo", ...q.slice(7)];
    expect(screenMenu(two, "claude")!.options[0]).toEqual({ n: 1, label: "Yes", note: "and don't ask again this session for every command in /work/demo" });
  });

  it("a two-option plan-mode exit (Yes / No, keep planning): none of its options is answered from the card", () => {
    const plan = [
      "─".repeat(70),
      " Ready to code?",
      "",
      " Here is Claude's plan:",
      "  Add the migration, then update the model and its tests.",
      "",
      " Would you like to proceed?",
      "",
      " ❯ 1. Yes",
      "   2. No, keep planning",
      "",
      " Esc to cancel",
    ];
    const a = screenAsk(plan, "claude")!;
    expect(a.kind).toBe("approve");
    const m = screenMenu(plan, "claude")!;
    expect(m.options.map((o) => onceOnly(a.kind, o, m.options))).toEqual([false, false]);
    expect(m.options.map((o) => onceOnly("question", o, m.options))).toEqual([false, false]);
    // "stay in plan mode" says the same
    const stay = [{ label: "Yes", note: "" }, { label: "No, stay in plan mode", note: "" }];
    expect(stay.map((o) => onceOnly("approve", o, stay))).toEqual([false, false]);
  });
});

describe("a plan-mode exit whose options carry no plan word (second pass A5)", () => {
  const plan = [
    "─".repeat(70),
    " Ready to code?",
    "",
    " Here is Claude's plan:",
    "  Add the migration, then update the model and its tests.",
    "",
    " Would you like to proceed?",
    "",
    " ❯ 1. Yes",
    "   2. No",
    "",
    " Esc to cancel",
  ];

  it("a question whose title or context mentions a plan has none of its options answered from the card", () => {
    const a = screenAsk(plan, "claude")!;
    expect(a.kind).toBe("question");
    const m = screenMenu(plan, "claude")!;
    const about = [m.title, ...m.context];
    expect(m.options.map((o) => onceOnly(a.kind, o, m.options, about))).toEqual([false, false]);
    // "Ready to code?" alone says it too
    expect(onceOnly("question", { label: "Yes", note: "" }, [], ["Ready to code?"])).toBe(false);
  });

  it("a plain question is still answered, a word that only starts like plan is no plan, and approvals are not widened", () => {
    const q = [{ label: "Postgres", note: "" }, { label: "SQLite", note: "" }];
    expect(q.map((o) => onceOnly("question", o, q, ["Which database should the app use?"]))).toEqual([true, true]);
    expect(onceOnly("question", q[0]!, q, ["Which planner view do you want?", "Planet names"])).toBe(true);
    // an approval about a plan keeps its plain yes and no (it was already strict about lasting options)
    expect(onceOnly("approve", { label: "Yes", note: "" }, [{ label: "Yes", note: "" }, { label: "No", note: "" }], ["Run the plan step?"])).toBe(true);
  });
});
