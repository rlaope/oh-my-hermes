// The chat's fan-out card: one per delegate_task, one row per subagent, updating in place from Hermes' subagent
// events (mock `/delegate` sends them in the order the real kami turn did), on after its turn ends; done it folds
// to "Ran 2 subagents · …". The run name opens that run in Plans. Read-only.
import { expect, test, type Page } from "@playwright/test";
import { motionDone } from "./motion";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const LIVE = "dag:20261102_235818_fcfb1bdd/codex-coexist-live";

async function mock(op: string, params: Record<string, unknown> = {}): Promise<any> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  const reply = await new Promise<any>((res) => {
    ws.onmessage = (m) => {
      const msg = JSON.parse(String(m.data));
      if (msg.id === "cs1") res(msg);
    };
    ws.send(JSON.stringify({ id: "cs1", op, ...params }));
  });
  ws.close();
  expect(reply.ok, JSON.stringify(reply)).toBe(true);
  return reply.result;
}

async function send(page: Page, text: string) {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await page.getByTestId("composer").fill(text);
  await page.keyboard.press("Enter");
}

/** A parent can finish while the children still run. Open its log so the card stays available
 *  for inspection when the last child returns. */
async function openLog(page: Page) {
  const log = page.getByTestId("activity").last();
  await expect(log).toHaveAttribute("data-state", "done");
  const toggle = log.getByTestId("activity-toggle");
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  return log.getByTestId("fanout-card");
}

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("/delegate: one card, one row per subagent, live then done after the turn ended", async ({ page }) => {
  await send(page, "/delegate two lookups");
  const card = page.getByTestId("fanout-card");
  await expect(card).toHaveCount(1);
  await expect(card).toHaveAttribute("data-state", "running");
  await expect(card.getByTestId("fanout-summary")).toHaveText(/^Running · 0 of 2 done · \d+s$/);
  const rows = card.getByTestId("subagent-row");
  await expect(rows).toHaveCount(2);
  // each row: the model's vendor mark, the goal in a few words, the state, the current step, the time
  await expect(rows.nth(0).getByTestId("subagent-goal")).toHaveText("Doctor check for the Codex pack");
  await expect(rows.nth(0).locator("[data-mark]")).toHaveAttribute("data-mark", "openai");
  await expect(rows.nth(1).locator("[data-mark]")).toHaveAttribute("data-mark", "claude");
  // the step in words (the raw command is in the opened row); running is said by the ring, and read out
  await expect(rows.nth(1).getByTestId("subagent-doing")).toHaveText("Running tests");
  await expect(rows.nth(1).getByTestId("subagent-state")).toHaveText("running");
  await expect(rows.nth(0).getByTestId("subagent-time")).toHaveText(/^\d+s$/);
  // the parent's turn ends first (background fan-out); the card keeps going
  await expect(page.getByTestId("activity").last()).toHaveAttribute("data-state", "done");
  await expect(card).toHaveAttribute("data-state", "running");
  // the first returns: its result line replaces the step; the count moves in place
  await expect(rows.nth(0)).toHaveAttribute("data-state", "done");
  await expect(rows.nth(0).getByTestId("subagent-line")).toHaveText("The Codex pack is current (12 skills).");
  await expect(card.getByTestId("fanout-summary")).toHaveText(/ · 1 of 2 done · /);
  // When both finish the card moves into the collapsed log under the parent's answer.
  await expect(card).toHaveCount(0);
  await openLog(page);
  await expect(card).toHaveAttribute("data-state", "done");
  await expect(card.getByTestId("fanout-summary")).toHaveText(/^Ran 2 subagents · \d+s$/);
  await expect(rows.nth(1).getByTestId("subagent-line")).toHaveText("All 6 probes pass on the branch.");
  await expect(page.getByTestId("fanout-card")).toHaveCount(1);
  // read-only: no stop, steer or retry control on the card
  expect(await card.getByRole("button", { name: /stop|steer|retry|cancel|assign/i }).count()).toBe(0);
});

test("a failed subagent reads failed in red, and the card says how many failed", async ({ page }) => {
  await send(page, "/delegate fail");
  const card = page.getByTestId("fanout-card");
  await expect(card).toHaveAttribute("data-state", "done");
  await expect(card.getByTestId("fanout-summary")).toHaveText(/^Ran 2 subagents · \d+s · 1 failed$/);
  const bad = card.locator('[data-testid="subagent-row"][data-state="failed"]');
  await expect(bad.getByTestId("subagent-state")).toHaveText("failed");
  await expect(bad.getByTestId("subagent-line")).toHaveText("Two probes timed out.");
  const [red, danger] = await bad.getByTestId("subagent-state").evaluate((e) => {
    const probe = document.createElement("i");
    probe.style.color = "var(--danger)";
    document.body.append(probe);
    const want = getComputedStyle(probe).color;
    probe.remove();
    return [getComputedStyle(e).color, want];
  });
  expect(red).toBe(danger);
});

test("eight subagents: failed, queued and running stay open, the five done fold into '+5 done'; the head counts the failure while it runs", async ({ page }) => {
  await send(page, "/delegate many parts");
  const card = page.getByTestId("fanout-card");
  await expect(card).toHaveAttribute("data-state", "running");
  // a failure says so in the head before the fan-out is over
  await expect(card.getByTestId("fanout-summary")).toHaveText(/^Running · 6 of 8 done · \d+s · 1 failed$/);
  const rows = card.getByTestId("subagent-row");
  await expect(rows).toHaveCount(3);
  await expect(rows.nth(0)).toHaveAttribute("data-state", "failed");
  expect(await rows.evaluateAll((r) => r.map((e) => e.getAttribute("data-state")))).toEqual(["failed", "running", "queued"]);
  const more = card.getByTestId("fanout-more");
  await expect(more).toHaveText("+5 done");
  await expect(more).toHaveAttribute("aria-expanded", "false");
  await more.click();
  await expect(rows).toHaveCount(8);
  await expect(more).toHaveText("Fold done");
  await more.click();
  await expect(rows).toHaveCount(3);
  // the model behind each mark is named in its hover text
  await expect(rows.nth(0).getByTestId("subagent-mark")).toHaveAttribute("title", /Hermes · /);
  // the short title carries no tooltip (a hover box over the card); the whole task is in the opened row
  await expect(rows.nth(0).getByTestId("subagent-goal")).not.toHaveAttribute("title", /.+/);
});

test("a live pair shares one disclosure and keeps the opened card when both finish", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("bubble-user").first()).toBeVisible();
  const bot = "kami";
  const pair = (state: string) => [0, 1].map((index) => ({
    bot, event: "subagent", id: "child-" + index, index, count: 2, delegation: "pair", goal: "Check " + index, state,
  }));
  await mock("mock.emit", { events: [
    { bot, event: "turn.start" },
    { bot, event: "tool.start", tool_id: "delegate-pair", name: "delegate_task", detail: "Check both" },
    ...pair("running"),
  ] });
  const toggle = page.getByTestId("activity-agents");
  const card = page.getByTestId("fanout-card");
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await expect(card).toHaveCount(0);
  await toggle.press("Enter");
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  await expect(card.getByTestId("subagent-row")).toHaveCount(2);
  await expect(card.getByTestId("fanout-more")).toHaveCount(0);
  await mock("mock.emit", { events: [
    ...pair("done"),
    { bot, event: "tool.end", tool_id: "delegate-pair", name: "delegate_task", ok: true, ms: 30 },
    { bot, event: "message", id: "pair-result", text: "Checks passed." },
    { bot, event: "turn.end", outcome: "done" },
  ] });
  await expect(page.locator(".row-activity.after-answer").getByTestId("fanout-card")).toHaveAttribute("data-state", "done");
});

test("the card's link names the plan as Plans does and opens that run there", async ({ page }) => {
  await send(page, "/delegate two lookups");
  const open = (await openLog(page)).getByTestId("fanout-open");
  // the plan's title, the one its header in Plans shows; the run's short name stays in the tooltip
  await expect(open).toHaveText("Codex coexistence (live)");
  await expect(open).toHaveAttribute("title", "Open plan codex-coexist-live");
  await expect(page.getByTestId("run-plan-title")).toHaveText("Codex coexistence (live)");
  // the panel opened by itself on this turn's fan-out; close it, then the card's link opens it on the run
  await expect(page.getByTestId("window")).toHaveClass(/\bpanel-open\b/);
  // the button slides with the opening panel: press it once it has stopped
  await motionDone(page);
  await page.getByTestId("panel-button").click();
  await expect(page.getByTestId("window")).not.toHaveClass(/\bpanel-open\b/);
  await open.click();
  await expect(page.getByTestId("panel-tab-runs")).toHaveAttribute("aria-selected", "true");
  await expect(page.getByTestId("run-graph-box")).toHaveAttribute("data-run", LIVE);
});

test("with Plans open at 1280, the localized work log shows its summary, time and both goals whole", async ({ page }) => {
  for (const lang of ["en", "ko"]) {
    await mock("mock.reset");
    await page.addInitScript((l) => localStorage.setItem("omher.lang", l), lang);
    await send(page, "/delegate two lookups");
    const card = await openLog(page);
    await expect(card).toHaveAttribute("data-state", "done");
    // the fan-out opened Plans: the chat column is narrow
    await expect(page.getByTestId("window")).toHaveClass(/\bpanel-open\b/);
    await motionDone(page);
    const cut = await card.evaluate((c) =>
      [...c.querySelectorAll("[data-testid=fanout-summary], [data-testid=subagent-goal], [data-testid=subagent-time]")]
        .filter((e) => e.scrollWidth > e.clientWidth + 1)
        .map((e) => e.textContent),
    );
    expect(cut, lang).toEqual([]);
    await expect(card.getByTestId("fanout-summary")).toHaveText(lang === "en" ? /^Ran 2 subagents · \d+s$/ : /^서브에이전트 2개 실행함 · \d+초$/);
    const worked = page.getByTestId("activity").last().getByTestId("activity-text");
    await expect(worked).toHaveText(lang === "en" ? "Work log" : "작업 내역");
  }
});

test("the words say subagents, never helpers, in every language", async ({ page }) => {
  for (const [lang, word] of [["en", "subagent"], ["ko", "서브에이전트"], ["ja", "サブエージェント"], ["zh", "子代理"]] as const) {
    await mock("mock.reset");
    await page.addInitScript((l) => localStorage.setItem("omher.lang", l), lang);
    await send(page, "/delegate two lookups");
    const card = await openLog(page);
    await expect(card).toHaveAttribute("data-state", "done");
    await expect(card.getByTestId("fanout-summary")).toContainText(word);
    const act = page.getByTestId("activity").last();
    await expect(act.getByTestId("activity-dag").first()).toContainText(word);
    for (const bad of ["helper", "도우미", "ヘルパー", "助手"]) await expect(page.getByTestId("timeline")).not.toContainText(bad);
  }
});

test("dark and light: the card has no fill and 8px corners, its titles are readable", async ({ page }) => {
  for (const theme of ["dark", "light"]) {
    await mock("mock.reset");
    await page.addInitScript((t) => localStorage.setItem("omher.theme", t), theme);
    await send(page, "/delegate two lookups");
    const card = await openLog(page);
    await expect(card).toHaveAttribute("data-state", "done");
    const st = await card.evaluate((e) => {
      const cs = getComputedStyle(e);
      return { bg: cs.backgroundColor, img: cs.backgroundImage, r: cs.borderTopLeftRadius, fs: getComputedStyle(e.querySelector(".sa-goal")!).fontSize };
    });
    expect(st).toEqual({ bg: "rgba(0, 0, 0, 0)", img: "none", r: "8px", fs: "12.5px" });
  }
});

test("the chat stays at the bottom as the panel opens and the card grows after its turn; scrolling up lets go", async ({ page }) => {
  // a returning person (a tab picked before) in light: the panel opens by itself mid-turn and narrows the column
  await page.addInitScript(() => {
    localStorage.setItem("omher.panelPicked", "1");
    localStorage.setItem("omher.theme", "light");
    localStorage.removeItem("omher.resume");
  });
  await send(page, "/delegate two lookups");
  const card = await openLog(page);
  await page.getByTestId("timeline").press("End");
  await expect(card).toHaveAttribute("data-state", "done");
  await page.waitForTimeout(300);
  const gap = () => page.getByTestId("timeline").evaluate((el) => Math.round(el.scrollHeight - el.scrollTop - el.clientHeight));
  expect(await gap()).toBeLessThan(2);
  // both rows sit above the composer, uncovered
  const rows = await card.getByTestId("subagent-row").evaluateAll((els) =>
    els.map((e) => {
      const b = e.getBoundingClientRect();
      return document.elementFromPoint(b.left + 40, b.top + b.height / 2)?.closest('[data-testid="fanout-card"]') !== null;
    }),
  );
  expect(rows).toEqual([true, true]);
  // the person scrolls up: a later card update does not pull them down
  await page.getByTestId("composer").fill("/delegate again");
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("fanout-card")).toHaveCount(2);
  // once the turn is over (its own messages are in), the person scrolls up while the subagents still work
  await expect(page.getByTestId("activity").last()).toHaveAttribute("data-state", "done");
  await expect(page.getByTestId("fanout-card").last()).toHaveAttribute("data-state", "running");
  await page.getByTestId("timeline").hover();
  await page.mouse.wheel(0, -500);
  await expect.poll(gap).toBeGreaterThan(300);
  const top = () => page.getByTestId("timeline").evaluate((el) => el.scrollTop);
  const before = await top();
  await expect(page.getByTestId("fanout-card")).toHaveCount(1);
  expect(Math.abs((await top()) - before)).toBeLessThanOrEqual(2);
});

test("a row says its step in words, has its own last-heard time and a bar segment; the raw step opens", async ({ page }) => {
  await send(page, "/delegate two lookups");
  const card = await openLog(page);
  const rows = card.getByTestId("subagent-row");
  await expect(rows).toHaveCount(2);
  // the step in plain words, the raw command kept for the opened row
  await expect(rows.nth(1).getByTestId("subagent-doing")).toHaveText("Running tests");
  await expect(rows.nth(1).getByTestId("subagent-doing")).toHaveAttribute("data-raw", "pnpm test --run");
  await expect(rows.nth(1).getByTestId("subagent-heard")).toContainText("Opus 5.5");
  // one bar segment per subagent; it fills as they return
  const bar = card.getByTestId("fanout-bar");
  await expect(bar.locator("[data-seg]")).toHaveCount(2);
  await expect(bar).toHaveAttribute("aria-valuemax", "2");
  await expect(rows.nth(0)).toHaveAttribute("data-state", "done");
  await expect(bar.locator("[data-seg=done]")).toHaveCount(1, { timeout: 5000 });
  await expect(card).toHaveAttribute("data-state", "done");
  await expect(bar).toHaveAttribute("aria-valuenow", "2");
  // a returned row opens to the whole task, its raw steps and its answer
  await rows.nth(1).getByTestId("subagent-open").click();
  await expect(rows.nth(1).getByTestId("subagent-task")).toHaveText("Independent verify vs base + live probes");
  await expect(rows.nth(1).getByTestId("subagent-step")).toHaveText(["pnpm test --run"]);
  await expect(rows.nth(1).getByTestId("subagent-answer")).toHaveText("All 6 probes pass on the branch.");
  // "Open as chat" is one icon per row with its name, not a line of text
  await expect(rows.nth(0).getByTestId("subagent-chat")).toHaveAttribute("aria-label", "Open as chat");
  await expect(rows.nth(0).getByTestId("subagent-chat")).toHaveText("");
});

test("a subagent nothing moved for minutes reads 'no news', still and dashed; the head counts it", async ({ page }) => {
  await page.clock.install();
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  const ev = (event: string, extra: Record<string, unknown> = {}) => ({ event, bot: "kami", ...extra });
  const sub = (state: string, extra: Record<string, unknown> = {}) =>
    ev("subagent", { id: "sa-q", index: 0, count: 2, goal: "Check the e2e suite", model: "claude-opus-5-5", delegation: "dq", state, ...extra });
  await mock("mock.emit", {
    events: [
      ev("turn.start"),
      ev("tool.start", { tool_id: "q1", name: "delegate_task", detail: "Check the e2e suite (+1 more)" }),
      sub("running", { tool: "terminal", step: "cat e2e/runs-origin.spec.ts" }),
      ev("subagent", { id: "sa-r", index: 1, count: 2, goal: "Read the bridge", model: "gpt-6.1-sol", delegation: "dq", state: "running" }),
    ],
  });
  const card = page.getByTestId("fanout-card");
  const row = card.getByTestId("subagent-row").first();
  await page.getByTestId("activity-agents").click();
  await expect(row).toHaveAttribute("data-state", "running");
  await expect(row.getByTestId("subagent-doing")).toHaveText("Checking the e2e test");
  await expect(row.locator(".ui-ring")).toHaveCount(1);
  await page.clock.fastForward(185_000);
  await expect(row).toHaveAttribute("data-state", "quiet");
  await expect(row.getByTestId("subagent-state")).toHaveText("no news");
  await expect(row.locator(".ui-ring")).toHaveCount(0);
  await expect(card.getByTestId("fanout-quiet")).toHaveText(" · 2 quiet");
  await expect(card.getByTestId("fanout-bar").locator("[data-seg=quiet]")).toHaveCount(2);
  // a new step brings it back
  await mock("mock.emit", { events: [sub("running", { tool: "read_file", step: "omher_bridge.py L1-40" })] });
  await expect(row).toHaveAttribute("data-state", "running");
  await expect(row.getByTestId("subagent-doing")).toHaveText("Reading bridge code");
});

test("reduced motion: no light sweep, shimmer or ring on the card", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await send(page, "/delegate two lookups");
  const card = await openLog(page);
  const row = card.getByTestId("subagent-row").nth(1);
  await expect(row).toHaveAttribute("data-state", "running");
  const moving = await card.evaluate((c) => {
    const out: string[] = [];
    for (const el of [c, ...c.querySelectorAll("*")]) {
      for (const pseudo of [null, "::before", "::after"]) {
        const cs = getComputedStyle(el, pseudo);
        // the app's global rule shortens every animation to 0.001ms; one that still runs for real is a miss
        const secs = Math.max(...cs.animationDuration.split(",").map((d) => (d.trim().endsWith("ms") ? parseFloat(d) / 1000 : parseFloat(d))));
        if (cs.animationName !== "none" && cs.display !== "none" && secs > 0.01) out.push(`${(el as HTMLElement).className}${pseudo ?? ""}:${cs.animationName}`);
      }
    }
    return out;
  });
  expect(moving).toEqual([]);
});
