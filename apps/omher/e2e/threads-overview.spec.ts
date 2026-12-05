import { expect, test, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { join } from "node:path";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const SHOTS_DIR = process.env.OVERVIEW_SHOTS || "";
const TAG = process.env.OVERVIEW_TAG || "after";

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

async function seedScene(page: Page, theme: "dark" | "light") {
  await mock("mock.reset");
  await mock("mock.manual", { bot: "kami", on: true });
  await mock("mock.manual", { bot: "default", on: true });
  await mock("mock.threads", {
    bot: "kami",
    threads: [
      { title: "열린 PR 전부 머지 + omher 릴리스 준비", ago: 120 },
      { title: "프로덕션 배포 승인 대기", ago: 360 },
      { title: "DAG 스냅샷 복원 리뷰", ago: 1800 },
    ],
  });
  await mock("mock.threads", {
    bot: "default",
    threads: [
      { title: "SQLite WAL 레이스 테스트 수정", ago: 90 },
      { title: "Windows 샤드 타임아웃 분석", ago: 600 },
      { title: "모델 카탈로그 동기화", ago: 7200 },
    ],
  });
  await mock("mock.threads", {
    bot: "friren",
    threads: [
      { title: "다국어 i18n 문구 검수", ago: 300 },
      { title: "성능 벤치마크 리포트", ago: 5400 },
    ],
  });

  await page.addInitScript(
    ([t]) => {
      localStorage.setItem("omher.theme", t);
      localStorage.setItem("omher.lang", "ko");
    },
    [theme],
  );
  await page.goto("/");
  await expect(page.getByTestId("tasks-bar-threads")).toBeVisible();

  await expect(page.locator('[data-testid="threads-kami"] [data-thread]')).toHaveCount(3);
  await expect(page.locator('[data-testid="threads-default"] [data-thread]')).toHaveCount(3);
  await expect(page.locator('[data-testid="threads-friren"] [data-thread]')).toHaveCount(2);

  const kamiRows = await page.locator('[data-testid="threads-kami"] [data-thread]').evaluateAll((els) =>
    els.map((el) => el.getAttribute("data-thread") || ""),
  );
  const defaultRows = await page.locator('[data-testid="threads-default"] [data-thread]').evaluateAll((els) =>
    els.map((el) => el.getAttribute("data-thread") || ""),
  );
  const frirenRows = await page.locator('[data-testid="threads-friren"] [data-thread]').evaluateAll((els) =>
    els.map((el) => el.getAttribute("data-thread") || ""),
  );

  const [k0, k1, k2] = kamiRows;
  const [d0, d1] = defaultRows;
  const [f0] = frirenRows;

  await mock("mock.emit", {
    events: [
      // Kami thread 0: actively working with plan + tool steps + subagents
      { event: "turn.start", bot: "kami", session: k0 },
      { event: "status", bot: "kami", session: k0, text: "캐리 PR #3405 CI 결과 확인 중" },
      {
        event: "plan",
        bot: "kami",
        session: k0,
        items: [
          { text: "PR #3401~#3403 리뷰 및 수정", status: "completed" },
          { text: "PR #3404 머지 완료", status: "completed" },
          { text: "PR #3405~#3407 CI 통과 후 순차 머지", status: "in_progress" },
          { text: "릴리스 노트 정리", status: "pending" },
        ],
      },
      { event: "tool.start", bot: "kami", session: k0, tool_id: "t1", name: "terminal", detail: "gh pr merge 3404 --merge" },
      { event: "tool.end", bot: "kami", session: k0, tool_id: "t1", name: "terminal", ok: true, ms: 420 },
      { event: "tool.start", bot: "kami", session: k0, tool_id: "t2", name: "terminal", detail: "gh pr checks 3405" },
      {
        event: "subagent",
        bot: "kami",
        session: k0,
        id: "sa-k0-1",
        index: 0,
        count: 2,
        goal: "PR #3400 결함 수정 검증",
        model: "claude-opus-5-5",
        delegation: "deleg_k0",
        state: "running",
      },

      // Kami thread 1: needs_you (approval waiting)
      { event: "turn.start", bot: "kami", session: k1 },
      {
        event: "approval.request",
        bot: "kami",
        session: k1,
        request_id: "ap-k1",
        title: "프로덕션 배포 실행",
        command: "./deploy omher prod a1b2c3d --auto-deploy",
        choices: ["once", "deny"],
      },

      // Kami thread 2: done with unread answer + PR link
      { event: "turn.start", bot: "kami", session: k2 },
      {
        event: "message",
        bot: "kami",
        session: k2,
        id: "mk2",
        text: "DAG 스냅샷 복원 지연 import 수정 및 테스트 165건 통과했습니다. https://github.com/rlaope/oh-my-hermes/pull/3406",
      },
      { event: "turn.end", bot: "kami", session: k2, outcome: "done" },

      // Hermes (default) thread 0: actively working with plan
      { event: "turn.start", bot: "default", session: d0 },
      { event: "status", bot: "default", session: d0, text: "pytest tests/test_tui_session_new_activity.py 실행 중" },
      {
        event: "plan",
        bot: "default",
        session: d0,
        items: [
          { text: "immutable WAL 레이스 재현", status: "completed" },
          { text: "재시도 가드 및 누수 차단", status: "in_progress" },
          { text: "Windows 테스트 통과 확인", status: "pending" },
        ],
      },
      { event: "tool.start", bot: "default", session: d0, tool_id: "td1", name: "edit_file", detail: "src/tui/session_seen_store.py" },
      { event: "tool.end", bot: "default", session: d0, tool_id: "td1", name: "edit_file", ok: true, ms: 85 },
      { event: "tool.start", bot: "default", session: d0, tool_id: "td2", name: "terminal", detail: "python -m unittest tests/test_tui_session_new_activity.py" },

      // Hermes thread 1: done with unread
      { event: "turn.start", bot: "default", session: d1 },
      { event: "message", bot: "default", session: d1, id: "md1", text: "TemporaryDirectory 정리 전 백그라운드 스레드 드레인 누락이 원인이었습니다." },
      { event: "turn.end", bot: "default", session: d1, outcome: "done" },

      // Friren thread 0: done
      { event: "turn.start", bot: "friren", session: f0 },
      { event: "message", bot: "friren", session: f0, id: "mf0", text: "en/ko/ja/zh 4개 로케일 키 및 구문 검사 모두 통과했습니다." },
      { event: "turn.end", bot: "friren", session: f0, outcome: "done" },
    ],
  });

  await page.getByTestId("tasks-bar-threads").click();
  await expect(page.getByTestId("threads-overview")).toBeVisible();
  return { k0, k1, k2, d0, d1, f0 };
}

test("multi-bot threads overview supports hover peek, detail inspection, filters, and jumping to a thread", async ({ page }) => {
  if (SHOTS_DIR) mkdirSync(SHOTS_DIR, { recursive: true });

  const { k0, k1, d0 } = await seedScene(page, "dark");
  await expect(page.getByTestId("threads-ov-bot-kami")).toBeVisible();
  await expect(page.getByTestId("threads-ov-bot-default")).toBeVisible();
  await expect(page.getByTestId("threads-ov-bot-friren")).toBeVisible();
  await expect(page.getByTestId("threads-ov-idle-bots")).toBeVisible();

  if (SHOTS_DIR) await page.screenshot({ path: join(SHOTS_DIR, `${TAG}-dark-board.png`) });

  // Hover on Hermes working thread -> floating peek popover
  await page.getByTestId(`threads-ov-card-${d0}`).hover();
  await expect(page.getByTestId("threads-ov-peek")).toBeVisible();
  if (SHOTS_DIR) await page.screenshot({ path: join(SHOTS_DIR, `${TAG}-dark-hover.png`) });

  // Click Kami working thread -> right-side detail inspector
  await page.getByTestId(`threads-ov-card-${k0}`).click();
  await expect(page.getByTestId("threads-ov-detail")).toBeVisible();
  await page.mouse.move(10, 10);
  if (SHOTS_DIR) await page.screenshot({ path: join(SHOTS_DIR, `${TAG}-dark-detail.png`) });

  // Filter by needs_you narrows board to Kami's waiting thread
  await page.getByTestId("threads-ov-filter-needs_you").click();
  await expect(page.getByTestId(`threads-ov-card-${k1}`)).toBeVisible();
  await expect(page.getByTestId(`threads-ov-card-${d0}`)).toHaveCount(0);
  await page.getByTestId("threads-ov-filter-all").click();

  // Search narrows to matching thread
  await page.getByTestId("threads-ov-search").fill("SQLite");
  await expect(page.getByTestId(`threads-ov-card-${d0}`)).toBeVisible();
  await expect(page.getByTestId(`threads-ov-card-${k0}`)).toHaveCount(0);
  await page.getByTestId("threads-ov-search").fill("");

  // Detail pane is still open for k0; Escape closes detail first, then clicking a card opens it again
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("threads-ov-detail")).toHaveCount(0);

  // Clicking k0 opens detail, and "대화 열기" jumps directly into that bot thread
  await page.getByTestId(`threads-ov-card-${k0}`).click();
  await expect(page.getByTestId("threads-ov-detail")).toBeVisible();
  await page.getByTestId("threads-ov-open-chat").click();
  await expect(page.getByTestId("threads-overview")).toHaveCount(0);

  // Light theme visual check
  if (SHOTS_DIR) {
    const { k0: lk0 } = await seedScene(page, "light");
    await page.getByTestId(`threads-ov-card-${lk0}`).click();
    await expect(page.getByTestId("threads-ov-detail")).toBeVisible();
    await page.mouse.move(10, 10);
    await page.screenshot({ path: join(SHOTS_DIR, `${TAG}-light-detail.png`) });
  }
});
