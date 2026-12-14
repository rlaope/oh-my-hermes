import { describe, expect, it } from "vitest";
import {
  AGENTS,
  draftFolder,
  dropRecent,
  folderChoices,
  folderName,
  INSTALL,
  isAgentId,
  lastPrintedLine,
  LAST_LINE_MAX,
  missingNote,
  parentPath,
  parseRecent,
  pushRecent,
  RECENT_MAX,
  recentFolders,
  rowModel,
  splitPaneName,
  termActivity,
  termDisplayTitle,
  termOscTitleLabel,
  terminalNote,
  termStatus,
  isNews,
  tildePath,
  type Recent,
  type SessionRec,
} from "./agents";
import { MockHost } from "./host";

describe("session agents", () => {
  it("is the fixed list of nine built-ins, the main tier first, matching the Rust allow-list", () => {
    expect(AGENTS.map((a) => a.id)).toEqual(["claude", "codex", "omo", "dsh", "omh", "pi", "omp", "grok", "opencode"]);
    expect(AGENTS.map((a) => a.label)).toEqual(["Claude Code", "Codex", "OmO", "DSH", "oh-my-hermes", "pi", "oh-my-pi", "Grok", "OpenCode"]);
    expect(AGENTS.filter((a) => a.main).map((a) => a.id)).toEqual(["claude", "codex", "omo"]);
    for (const a of AGENTS) expect(a.program).toBe(a.id);
  });

  it("opens claude, codex, omo, dsh, pi, omp, opencode and the six more ACP agents as chats, omh as a Hermes chat, grok as a terminal (same as the Rust list)", () => {
    expect(AGENTS.map((a) => [a.id, a.mode])).toEqual([
      ["claude", "chat"],
      ["codex", "chat"],
      ["omo", "chat"],
      ["dsh", "chat"],
      ["omh", "hermes"],
      ["pi", "chat"],
      ["omp", "chat"],
      ["grok", "terminal"],
      ["opencode", "chat"],
    ]);
    // the Terminal toggle says whether the terminal view continues the conversation or starts fresh
    expect(terminalNote("claude")).toMatch(/continuing this conversation/);
    expect(terminalNote("codex")).toMatch(/starts Codex fresh/);
    expect(terminalNote("omh")).toMatch(/new terminal/);
  });

  it("accepts ids, never a path or a command line (whether one may run is the shell's)", () => {
    for (const id of ["claude", "codex", "omo", "dsh", "omh", "pi", "omp", "grok", "opencode", "gemini", "qwen", "kimi", "copilot", "cline", "agy", "kilo"]) expect(isAgentId(id)).toBe(true);
    for (const bad of ["", "sh x", "/bin/sh", "claude --yolo", "Claude", " claude", "../claude", "a".repeat(40), null, 1, {}]) expect(isAgentId(bad)).toBe(false);
  });

  it("names folders on macOS and Windows", () => {
    expect(folderName("/home/k/code/oh-my-hermes")).toBe("oh-my-hermes");
    expect(folderName("/home/k/code/x/")).toBe("x");
    expect(folderName("C:\\Users\\k\\proj")).toBe("proj");
    expect(folderName("C:\\")).toBe("C:\\");
    expect(folderName("/")).toBe("/");
    expect(tildePath("/home/k/code", "/home/k")).toBe("~/code");
    expect(tildePath("/home/k2/code", "/home/k")).toBe("/home/k2/code");
    expect(tildePath("/home/k", "/home/k/")).toBe("~");
    expect(parentPath("~/code/x")).toBe("~/code");
    expect(parentPath("/x")).toBe("/");
    expect(parentPath("C:\\Users\\k\\proj")).toBe("C:\\Users\\k");
    expect(parentPath("x")).toBe("");
  });

  it("row model: folder as the title, agent and state below, live while running", () => {
    const base: SessionRec = { id: "s1", agent: "claude", cwd: "/home/k/app", startedAt: 1_700_000_000_000, status: "running", view: "terminal" };
    expect(rowModel(base)).toEqual({ title: "app", titleSource: "folder", folder: "app", sub: "Claude Code", live: true, needsYou: false, mark: null, over: false, ts: 1_700_000_000 });
    expect(rowModel({ ...base, status: "starting" })).toMatchObject({ sub: "Claude Code · Starting…", live: true });
    expect(rowModel({ ...base, status: "exited", exitCode: 0 })).toMatchObject({ sub: "Claude Code · Ended", live: false });
    expect(rowModel({ ...base, status: "exited", exitCode: null }).sub).toBe("Claude Code · Ended");
    expect(rowModel({ ...base, agent: "codex", status: "exited", exitCode: 2 }).sub).toBe("Codex · Ended · exit 2");
    expect(rowModel({ ...base, agent: "omp", status: "failed" }).sub).toBe("oh-my-pi · Could not start");
  });

  it("row model: two folders of the same name show their parent, a unique name stays alone", () => {
    const at = (id: string, cwd: string): SessionRec => ({ id, agent: "claude", cwd, startedAt: 1, status: "running", view: "chat" });
    const cwds = ["/home/k/work/web-app", "/home/k/oss/web-app", "/home/k/notes", "/home/k/work/web-app"];
    const ctx = { cwds, home: "/home/k" };
    expect(rowModel(at("a", cwds[0]), undefined, ctx)).toMatchObject({ title: "web-app", where: "~/work" });
    expect(rowModel(at("b", cwds[1]), undefined, ctx)).toMatchObject({ title: "web-app", where: "~/oss" });
    expect(rowModel(at("c", cwds[2]), undefined, ctx).where).toBeUndefined();
    // two sessions in the very same folder are not a clash of names
    expect(rowModel(at("d", "/home/k/notes"), undefined, { cwds: ["/home/k/notes", "/home/k/notes"], home: "/home/k" }).where).toBeUndefined();
    expect(rowModel(at("e", "C:\\a\\api"), undefined, { cwds: ["C:\\a\\api", "C:\\b\\api"], home: null }).where).toBe("C:\\a");
    expect(rowModel(at("f", cwds[0])).where).toBeUndefined();
  });

  it("row model: a named session shows its name on line 1 and the folder before the agent on line 2", () => {
    const base: SessionRec = { id: "s1", agent: "claude", cwd: "/home/k/web-app", startedAt: 1, status: "running", view: "chat" };
    // first message summary
    expect(rowModel({ ...base, promptTitle: "Fix the login redirect" })).toMatchObject({
      title: "Fix the login redirect",
      titleSource: "prompt",
      folder: "web-app",
      sub: "web-app · Claude Code",
    });
    // the agent's own title wins over the summary, the person's name over both
    expect(rowModel({ ...base, promptTitle: "Fix the login redirect", agentTitle: "OAuth redirect loop" }).title).toBe("OAuth redirect loop");
    expect(rowModel({ ...base, promptTitle: "a", agentTitle: "b", title: "Mine" })).toMatchObject({ title: "Mine", titleSource: "person" });
    // blank names do not count
    expect(rowModel({ ...base, title: "  ", agentTitle: "", promptTitle: "x" })).toMatchObject({ title: "x", titleSource: "prompt" });
    // the state follows the agent
    expect(rowModel({ ...base, promptTitle: "Fix it", status: "exited", exitCode: 0 }).sub).toBe("web-app · Claude Code · Ended");
    expect(rowModel({ ...base, agentTitle: "t", status: "starting" }).sub).toBe("web-app · Claude Code · Starting…");
    // a clash of folder names: the parent goes with the folder on line 2, not after the name
    const ctx = { cwds: ["/home/k/work/web-app", "/home/k/oss/web-app"], home: "/home/k" };
    const named = rowModel({ ...base, cwd: "/home/k/work/web-app", agentTitle: "OAuth fix" }, undefined, ctx);
    expect(named).toMatchObject({ title: "OAuth fix", sub: "web-app · ~/work · Claude Code" });
    expect(named.where).toBeUndefined();
    // while the name is still the folder, the parent stays after it and line 2 is the agent alone
    expect(rowModel({ ...base, cwd: "/home/k/oss/web-app" }, undefined, ctx)).toMatchObject({ title: "web-app", where: "~/oss", sub: "Claude Code" });
  });

  it("a missing agent's tooltip carries its install line, as text", () => {
    expect(missingNote("claude")).toBe("claude was not found on this computer · install: npm i -g @anthropic-ai/claude-code");
    expect(missingNote("codex")).toContain("npm i -g @openai/codex");
    expect(missingNote("codex")).toContain("bundled in the ChatGPT app is found too");
    // as each product's own docs give it: pi's npm package moved (the old one is deprecated), oh-my-pi's npm build
    // needs Bun (its installer does not), Grok has a one-line installer
    expect(missingNote("pi")).toBe("pi was not found on this computer · install: npm i -g --ignore-scripts @earendil-works/pi-coding-agent");
    expect(missingNote("omp")).toBe("omp was not found on this computer · install: curl -fsSL https://omp.sh/install | sh");
    expect(missingNote("grok")).toBe("grok was not found on this computer · install: curl -fsSL https://x.ai/cli/install.sh | bash");
    for (const a of AGENTS) expect(missingNote(a.id)).not.toMatch(/mariozechner|see .* docs|npm i -g @oh-my-pi/);
    // OpenCode's own docs (opencode.ai/v1/docs): the npm package is opencode-ai, its program `opencode`
    expect(missingNote("opencode")).toBe("opencode was not found on this computer · install: npm install -g opencode-ai");
    expect(Object.keys(INSTALL).sort()).toEqual(AGENTS.map((a) => a.id).sort());
  });

  it("row model of a chat: live only while a turn runs, needsYou while an approval waits (the line stays the agent)", () => {
    const chat: SessionRec = { id: "s2", agent: "codex", cwd: "/w/api", startedAt: 1, status: "running", view: "chat" };
    expect(rowModel(chat, { turn: false, needsYou: false })).toMatchObject({ live: false, needsYou: false, sub: "Codex" });
    expect(rowModel(chat, { turn: true, needsYou: false })).toMatchObject({ live: true, sub: "Codex" });
    expect(rowModel(chat, { turn: true, needsYou: true })).toMatchObject({ live: true, needsYou: true, sub: "Codex" });
    // an ended session never asks for anything
    expect(rowModel({ ...chat, status: "exited", exitCode: 0 }, { turn: true, needsYou: true })).toMatchObject({ live: false, needsYou: false, sub: "Codex · Ended" });
  });

  it("recent launches: newest first, one entry per folder, capped, malformed entries dropped", () => {
    let r = pushRecent([], { agent: "claude", cwd: "/a", at: 1 });
    r = pushRecent(r, { agent: "codex", cwd: "/b", at: 2 });
    r = pushRecent(r, { agent: "codex", cwd: "/a", at: 3 });
    expect(r.map((x) => `${x.agent}:${x.cwd}:${x.at}`)).toEqual(["codex:/a:3", "codex:/b:2"]);
    for (let i = 0; i < 10; i += 1) r = pushRecent(r, { agent: "omh", cwd: `/f${i}`, at: 10 + i });
    expect(r).toHaveLength(RECENT_MAX);
    expect(RECENT_MAX).toBe(5);
    expect(parseRecent(JSON.stringify(r))).toEqual(r);
    expect(parseRecent("not json")).toEqual([]);
    expect(parseRecent(JSON.stringify({ agent: "claude" }))).toEqual([]);
    expect(parseRecent(JSON.stringify([{ agent: "/bin/sh", cwd: "/", at: 1 }, { agent: "pi", cwd: "", at: 1 }, { agent: "pi", cwd: "/x", at: 2 }]))).toEqual([
      { agent: "pi", cwd: "/x", at: 2 },
    ]);
  });

  it("recent folders for the menu: distinct, newest first, at most 5, whichever agent used them", () => {
    const at = (cwd: string, t: number, agent: Recent["agent"] = "claude"): Recent => ({ agent, cwd, at: t });
    expect(recentFolders([])).toEqual([]);
    // a list saved by an older build: the same folder under two agents, not in time order
    expect(recentFolders([at("/a", 1), at("/b", 3, "codex"), at("/a", 2, "grok")])).toEqual(["/b", "/a"]);
    const many = Array.from({ length: 8 }, (_, i) => at(`/f${i}`, i));
    expect(recentFolders(many)).toEqual(["/f7", "/f6", "/f5", "/f4", "/f3"]);
  });

  it("one folder in two spellings (NFD as the shell reports it, NFC as the dialog picks it) is one recent folder", () => {
    const nfc = "/Users/you/프로젝트";
    const nfd = nfc.normalize("NFD");
    expect(nfd).not.toBe(nfc);
    let r = pushRecent([], { agent: "claude", cwd: nfc, at: 1 });
    r = pushRecent(r, { agent: "codex", cwd: nfd, at: 2 });
    // kept once, as spelled when it was used last
    expect(r).toEqual([{ agent: "codex", cwd: nfd, at: 2 }]);
    expect(recentFolders([{ agent: "claude", cwd: nfc, at: 1 }, { agent: "codex", cwd: nfd, at: 2 }])).toEqual([nfd]);
    expect(folderChoices(r, nfc)).toEqual({ recent: [nfd], home: null });
  });

  it("a folder found gone leaves the recent list in any spelling, so it is no longer where a new terminal starts", () => {
    const gone = "/Users/you/문서".normalize("NFD");
    const r: Recent[] = [
      { agent: "claude", cwd: gone, at: 3 },
      { agent: "codex", cwd: "/b", at: 2 },
    ];
    expect(dropRecent(r, gone.normalize("NFC"))).toEqual([{ agent: "codex", cwd: "/b", at: 2 }]);
    expect(draftFolder(dropRecent(r, gone), "/home")).toBe("/b");
  });
});

describe("mock session host", () => {
  it("prints a banner, echoes typing, answers a line and ends on exit", async () => {
    const g: Record<string, unknown> = {};
    const host = new MockHost(g);
    let out = "";
    let code: number | null | undefined;
    const id = await host.start("claude", "/home/you/app", 80, 24, (d) => (out += d), (c) => (code = c));
    await new Promise((r) => setTimeout(r, 60));
    expect(out).toContain("Claude Code");
    expect(out).toContain("(mock)");
    await host.write(id, "hi\r");
    expect(out).toContain("you said:\x1b[0m hi");
    await host.write(id, "exit\r");
    await new Promise((r) => setTimeout(r, 30));
    expect(code).toBe(0);
    await expect(host.write(id, "x")).rejects.toThrow();
    expect((g.__omherSessionCalls as { op: string }[]).map((c) => c.op)).toEqual(["start", "write", "write", "write"]);
  });

  it("a mock chat agent: info, a turn with a tool and an answer, approval round trip, interrupt, exit", async () => {
    const g: Record<string, unknown> = {};
    const host = new MockHost(g);
    const ev: { event: string; [k: string]: unknown }[] = [];
    const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));
    const id = await host.chatStart("claude", "/w/app", (e) => ev.push(e));
    await wait(40);
    expect(ev.find((e) => e.event === "session.info")).toMatchObject({ model: "Opus 5.5" });
    await host.chatInput(id, { kind: "send", text: "hi" });
    await wait(900);
    expect(ev.map((e) => e.event)).toEqual(expect.arrayContaining(["turn.start", "tool.start", "tool.end", "delta", "message", "turn.end"]));
    expect(ev.find((e) => e.event === "message")?.text).toBe("(mock Claude Code) You said: hi");
    ev.length = 0;
    await host.chatInput(id, { kind: "send", text: "/approve" });
    await wait(200);
    const card = ev.find((e) => e.event === "approval.request")!;
    expect(card).toMatchObject({ command: "rm -rf ./build", choices: ["deny", "once", "session"] });
    await expect(host.chatInput(id, { kind: "approve", request_id: "nope", choice: "once" })).rejects.toThrow();
    await host.chatInput(id, { kind: "approve", request_id: String(card.request_id), choice: "session" });
    await wait(700);
    expect(ev.filter((e) => e.event === "message").pop()?.text).toContain("allowed for this session");
    await host.chatInput(id, { kind: "send", text: "/slow" });
    await host.chatInput(id, { kind: "interrupt" });
    await wait(60);
    // the turn ends, then (an agent that reports it) how full the context is
    expect(ev.filter((e) => e.event === "turn.end").pop()).toEqual({ event: "turn.end", outcome: "interrupted" });
    await host.chatClose(id);
    await expect(host.chatInput(id, { kind: "send", text: "x" })).rejects.toThrow();
    const ops = (g.__omherSessionCalls as { op: string; input?: unknown }[]).map((c) => c.op);
    expect(ops[0]).toBe("chat.start");
    expect(ops.filter((o) => o === "chat.close")).toHaveLength(1);
    expect(ops.filter((o) => o === "start")).toHaveLength(0); // a chat never starts a terminal
  });

  it("reports claude, codex and omh installed and the twelve others missing", async () => {
    const list = await new MockHost({}).agents();
    expect(list.filter((a) => a.path).map((a) => a.id)).toEqual(["claude", "codex", "omh"]);
    expect(list.filter((a) => !a.path).map((a) => a.id)).toEqual(["omo", "dsh", "pi", "omp", "grok", "opencode", "gemini", "qwen", "kimi", "copilot", "cline", "agy"]);
    // the generic ACP agents come as the shell's rows, with nothing of theirs kept in this app
    expect(list.filter((a) => a.acp).map((a) => a.acp!.id)).toEqual(["gemini", "qwen", "kimi", "copilot", "cline", "agy"]);
    expect(list.map((a) => a.mode)).toEqual(["chat", "chat", "chat", "chat", "hermes", "chat", "chat", "terminal", "chat", "chat", "chat", "chat", "chat", "chat", "chat"]);
  });
});

describe("TERMINALS card second line", () => {
  it("stops reading the terminal screen at the newest useful row", () => {
    const reads: number[] = [];
    const text = lastPrintedLine({
      length: 80,
      at(y: number) {
        reads.push(y);
        return y === 79 ? "❯" : y === 78 ? "───" : "⏺ Read 3 files";
      },
    });
    expect(text).toBe("Read 3 files");
    expect(reads).toEqual([79, 78, 77]);
  });
  it("takes the last line that says something, skipping blank lines, frames and bare prompts", () => {
    expect(lastPrintedLine(["╭────╮", "│ hi │", "╰────╯", "", "Running tests… (12s · esc to interrupt)", "", "  "])).toBe("Running tests… (12s · esc to interrupt)");
    expect(lastPrintedLine(["Wrote docs/RELEASE.md", "╰──────────╯", "▌ "])).toBe("Wrote docs/RELEASE.md");
    expect(lastPrintedLine(["a   b\tc"])).toBe("a b c");
    expect(lastPrintedLine(["› Read 142 lines", "❯ "])).toBe("Read 142 lines");
    expect(lastPrintedLine(["❯ fix the flaky test"])).toBe("fix the flaky test");
    expect(lastPrintedLine(["• Ran pnpm test payments", "›"])).toBe("Ran pnpm test payments");
    expect(lastPrintedLine(["⏺ Read 3 files", "", "›  "])).toBe("Read 3 files");
    expect(lastPrintedLine(["✻ Running tests… (12s · esc to interrupt)"])).toBe("Running tests… (12s · esc to interrupt)");
    expect(lastPrintedLine(["", "   ", "────"])).toBe("");
  });
  it("never shows a shell's own prompt: the line above it, what was typed after it, else nothing", () => {
    // zsh, bash (Debian and macOS), root, a bracketed prompt, fish, a themed prompt, PowerShell
    for (const p of ["you@mock api-server %", "you@mock api-server % ", "user@host:~/code/api$", "root@box:/#", "[me@host api]$", "host:api me$", "me@host ~/api>", "~/code/api ❯", "api-server on  main ❯", "PS C:\\Users\\me>"])
      expect(lastPrintedLine(["(mock) login shell in /home/you/api-server", p]), p).toBe("(mock) login shell in /home/you/api-server");
    expect(lastPrintedLine(["you@mock api-server %"])).toBe("");
    expect(lastPrintedLine(["you@mock api-server % make test"])).toBe("make test");
    expect(lastPrintedLine(["user@host:~/api$ git status"])).toBe("git status");
    // output that only looks like one stays
    expect(lastPrintedLine(["Coverage 85%"])).toBe("Coverage 85%");
    expect(lastPrintedLine(["bob@example.com replied"])).toBe("bob@example.com replied");
    expect(lastPrintedLine(["git@github.com: Permission denied (publickey)."])).toBe("git@github.com: Permission denied (publickey).");
  });
  it("drops Claude Code's and Codex's tool-output tree marks", () => {
    expect(lastPrintedLine(["⏺ Write(db/0042.sql)", "  ⎿  Wrote 31 lines"])).toBe("Wrote 31 lines");
    expect(lastPrintedLine(["• Explored", "  └ Read retry.py, test_retry.py"])).toBe("Read retry.py, test_retry.py");
  });
  it("cuts a very long line with an ellipsis", () => {
    const l = lastPrintedLine(["x".repeat(400)]);
    expect(l.length).toBe(LAST_LINE_MAX);
    expect(l.endsWith("…")).toBe(true);
  });
  it("is the CLI, then the last line, else the title the program set", () => {
    expect(termActivity({ agent: "shell", fgAgent: "claude", lastLine: "Running tests…" })).toEqual({ cli: "claude", line: "Running tests…" });
    expect(termActivity({ agent: "codex", oscTitle: "codex: webhook retry" })).toEqual({ cli: "codex", line: "codex: webhook retry" });
    expect(termActivity({ agent: "codex" })).toEqual({ cli: "codex", line: "" });
  });
});

describe("splitPaneName", () => {
  const shell = (cwd: string, extra: Partial<SessionRec> = {}) => ({ agent: "shell" as const, cwd, ...extra });
  it("names a bare shell by its folder, so three shells in a split read apart", () => {
    expect(["/home/you/code/web-app", "/home/you/code/api-server", "/home/you/code/docs/"].map((c) => splitPaneName(shell(c), null))).toEqual(["web-app", "api-server", "docs"]);
  });
  it("keeps a name the person, the agent or the first prompt gave", () => {
    expect(splitPaneName(shell("/w/a", { title: "deploy" }), null)).toBe("deploy");
    expect(splitPaneName(shell("/w/a", { agentTitle: "Fix login" }), null)).toBe("Fix login");
    expect(splitPaneName(shell("/w/a", { promptTitle: "add tests" }), null)).toBe("add tests");
  });
  it("falls back to the agent's name when the folder has none", () => {
    expect(splitPaneName(shell(""), null)).toBe("Terminal");
  });
});

// demo 2026-11-23: a bell, an OSC 9 message or a progress done is news (it may have finished or be waiting); only a
// wait omher knows (an approval or question, a bot's request to type) is the amber warning
describe("a ring is news, a known wait is the warning", () => {
  const term: SessionRec = { id: "t1", agent: "claude", cwd: "/home/k/web-app", startedAt: 1_700_000_000_000, status: "running", view: "terminal", open: "terminal" };
  it("termStatus says news for an unseen ring, never bell", () => {
    expect(termStatus({ status: "running" }, "bell")).toBe("news");
    expect(termStatus({ status: "running", busy: true }, "bell")).toBe("news");
    expect(termStatus({ status: "exited", exitCode: 0 }, "bell")).toBe("ok");
    expect(termStatus({ status: "running" }, "end")).toBeNull();
    // a progress done nobody saw is the same news on the row
    expect(termStatus({ status: "running" }, "quiet")).toBe("news");
    expect(isNews("quiet")).toBe(true);
    expect(isNews("bell")).toBe(true);
    expect(isNews("end")).toBe(false);
    expect(isNews(undefined)).toBe(false);
  });
  it("rowModel marks an unseen ring news and only a pending request or an open ask needs", () => {
    expect(rowModel(term, undefined, undefined, "bell")).toMatchObject({ mark: "news", needsYou: false });
    expect(rowModel(term, undefined, undefined, "bell", true)).toMatchObject({ mark: "needs" });
    expect(rowModel(term, undefined, undefined, undefined, true)).toMatchObject({ mark: "needs" });
    expect(rowModel(term, { turn: false, needsYou: true }, undefined, "bell")).toMatchObject({ mark: "needs", needsYou: true });
    // a ring from a program that has since ended is not news: how it ended says more
    expect(rowModel({ ...term, status: "exited", exitCode: 0 }, undefined, undefined, "bell").mark).toBeNull();
    expect(rowModel({ ...term, status: "exited", exitCode: 0 }, undefined, undefined, undefined, true).mark).toBeNull();
  });
});

describe("termOscTitleLabel & termDisplayTitle", () => {
  const shell = (cwd: string, extra: Partial<SessionRec> = {}) => ({ agent: "shell" as const, cwd, ...extra });

  it("extracts concise command labels from live shell OSC titles while ignoring generic shells and raw paths", () => {
    expect(termOscTitleLabel("git log --oneline", "/w/oh-my-hermes")).toBe("git log --oneline");
    expect(termOscTitleLabel("vitest run", "/w/oh-my-hermes")).toBe("vitest run");
    expect(termOscTitleLabel("zsh", "/w/oh-my-hermes")).toBe("");
    expect(termOscTitleLabel("-zsh", "/w/oh-my-hermes")).toBe("");
    expect(termOscTitleLabel("Terminal", "/w/oh-my-hermes")).toBe("");
    expect(termOscTitleLabel("~/Desktop/khope/oh-my-hermes", "/w/oh-my-hermes")).toBe("");
    expect(termOscTitleLabel("khope@mac:~/code", "/w/oh-my-hermes")).toBe("");
    expect(termOscTitleLabel("oh-my-hermes", "/w/oh-my-hermes")).toBe("");
    // Windows PowerShell / Administrator / Git Bash / forward-slash drive paths
    expect(termOscTitleLabel("Windows PowerShell", "C:\\Users\\Alice\\repo")).toBe("");
    expect(termOscTitleLabel("Administrator: Windows PowerShell", "C:\\Users\\Alice\\repo")).toBe("");
    expect(termOscTitleLabel("Administrator: Command Prompt", "C:\\Users\\Alice\\repo")).toBe("");
    expect(termOscTitleLabel("PowerShell 7.4.1", "C:\\Users\\Alice\\repo")).toBe("");
    expect(termOscTitleLabel("MINGW64:/c/Users/Alice/repo", "C:\\Users\\Alice\\repo")).toBe("");
    expect(termOscTitleLabel("C:/Users/Alice/repo", "C:\\Users\\Alice\\repo")).toBe("");
  });

  it("handles Windows drive roots, UNC shares, and mixed-case tilde paths cleanly", () => {
    expect(parentPath("C:\\repo")).toBe("C:\\");
    expect(parentPath("C:\\")).toBe("");
    expect(parentPath("\\\\server\\share")).toBe("");
    expect(parentPath("\\\\server\\share\\repo")).toBe("\\\\server\\share");
    expect(tildePath("c:/Users/Alice/repo", "C:\\Users\\Alice")).toBe("~/repo");
    expect(tildePath("C:\\Users\\Alice\\repo", "C:\\Users\\Alice")).toBe("~\\repo");
  });

  it("promotes meaningful OSC titles for unnamed bare shells while preserving explicit titles and bare fallback", () => {
    expect(termDisplayTitle(shell("/w/app"), null, "pnpm test")).toEqual({ title: "pnpm test", source: "folder", fromOsc: true });
    expect(termDisplayTitle(shell("/w/app"), null, "")).toEqual({ title: "Terminal", source: "folder", fromOsc: false });
    expect(termDisplayTitle(shell("/w/app", { title: "Server" }), null, "pnpm dev")).toEqual({ title: "Server", source: "person", fromOsc: false });
    expect(termDisplayTitle(shell("/w/app", { fgAgent: "claude" }), null, "claude")).toEqual({ title: "Claude Code", source: "folder", fromOsc: false });
  });
});
