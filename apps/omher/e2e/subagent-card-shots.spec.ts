// Shots of the chat's subagent card (ko, dark/light, 1280x820, Retina): SUBCARD_SHOTS=<dir> [SUBCARD_TAG=before].
// The scene is the one khope sent (2026-12-03): a background fan-out of two subagents whose goals are long Korean task
// texts, both still out minutes after the parent's turn ended, each on a raw tool step; then one goes quiet (stalled)
// and one returns.
import { expect, test, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { join } from "node:path";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const DIR = process.env.SUBCARD_SHOTS || "";
const TAG = process.env.SUBCARD_TAG || "after";
const VARIANT = process.env.SUBCARD_VARIANT || "";

async function mock(op: string, params: Record<string, unknown> = {}): Promise<any> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  const out = await new Promise<any>((res) => {
    ws.onmessage = (m) => {
      const msg = JSON.parse(String(m.data));
      if (msg.id === "x1") res(msg);
    };
    ws.send(JSON.stringify({ id: "x1", op, ...params }));
  });
  ws.close();
  return out.result;
}

const ev = (event: string, extra: Record<string, unknown> = {}) => ({ event, bot: "kami", ...extra });
const KIDS = [
  {
    id: "sa-0-a1",
    goal: "PR #3356(채팅 다듬기·대기 시계 표시)에서 리뷰로 확인된 결함 5건을, 결함마다 먼저 실패하는 테스트를 쓰고 고친 뒤 브랜치에 push한다.",
    model: "claude-opus-5-5",
    tool: "read_file",
    step: "omher_bridge.py L10752-10871",
  },
  {
    id: "sa-1-b2",
    goal: "PR #3357(omher 관측·포트·서브에이전트·Plans)에서 리뷰로 확인된 결함 4건과 포트 정책 문서 불일치를 고치고 e2e로 확인한다.",
    model: "gpt-6.1-sol",
    tool: "terminal",
    step: "cat e2e/runs-origin.spec.ts + 명령 3개",
  },
];
const sub = (i: number, state: string, extra: Record<string, unknown> = {}) =>
  ev("subagent", { id: KIDS[i].id, index: i, count: 2, goal: KIDS[i].goal, model: KIDS[i].model, delegation: "deleg_shot", state, ...extra });

async function scene(page: Page, theme: string, reduced = false) {
  await mock("mock.reset");
  await mock("mock.manual", { bot: "kami" });
  if (reduced) await page.emulateMedia({ reducedMotion: "reduce" });
  await page.clock.install();
  await page.addInitScript(([t]) => {
    localStorage.setItem("omher.theme", t);
    localStorage.setItem("omher.lang", "ko");
  }, [theme]);
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  // design comparison only (SUBCARD_VARIANT): B = quiet list, C = one bar per row; the shipped look is A
  if (VARIANT === "b")
    await page.addStyleTag({ content: `.sa-row.s-running,.sa-row.s-thinking{background:none}.sa-row::before{display:none}.sa-st{background:none!important;padding:0}.sa-card[data-state=running]{box-shadow:none}.sa-bar{height:2px}` });
  if (VARIANT === "c")
    await page.addStyleTag({ content: `.sa-bar{display:none}.sa-row{border-bottom:1px solid var(--line-soft);border-radius:0}.sa-row.s-running::after,.sa-row.s-thinking::after{content:"";position:absolute;left:35px;right:6px;bottom:0;height:2px;background:linear-gradient(90deg,var(--a1),var(--a2),var(--a3));background-size:200% 100%;animation:sa-shimmer 2s linear infinite;border-radius:2px}.sa-card[data-state=running]{box-shadow:0 0 40px -12px color-mix(in srgb,var(--a2) 70%,transparent)}` });
  await mock("mock.emit", {
    events: [
      ev("turn.start"),
      ev("tool.start", { tool_id: "r1", name: "read_file", detail: "apps/omher/src/chat/activity/Subagents.tsx" }),
      ev("tool.end", { tool_id: "r1", name: "read_file", ok: true, ms: 40 }),
      ev("tool.start", { tool_id: "d1", name: "delegate_task", detail: `${KIDS[0].goal} (+1 more)` }),
      sub(0, "queued"),
      sub(1, "queued"),
      sub(0, "running"),
      sub(1, "running"),
      ev("tool.end", { tool_id: "d1", name: "delegate_task", ok: true, ms: 140 }),
    ],
  });
  await page.clock.fastForward(92_000);
  await mock("mock.emit", { events: [ev("message", { id: "m1", text: "두 결함 묶음을 서브에이전트 둘에게 나눠 맡겼습니다." }), ev("turn.end", { outcome: "done" })] });
  await mock("mock.emit", {
    events: [
      sub(0, "running", { tool: "read_file", step: "Subagents.tsx" }),
      sub(1, "running", { tool: "terminal", step: "git fetch origin" }),
    ],
  });
  await page.clock.fastForward(150_000);
  await mock("mock.emit", { events: [sub(0, "thinking"), sub(1, "running", { tool: KIDS[1].tool, step: KIDS[1].step })] });
  await page.clock.fastForward(30_000);
  await mock("mock.emit", { events: [sub(0, "running", { tool: KIDS[0].tool, step: KIDS[0].step })] });
  await page.clock.fastForward(17_000);
  await expect(page.getByTestId("fanout-card")).toBeVisible();
}

test.describe("subagent card shots", () => {
  test.use({ deviceScaleFactor: 2, viewport: { width: 1280, height: 820 } });
  test.setTimeout(120_000);
  for (const theme of ["dark", "light"] as const) {
    test(`shot subcard-running-${theme}`, async ({ page }) => {
      test.skip(!DIR, "SUBCARD_SHOTS not set");
      mkdirSync(DIR, { recursive: true });
      await scene(page, theme);
      const act = page.getByTestId("activity").last();
      await act.scrollIntoViewIfNeeded();
      await page.mouse.move(0, 0);
      await act.screenshot({ path: join(DIR, `${TAG}-subcard-running-ko-${theme}.png`) });
      await page.screenshot({ path: join(DIR, `${TAG}-subcard-running-full-ko-${theme}.png`) });
      // one child goes quiet for minutes, the other comes back
      await mock("mock.emit", { events: [sub(1, "running", { tool: "terminal", step: "pnpm exec playwright test e2e/runs-origin.spec.ts --workers 1" })] });
      await page.clock.fastForward(200_000);
      await mock("mock.emit", { events: [sub(1, "done", { summary: "결함 4건을 고치고 e2e 9개가 통과했습니다. 브랜치에 push했습니다.", seconds: 489 })] });
      await page.clock.fastForward(2_000);
      await act.screenshot({ path: join(DIR, `${TAG}-subcard-stalled-ko-${theme}.png`) });
      await mock("mock.emit", { events: [sub(0, "done", { summary: "결함 5건 모두 실패 테스트부터 써서 고쳤고 vitest 18개가 통과합니다.", seconds: 702 })] });
      await page.clock.fastForward(2_000);
      await act.screenshot({ path: join(DIR, `${TAG}-subcard-done-ko-${theme}.png`) });
    });
  }
});
