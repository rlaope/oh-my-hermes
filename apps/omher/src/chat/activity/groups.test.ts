import { afterEach, describe, expect, it } from "vitest";
import { setLang } from "../../i18n";
import type { BridgeEvent } from "../../lib/protocol";
import { initialState, liveLabel, reduce, type Action, type AppState, type Step } from "../../state/store";
import { commandRows, completedAction, failedSteps, fileLabels, groupSteps, groupTitle, liveAction, liveStepLabel, recentActions, recovery, showsClippedCommand, totalSteps, whyLine } from "./groups";
import { liveVerb, stepVerb } from "./verbs";

const T0 = 1_800_000_000_000;
const st = (id: string, name: string, over: Partial<Step> = {}): Step => ({ id, name, detail: `${name} ${id}`, startedAt: T0, endedAt: T0 + 100, ok: true, ...over });
const run = (state: AppState, evs: { ev: BridgeEvent; now: number }[]) => evs.reduce((s, x) => reduce(s, { type: "event", ev: x.ev, now: x.now } as Action), state);

describe("the step rows", () => {
  afterEach(() => setLang("en"));

  it("fold consecutive quiet steps of one tool; a failed, running or other step stands alone", () => {
    const steps = [st("a", "terminal"), st("b", "terminal"), st("c", "terminal"), st("d", "terminal", { ok: false }), st("e", "read_file"), st("f", "terminal", { endedAt: undefined })];
    const rows = groupSteps(steps);
    expect(rows.map((r) => (r.kind === "group" ? r.steps.map((s) => s.id).join("") : r.step.id))).toEqual(["abc", "d", "e", "f"]);
    expect(commandRows(rows)).toEqual(["a"]);
    expect(failedSteps(steps)).toBe(1);
    expect(failedSteps([st("s", "terminal", { ok: false, stopped: true })])).toBe(0);
  });

  it("counts the same failed delegate rows as the details list", () => {
    const dag = [{ run: "r", node: "a" }, { run: "r", node: "b" }];
    const steps = [st("d", "delegate_task", { dag, ok: false }), st("x", "read_file")];
    expect(totalSteps(steps)).toBe(3);
    expect(failedSteps(steps)).toBe(2);
  });

  it("a labelled command starts a run its label names; a browser or delegate step never folds", () => {
    const rows = groupSteps([st("a", "terminal", { label: "Checking the environment" }), st("b", "terminal"), st("c", "terminal", { label: "Building" }), st("d", "browser_exec"), st("e", "browser_exec")]);
    expect(rows.map((r) => (r.kind === "group" ? `${r.label}:${r.steps.length}` : r.step.id))).toEqual(["Checking the environment:2", "c", "d", "e"]);
    expect(groupTitle("terminal", "Checking the environment")).toBe("Checking the environment");
    expect(groupTitle("terminal")).toBe("Commands");
    setLang("ko");
    expect(groupTitle("terminal", "환경 확인")).toBe("환경 확인");
    expect(groupTitle("read_file")).toBe("파일 읽기");
  });

  it("the running line names the work: the label, or which command of the run it is, never the shell line", () => {
    expect(liveStepLabel([st("a", "terminal", { endedAt: undefined })])).toBe("Running a command");
    expect(liveStepLabel([st("a", "terminal"), st("b", "terminal"), st("c", "terminal", { endedAt: undefined })])).toBe("Running a command · #3");
    expect(liveStepLabel([st("a", "terminal", { label: "Checking the environment" }), st("b", "terminal", { endedAt: undefined })])).toBe("Checking the environment · #2");
    expect(liveStepLabel([st("a", "read_file", { endedAt: undefined })])).toBeNull();
    setLang("ko");
    expect(liveStepLabel([st("a", "terminal"), st("b", "terminal"), st("c", "terminal", { endedAt: undefined })])).toBe("명령 실행 중 · 3번째");
  });

  it("exposes only command previews to the bulk control, by the first id of a run", () => {
    const first = st("a", "terminal", { label: "Checking" });
    expect(commandRows(groupSteps([first]))).toEqual(["a"]);
    expect(commandRows(groupSteps([
      first, st("b", "terminal"), st("c", "read_file"), st("d", "read_file"),
      st("e", "terminal", { ok: false, label: "Building" }),
      st("f", "terminal", { label: "No preview", detail: "" }), st("g", "terminal", { ok: false }),
    ]))).toEqual(["a", "e"]);
  });

  it("only adds a folder for distinct files sharing a name across the turn", () => {
    const a = st("a", "read_file", { detail: "~/work/app/package.json" });
    const again = st("b", "read_file", { detail: a.detail });
    const other = st("c", "patch", { detail: "~/work/docs/package.json" });
    const sameParent = st("d", "write_file", { detail: "~/mirror/app/package.json" });
    expect([...fileLabels([a, again]).values()]).toEqual([{ name: "package.json" }, { name: "package.json" }]);
    const labels = fileLabels([a, st("x", "terminal"), again, other, sameParent]);
    expect(labels.get(a)).toEqual({ name: "package.json", folder: "~/work/app/" });
    expect(labels.get(again)).toEqual(labels.get(a));
    expect(labels.get(other)).toEqual({ name: "package.json", folder: "docs/" });
    expect(labels.get(sameParent)).toEqual({ name: "package.json", folder: "~/mirror/app/" });
    expect(fileLabels([a, st("e", "read_file", { detail: "package.json" })]).get(a)?.folder).toBe("app/");
  });

  it("leaves clipped paths, queries, commands, diffs and URLs intact", () => {
    const path = "C:\\프로젝트\\문서\\설명 파일.md";
    const file = st("a", "read_file", { detail: path });
    const labels = fileLabels([
      file,
      st("b", "search_files", { detail: path }),
      st("c", "terminal", { detail: "cat src/test.ts" }),
      st("d", "read_file", { detail: "https://example.com/read.md" }),
      st("e", "read_file", { detail: "/work/a/dir…" }),
      st("f", "read_file", { detail: "/work/a/" }),
      st("g", "patch", { detail: "src/a.ts +1, src/b.ts +1",
        diff: ["src/a.ts", "src/b.ts"].map((path) => ({ path, kind: "update", lines: ["+ok"], added: 1, removed: 0 })) }),
    ]);
    expect([...labels.entries()]).toEqual([[file, { name: "설명 파일.md" }]]);
  });

  it("mentions the preview limit only for a visible clipped command", () => {
    const full = st("a", "terminal", { detail: "printf ready" });
    const clipped = st("b", "terminal", { detail: "printf a…" });
    const titled = { ...clipped, label: "Checking" };
    expect(showsClippedCommand(groupSteps([full, st("c", "read_file", { detail: "a…" })]), new Map())).toBe(false);
    expect(showsClippedCommand(groupSteps([clipped]), new Map())).toBe(true);
    expect(showsClippedCommand(groupSteps([titled]), new Map())).toBe(false);
    expect(showsClippedCommand(groupSteps([titled]), new Map([["b", true]]))).toBe(true);
    expect(showsClippedCommand(groupSteps([full, clipped]), new Map())).toBe(false);
    expect(showsClippedCommand(groupSteps([full, clipped]), new Map([["a", true]]))).toBe(true);
  });

  it("uses the latest ongoing action and keeps tool arguments out of the headline", () => {
    const active = (name: string, label?: string) => st("live", name, { endedAt: undefined, detail: "/private/secret", label });
    expect(liveAction([active("read_file"), st("short", "web_search")])).toBe("Reading");
    expect(liveAction([active("web_search")])).toBe("Searching the web");
    expect(liveAction([active("delegate_task")])).toBe("Asking");
    expect(liveAction([st("a", "terminal", { label: "Checking" }), active("terminal")])).toBe("Checking");
    expect(liveAction([st("a", "terminal", { ok: false, label: "Checking" }), active("terminal")])).toBe("Running a command");
    expect(liveAction([active("terminal", "Check /Users/example/src")])).toBe("Running a command");
    expect(liveAction([active("terminal", "git status")])).toBe("Running a command");
    expect(liveAction([st("done", "terminal")])).toBeNull();
  });

  it("summarizes coherent finished work and uses a neutral disclosure for a mixed turn", () => {
    const build = st("a", "terminal", { label: "Building" });
    const commands = [build, st("b", "terminal")];
    const reads = [st("c", "read_file"), st("d", "read_file")];
    expect(completedAction([build])).toBe("Building");
    expect(completedAction(commands)).toBe("Building");
    expect(completedAction([...commands, ...reads])).toBeNull();
    expect(completedAction([...commands, st("x", "terminal", { label: "Tests" }), st("y", "terminal")])).toBeNull();
    expect(completedAction([...commands, reads[0]])).toBeNull();
    expect(completedAction([st("f", "terminal", { ok: false, label: "Failed" })])).toBeNull();
    expect(completedAction([st("a", "terminal", { label: "Open /tmp/a" })])).toBeNull();
  });

  it("bounds the live trail by action, never echoing the current task, tool arguments or a failed action", () => {
    const live = st("x", "terminal", { label: "Testing", endedAt: undefined });
    const steps = [st("a", "web_search"), st("b", "read_file"), st("c", "read_file"),
      st("d", "terminal", { label: "Building" }), st("e", "terminal"),
      st("f", "patch", { ok: false }), st("g", "delegate_task"), live];
    expect(recentActions(steps, "Testing")).toEqual([
      { id: "b", name: "read_file", title: "Read files" },
      { id: "d", name: "terminal", title: "Building" },
    ]);
    expect(recentActions(steps, "Testing", 1).map((s) => s.title)).toEqual(["Building"]);
    expect(recentActions([st("a", "terminal", { label: "Testing" }), live], "Testing")).toEqual([]);
    expect(recentActions([st("a", "terminal", { label: "git status" })], "Working")[0].title).toBe("Commands");
  });

  it("the sidebar and the header read the same label from the store", () => {
    const s = run(initialState(), [
      { ev: { event: "turn.start", bot: "kami" }, now: T0 },
      { ev: { event: "tool.start", bot: "kami", tool_id: "t1", name: "terminal", detail: "P=~/work/videos; node a.mjs", label: "Rendering the demo" }, now: T0 },
    ]);
    expect(s.chats.kami.turn!.steps[0].label).toBe("Rendering the demo");
    expect(liveLabel(s.chats.kami.turn!)).toEqual({ verb: "Rendering the demo" });
  });

  it("a failed step's reason line, and whether the turn went on after it", () => {
    expect(whyLine("vite building...\n\x1b[31merror\x1b[39m TS2322\n  src/a.ts")).toBe("error TS2322");
    expect(whyLine("\n  just one line\nmore")).toBe("just one line");
    expect(whyLine("")).toBe("");
    const steps = [st("a", "terminal", { ok: false }), st("b", "terminal", { ok: false })];
    expect(recovery(steps, 0, false)).toBe("carried");
    expect(recovery(steps, 1, false)).toBe("unrecovered");
    expect(recovery(steps, 1, true)).toBeNull();
  });

  it("a symbol rename has its own verb, folds as file edits and is never read as a path", () => {
    const words = { en: ["Renamed", "Renaming"], ko: ["이름 변경", "이름 변경 중"], ja: ["名前を変更", "名前を変更中"], zh: ["重命名", "正在重命名"] } as const;
    for (const lang of ["en", "ko", "ja", "zh"] as const) {
      setLang(lang);
      expect([stepVerb("lsp_rename"), liveVerb("lsp_rename")], lang).toEqual(words[lang]);
      expect(groupTitle("lsp_rename"), lang).toBe(groupTitle("patch"));
    }
    setLang("en");
    const steps = [st("a", "lsp_rename", { detail: "LIMIT → CAP" }), st("b", "lsp_rename", { detail: "a/b → c/b" })];
    const rows = groupSteps([...steps, st("c", "patch")]);
    expect(rows.map((r) => (r.kind === "group" ? r.steps.map((s) => s.id).join("") : r.step.id))).toEqual(["ab", "c"]);
    expect(fileLabels(steps).size).toBe(0);
    expect(recentActions(steps, "Working")).toEqual([{ id: "a", name: "lsp_rename", title: "Edit files" }]);
    const live = st("d", "lsp_rename", { detail: "LIMIT → CAP", endedAt: undefined });
    expect(liveAction([live])).toBe("Renaming");
    expect(liveStepLabel([steps[0], live])).toBe("Renaming · #2");
  });

  it("one verb table for the step list and the running line, with an unknown tool's name spaced in both", () => {
    expect([stepVerb("browser_navigate"), liveVerb("browser_navigate")]).toEqual(["Opened", "Opening"]);
    expect([stepVerb("execute_code"), liveVerb("execute_code")]).toEqual(["Ran code", "Running code"]);
    expect([stepVerb("my_tool"), liveVerb("my_tool")]).toEqual(["my tool", "my tool"]);
    setLang("ko");
    expect([stepVerb("vision_analyze"), stepVerb("omh_remember"), stepVerb("process_manage")]).toEqual(["사진 분석", "기억에 저장", "백그라운드 작업 확인"]);
  });
});

describe("a step's length", () => {
  it("is Hermes' own duration (`ms`), not when its end arrived: a parallel batch's ends arrive together", () => {
    const s = run(initialState(), [
      { ev: { event: "turn.start", bot: "kami" }, now: T0 },
      { ev: { event: "tool.start", bot: "kami", tool_id: "p1", name: "read_file", detail: "a" }, now: T0 },
      { ev: { event: "tool.start", bot: "kami", tool_id: "p2", name: "terminal", detail: "sleep 70" }, now: T0 },
      { ev: { event: "tool.end", bot: "kami", tool_id: "p2", name: "terminal", ok: true, ms: 71_000 }, now: T0 + 71_000 },
      { ev: { event: "tool.end", bot: "kami", tool_id: "p1", name: "read_file", ok: true, ms: 400 }, now: T0 + 71_000 },
    ]);
    const [a, b] = s.chats.kami.turn!.steps;
    expect(a.endedAt! - a.startedAt).toBe(400);
    expect(b.endedAt! - b.startedAt).toBe(71_000);
  });

  it("falls back to when its end arrived without a duration, and never ends after that", () => {
    const s = run(initialState(), [
      { ev: { event: "turn.start", bot: "kami" }, now: T0 },
      { ev: { event: "tool.start", bot: "kami", tool_id: "q1", name: "read_file", detail: "a" }, now: T0 },
      { ev: { event: "tool.start", bot: "kami", tool_id: "q2", name: "read_file", detail: "b" }, now: T0 },
      { ev: { event: "tool.end", bot: "kami", tool_id: "q1", name: "read_file", ok: true, ms: 0 }, now: T0 + 900 },
      { ev: { event: "tool.end", bot: "kami", tool_id: "q2", name: "read_file", ok: true, ms: 5_000 }, now: T0 + 1_000 },
    ]);
    const [a, b] = s.chats.kami.turn!.steps;
    expect(a.endedAt).toBe(T0 + 900);
    expect(b.endedAt).toBe(T0 + 1_000);
  });
});
