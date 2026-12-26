// The subagent card's words and signs (subagentView.ts, Subagents.tsx): a short title from a long task, a raw step
// in plain words, the progress segments, the quiet sign for a subagent nothing moved for minutes, and that every
// moving part of the card stops under prefers-reduced-motion.
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { setLang } from "../../i18n";
import type { SubagentRow } from "../../state/store";
import { SubagentLine } from "./Subagents";
import { QUIET_MS, compactAgents, doing, doingText, fewWords, isQuiet, progress, shortTitle } from "./subagentView";

const T0 = 1_800_000_000_000;
const row = (over: Partial<SubagentRow> = {}): SubagentRow => ({ id: "sa-0", index: 0, goal: "Check the tests", state: "running", startedAt: T0, ...over });

beforeEach(() => setLang("en"));
afterEach(() => setLang("en"));

describe("the compact bot activity", () => {
  const fan = (subs: SubagentRow[]) => [{ key: "one", count: subs.length, startedAt: T0, updatedAt: T0, subs }];
  const done = row({ state: "done", id: "finished" });

  it("keeps two healthy workers together while running and after completion", () => {
    expect(compactAgents(fan([row()]), true, T0)).toBeNull();
    expect(compactAgents(fan([row(), done]), true, T0)?.running).toBe(true);
    expect(compactAgents(fan([row({ state: "done" }), done]), false, T0)?.running).toBe(false);
  });

  it("keeps background, failed, cancelled and quiet workers in view", () => {
    expect(compactAgents(fan([row(), done]), false, T0)).toBeNull();
    expect(compactAgents(fan([row({ state: "failed" }), done]), true, T0)).toBeNull();
    expect(compactAgents(fan([row({ state: "cancelled" }), done]), true, T0)).toBeNull();
    expect(compactAgents(fan([row(), done]), true, T0 + QUIET_MS)).toBeNull();
  });
});

describe("shortTitle", () => {
  it("makes a short title of a long Korean task: the aside and the rest dropped, the PR set apart", () => {
    const a = "PR #3356(채팅 다듬기·대기 시계 표시)에서 리뷰로 확인된 결함 5건을, 결함마다 먼저 실패하는 테스트를 쓰고 고친 뒤 브랜치에 push한다.";
    const b = "PR #3357(omher 관측·포트·서브에이전트·Plans)에서 리뷰로 확인된 결함 4건과 포트 정책 문서 불일치를 고치고 e2e로 확인한다.";
    expect(shortTitle(a)).toBe("PR #3356 · 리뷰로 확인된 결함 5건");
    expect(shortTitle(b)).toBe("PR #3357 · 리뷰로 확인된 결함 4건");
  });

  it("keeps a short goal whole and takes the first sentence of a long English one", () => {
    expect(shortTitle("Doctor check for the Codex pack")).toBe("Doctor check for the Codex pack");
    expect(shortTitle("Read a.txt first line")).toBe("Read a.txt first line");
    expect(shortTitle("Audit the bridge for write calls. Then list every reader and its tests, and report back in a table.")).toBe(
      "Audit the bridge for write calls",
    );
    expect(shortTitle("GOAL: Fix the flaky login test")).toBe("Fix the flaky login test");
  });

  it("never cuts a word ending in 과 or 고 as if it were a joined clause", () => {
    const t = shortTitle("테스트 결과와 참고 문서를 정리해서 한 장짜리 요약 보고서로 만들어 공유한다");
    expect(t.endsWith("…")).toBe(true);
    expect(t).toMatch(/^테스트 결과와 참고 문서/);
  });

  it("fewWords cuts at a word and drops a dangling particle", () => {
    expect(fewWords("one two three four five six", 14)).toBe("one two three…");
    expect(fewWords("리뷰로 확인된 결함 5건을 먼저", 15)).toBe("리뷰로 확인된 결함 5건…");
  });
});

describe("doing: a raw step in plain words", () => {
  it("reads the screenshot's two steps as what they are about", () => {
    expect(doingText(doing("read_file", "omher_bridge.py L10752-10871")!)).toBe("Reading bridge code");
    expect(doingText(doing("terminal", "cat e2e/runs-origin.spec.ts + 3 more commands")!)).toBe("Checking the e2e test");
    setLang("ko");
    expect(doingText(doing("read_file", "omher_bridge.py L10752-10871")!)).toBe("bridge 코드 읽는 중");
    expect(doingText(doing("terminal", "cat e2e/runs-origin.spec.ts + 명령 3개")!)).toBe("e2e 테스트 확인 중");
  });

  it("names commands by what they do", () => {
    const w = (tool: string | undefined, step: string) => doingText(doing(tool, step)!);
    expect(w("terminal", "cd apps/omher && pnpm exec vitest run src/chat")).toBe("Running tests");
    expect(w("terminal", "pnpm exec playwright test e2e/runs-origin.spec.ts --workers 1")).toBe("Running e2e tests");
    expect(w("terminal", "git push origin feature/x")).toBe("Pushing the branch");
    expect(w("terminal", "pnpm typecheck")).toBe("Building and type-checking");
    expect(w("terminal", "rg -n subagent src")).toBe("Searching the code");
    expect(w("patch", "src/chat/activity/Subagents.tsx")).toBe("Editing Subagents code");
    expect(w("lsp_rename", "pkg/core.py")).toBe("Editing core code");
    expect(w("web_search", "hermes delegate events")).toBe("Searching the web");
    expect(w(undefined, "git fetch origin")).toBe("Checking git");
  });

  it("leaves a step it cannot word better to the raw text", () => {
    expect(doing("mystery_tool", "something odd")).toBeNull();
    expect(doing(undefined, "Thinking about the plan")).toBeNull();
  });
});

describe("progress and quiet", () => {
  it("is one segment per subagent, unknown ones queued, done counted", () => {
    const subs = [row({ id: "a", state: "done", endedAt: T0 + 5000 }), row({ id: "b", state: "running", lastAt: T0 + 1000 }), row({ id: "c", state: "failed", endedAt: T0 + 3000 })];
    const p = progress(subs, 4, new Set(), T0 + 2000, true);
    expect(p.segs).toEqual(["done", "running", "failed", "queued"]);
    expect(p.done).toBe(2);
    expect(p.frac).toBe(0.5);
  });

  it("marks a subagent nothing was heard from for QUIET_MS quiet, but not one waiting on the person or a past chat", () => {
    const s = row({ lastAt: T0 });
    expect(isQuiet(s, T0 + QUIET_MS - 1, true, false)).toBe(false);
    expect(isQuiet(s, T0 + QUIET_MS, true, false)).toBe(true);
    expect(isQuiet(s, T0 + QUIET_MS, true, true)).toBe(false);
    expect(isQuiet(s, T0 + QUIET_MS, false, false)).toBe(false);
    expect(isQuiet({ ...s, state: "done" }, T0 + QUIET_MS, true, false)).toBe(false);
    const p = progress([s], 1, new Set(["sa-0"]), T0 + QUIET_MS, true);
    expect(p.segs).toEqual(["waiting"]);
    expect(progress([s], 1, new Set(), T0 + QUIET_MS, true).segs).toEqual(["quiet"]);
    expect(progress([s], 1, new Set(), T0 + QUIET_MS, false).segs).toEqual(["stopped"]);
  });

  it("each row has its own time and its own last-heard time", () => {
    setLang("ko");
    const a = renderToStaticMarkup(<SubagentLine sub={row({ startedAt: T0, lastAt: T0 + 50_000, tool: "read_file", step: "omher_bridge.py L1-9" })} now={T0 + 60_000} />);
    expect(a).toContain("bridge 코드 읽는 중");
    expect(a).toContain('data-raw="omher_bridge.py L1-9"');
    expect(a).toMatch(/data-testid="subagent-time">1분 0초</);
    expect(a).toMatch(/data-testid="subagent-heard">10초 전</);
    const q = renderToStaticMarkup(<SubagentLine sub={row({ lastAt: T0, step: "x", tool: "terminal" })} now={T0 + QUIET_MS + 1000} />);
    expect(q).toContain('data-state="quiet"');
    expect(q).toMatch(/data-testid="subagent-state">소식 없음</);
    // a quiet row wears no live ring
    expect(q).not.toContain("ui-ring\"");
  });
});

describe("reduced motion", () => {
  const css = readFileSync(join(__dirname, "activity.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
  const reduced = [...css.matchAll(/@media \(prefers-reduced-motion: reduce\) \{([\s\S]*?)\n\}/g)].map((m) => m[1]).join("\n");
  it("stops every animation the card declares", () => {
    const animated = new Set<string>();
    for (const m of css.matchAll(/([^{}]+)\{[^{}]*animation:\s*sa-[\w-]+/g)) for (const sel of m[1].split(",")) animated.add(sel.trim().split(/[\s:.]/).filter(Boolean)[0]);
    expect(animated.size).toBeGreaterThan(0);
    for (const sel of animated) expect(reduced, sel).toContain(sel.startsWith(".") ? sel : `.${sel}`);
    expect(reduced).toMatch(/\.sa-row\.s-running::before[\s\S]*display: none/);
    expect(reduced).toMatch(/\.sa-seg::after[\s\S]*transition: none !important/);
  });
});
