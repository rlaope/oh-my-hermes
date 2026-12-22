// The bot's face stays in the face column from send to the answer: one face, never none, never two, in the same
// column, ringed while the bot works, through typing dots -> a status line ("OMH — recalled 2 memories") -> a tool
// step -> streamed text -> done. Every DOM change is sampled (a MutationObserver runs after each React commit,
// before paint), so a commit with no face fails even if the next one puts it back. The same in a SESSIONS chat,
// where the agent's mark is the face.
import { expect, test, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { join } from "node:path";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
// Screenshots stay out of the repo (FACE_SHOTS dir, else Playwright's ignored test-results).
const SHOTS = process.env.FACE_SHOTS || "test-results/face-shots";
const TAG = process.env.FACE_TAG || "after";
const STATUS = "◫ OMH — recalled 2 memories";
const STATUS_TEXT = "OMH — recalled 2 memories";

async function mock(op: string, params: Record<string, unknown> = {}): Promise<any> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  const reply = await new Promise<any>((res) => {
    ws.onmessage = (m) => {
      const msg = JSON.parse(String(m.data));
      if (msg.id === "f1") res(msg);
    };
    ws.send(JSON.stringify({ id: "f1", op, ...params }));
  });
  ws.close();
  expect(reply.ok, JSON.stringify(reply)).toBe(true);
  return reply.result;
}
const emit = (...events: Record<string, unknown>[]) => mock("mock.emit", { events });

type Face = { left: number; top: number; ok: boolean; ring: boolean };
/** `line`: the live activity line's top, measured from the bottom of the person's last bubble. */
type Sample = { phase: string; faces: Face[]; line: number | null };

/** Records the faces in the live run (the rows after the last message the person sent) on every DOM change. */
async function watchFaces(page: Page) {
  await page.evaluate(() => {
    const w = window as unknown as { __faces: Sample[]; __faceObs?: MutationObserver };
    w.__faceObs?.disconnect();
    w.__faces = [];
    const tl = document.querySelector("[data-testid=timeline]")!;
    const sample = () => {
      const rows = [...tl.querySelectorAll(":scope > .row")];
      let lastUser = -1;
      rows.forEach((r, i) => {
        if (r.classList.contains("row-user")) lastUser = i;
      });
      // Measure from the last bubble, excluding only the rendered trail above the current action.
      // Its rows push earlier messages up while the face stays beside the current line.
      const base = rows[lastUser]?.getBoundingClientRect().bottom ?? 0;
      const faces: Face[] = [];
      for (const r of rows.slice(lastUser + 1))
        for (const f of r.querySelectorAll<HTMLElement>("img.msg-face, .wp.msg-face, [data-testid=session-face]")) {
          if (f.closest(".blank")) continue;
          const b = f.getBoundingClientRect();
          const img = f instanceof HTMLImageElement ? f : f.querySelector("img");
          const ok = b.width > 0 && b.height > 0 && getComputedStyle(f).visibility !== "hidden" && (!img || (img.complete && img.naturalWidth > 0));
          const trail = [...r.querySelectorAll(":scope > .act > :is(.act-recent, .act-agents)")]
            .reduce((height, row) => height + row.getBoundingClientRect().height, 0);
          faces.push({ left: b.left, top: b.top - base - trail, ok, ring: !!f.closest(".ui-ring-w")?.querySelector(":scope > .ui-ring") });
        }
      const phase = tl.querySelector("[data-kind=streaming]")
        ? "streaming"
        : tl.querySelector("[data-kind=typing]:not(.above-line)")
          ? "typing"
          : tl.querySelector("[data-testid=activity][data-state=live]")
            ? "status"
            : "other";
      const act = tl.querySelector("[data-testid=activity][data-state=live]");
      const you = rows[lastUser]?.getBoundingClientRect().bottom;
      const line = act && you !== undefined ? Math.round((act.getBoundingClientRect().top - you) * 2) / 2 : null;
      w.__faces.push({ phase, faces, line });
    };
    sample();
    w.__faceObs = new MutationObserver(sample);
    w.__faceObs.observe(tl, { subtree: true, childList: true, attributes: true, characterData: true });
  });
}
const faceLog = (page: Page): Promise<Sample[]> => page.evaluate(() => (window as unknown as { __faces: Sample[] }).__faces);

/** Every sample of the live turn holds exactly one visible, ringed face, always at the same left edge. */
async function expectSteadyFace(page: Page) {
  const log = await faceLog(page);
  const live = log.filter((s) => s.phase !== "other");
  expect(new Set(live.map((s) => s.phase))).toEqual(new Set(["typing", "status", "streaming"]));
  const bad = live.filter((s) => s.faces.length !== 1 || !s.faces[0].ok || !s.faces[0].ring);
  expect(bad.map((s) => `${s.phase}: ${s.faces.length} face(s) ${JSON.stringify(s.faces)}`), "a live sample without exactly one ringed face").toEqual([]);
  const lefts = new Set(live.map((s) => Math.round(s.faces[0].left * 2) / 2));
  expect([...lefts], "the face's left edge moved").toHaveLength(1);
  // Typing dots and the current status line keep the same face offset within their own row.
  const before = live.filter((s) => s.phase !== "streaming").map((s) => s.faces[0].top);
  expect(Math.max(...before) - Math.min(...before), "the face moved up or down when the status line came").toBeLessThan(0.75);
  // the line takes the dots' place once it has something to say; within each phase it stays put
  for (const ph of ["typing", "status", "streaming"]) {
    const lines = new Set(live.filter((s) => s.phase === ph && s.line !== null).map((s) => s.line));
    expect([...lines].length, `the activity line moved while ${ph}`).toBeLessThanOrEqual(1);
  }
  return [...lefts][0];
}

async function settled(page: Page) {
  await page.mouse.move(700, 120);
  await page.waitForTimeout(260); // the activity ticker's slide (220 ms)
}

test.beforeEach(async () => {
  await mock("mock.reset");
  await mock("mock.manual", { bot: "kami" });
});

test("a bot's face stays put from send to answer: typing, a recalled-memories status, a tool, streaming, done", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await expect(page.getByTestId("bubble-user").first()).toBeVisible();
  const tl = page.getByTestId("timeline");
  // the column every finished answer's face sits in
  const column = (await tl.getByTestId("bubble-bot").first().locator("img.msg-face").boundingBox())!.x;
  await watchFaces(page);

  await page.getByTestId("composer").fill("why do the 502s come back?");
  await page.keyboard.press("Enter");
  await expect(tl.getByTestId("typing")).toBeVisible();

  await emit({ event: "status", bot: "kami", text: STATUS });
  const nowText = tl.locator("[data-testid=activity][data-state=live]").getByTestId("activity-text");
  await expect(nowText).toHaveText(STATUS_TEXT);
  await expect(tl.getByTestId("activity-now")).toHaveCount(0);
  await expect(nowText.getByTestId("omh-recall-status").locator("svg")).toHaveCount(1);
  // the line takes the dots' place and the one ringed face: the dots never show beside it
  await expect(tl.getByTestId("typing")).toHaveCount(0);
  await expect(tl.locator(".row-activity.live-line [data-testid=face-ring]")).toHaveCount(1);
  await expect(tl.getByTestId("typing-ring")).toHaveCount(0);
  await settled(page);

  await emit({ event: "tool.start", bot: "kami", tool_id: "fb1", name: "terminal", detail: "grep 502 gateway.log" });
  await expect(tl.locator("[data-testid=activity][data-state=live]").getByTestId("activity-text")).toHaveText("Running a command");
  await emit({ event: "tool.end", bot: "kami", tool_id: "fb1", name: "terminal", ok: true }, { event: "thinking", bot: "kami" });
  await settled(page);

  await emit({ event: "delta", bot: "kami", text: "The idle timeout on the upstream" });
  // a line still being typed does not show
  await settled(page);
  await expect(tl.getByTestId("bubble-streaming")).toHaveCount(0);
  await emit({ event: "delta", bot: "kami", text: " pool is shorter than the gateway's.\n" });
  await expect(tl.getByTestId("bubble-streaming")).toContainText("gateway's.");
  await settled(page);

  const left = await expectSteadyFace(page);
  expect(Math.abs(left - column)).toBeLessThan(0.75);

  // Done: the answer carries the face and the collapsed log follows it, without a ring.
  await emit(
    { event: "message", bot: "kami", id: "fb-a1", text: "The idle timeout on the upstream pool is shorter than the gateway's." },
    { event: "turn.end", bot: "kami", outcome: "done" },
  );
  const act = tl.getByTestId("activity").last();
  await expect(act).toHaveAttribute("data-state", "done");
  await expect(act.getByTestId("activity-text")).toHaveText("Work log");
  await expect(tl.locator(".row-assistant + .row-activity.after-answer")).toHaveCount(1);
  const answer = tl.getByTestId("bubble-bot").last();
  await expect(answer).toContainText("idle timeout");
  await expect(answer.locator("img.msg-face:not(.blank)")).toBeVisible();
  await expect(tl.locator("[data-testid=face-ring], [data-testid=typing-ring]")).toHaveCount(0);
  await expect(act.locator(":is(img, .wp).msg-face")).toHaveCount(0);
  const log = await faceLog(page);
  const end = log[log.length - 1];
  expect(end.phase).toBe("other");
  expect(end.faces).toHaveLength(1);
  expect(Math.abs(end.faces[0].left - column)).toBeLessThan(0.75);
});

// chat-mode CLI sessions replaced by bot threads (2026-11-16: terminals kept)
test.skip("a SESSIONS chat keeps the agent's mark in the face column the same way", async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.removeItem("omher.sessions.recent");
    (window as unknown as { __omherPickFolder: string }).__omherPickFolder = "/home/you/work/api";
  });
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await page.getByTestId("session-new").click();
  await page.getByTestId("session-agent-omh").click();
  await page.getByTestId("session-folder").click();
  await page.getByTestId("session-choose").click();
  const chat = page.getByTestId("session-chat");
  const tl = chat.getByTestId("timeline");
  await page.getByTestId("composer").fill("what is here?");
  await page.keyboard.press("Enter");
  await expect(tl.getByTestId("typing")).toBeVisible();
  await watchFaces(page);
  const calls: { op: string; params: { session?: string } }[] = (await mock("mock.calls")).calls;
  const session = calls.find((c) => c.op === "chat.send" && c.params.session)!.params.session!;
  const ev = (event: string, extra: Record<string, unknown> = {}) => ({ event, bot: "kami", session, ...extra });

  await emit(ev("status", { text: STATUS }));
  await expect(tl.locator("[data-testid=activity][data-state=live]").getByTestId("activity-text")).toHaveText(STATUS_TEXT);
  await emit(ev("tool.start", { tool_id: "fs1", name: "terminal", detail: "ls /home/you/work/api" }));
  await expect(tl.locator("[data-testid=activity][data-state=live]").getByTestId("activity-text")).toHaveText("Running a command");
  await expect(tl.getByTestId("activity-now")).toHaveCount(0);
  await emit(ev("tool.end", { tool_id: "fs1", name: "terminal", ok: true }));
  await emit(ev("delta", { text: "A small API server.\n" }));
  await expect(tl.getByTestId("bubble-streaming")).toContainText("A small API server.");
  await settled(page);
  await expectSteadyFace(page);

  await emit(ev("message", { id: "fs-a1", text: "A small API server." }), ev("turn.end", { outcome: "done" }));
  await expect(tl.getByTestId("activity").last()).toHaveAttribute("data-state", "done");
  await expect(tl.getByTestId("bubble-bot").last().getByTestId("session-face")).toBeVisible();
  await expect(tl.locator("[data-testid=face-ring], [data-testid=typing-ring]")).toHaveCount(0);
});

// Retina, like the Macs omher runs on. The three moments of one turn, each theme.
test.describe("screenshots", () => {
  test.use({ deviceScaleFactor: 2 });
  for (const theme of ["dark", "light"] as const) {
    test(`screenshot face-blink-${theme}: typing, status line, streaming`, async ({ page }) => {
      mkdirSync(SHOTS, { recursive: true });
      await page.emulateMedia({ colorScheme: theme });
      await page.goto("/");
      await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
      const tl = page.getByTestId("timeline");
      await expect(tl.getByTestId("bubble-user").first()).toBeVisible();
      const shot = async (name: string) => {
        await settled(page);
        // hold the ring part-way round and the dots mid-hop
        await page.evaluate(() => {
          for (const a of document.getAnimations()) {
            const name = (a as CSSAnimation).animationName ?? "";
            a.pause();
            if (name === "ui-ring-turn") a.currentTime = 2850 + Number(a.effect?.getTiming().delay ?? 0);
            else if (name === "ui-typing-hop") a.currentTime = 300;
          }
        });
        const box = (await tl.boundingBox())!;
        await page.screenshot({
          path: join(SHOTS, `face-blink-${TAG}-${name}-${theme}.png`),
          clip: { x: box.x, y: box.y + box.height - 300, width: box.width, height: 300 },
        });
        await page.evaluate(() => document.getAnimations().forEach((a) => a.play()));
      };
      await page.getByTestId("composer").fill("why do the 502s come back?");
      await page.keyboard.press("Enter");
      await expect(tl.getByTestId("typing")).toBeVisible();
      await shot("1-typing");
      await emit({ event: "status", bot: "kami", text: STATUS });
      await expect(tl.locator("[data-testid=activity][data-state=live]").getByTestId("activity-text")).toHaveText(STATUS_TEXT);
      await shot("2-status");
      await emit(
        { event: "tool.start", bot: "kami", tool_id: "fx1", name: "terminal", detail: "grep 502 gateway.log" },
        { event: "tool.end", bot: "kami", tool_id: "fx1", name: "terminal", ok: true },
        { event: "delta", bot: "kami", text: "The idle timeout on the upstream pool is shorter than the gateway's.\n" },
      );
      await expect(tl.getByTestId("bubble-streaming")).toContainText("gateway's.");
      await shot("3-streaming");
      await emit({ event: "message", bot: "kami", id: "fx-a1", text: "The idle timeout on the upstream pool is shorter than the gateway's." }, { event: "turn.end", bot: "kami", outcome: "done" });
    });
  }
});

test("work poses follow unfinished tools only, with a single live face and static history", async ({ page }) => {
  await page.goto("/");
  const bot = page.getByTestId("bot-kami");
  const tl = page.getByTestId("timeline");
  await expect(bot).toHaveAttribute("aria-current", "true");
  await page.getByTestId("composer").fill("Compare the build logs");
  await page.keyboard.press("Enter");
  await expect(tl.getByTestId("typing")).toBeVisible();
  const start = (name: string) => ({ event: "tool.start", bot: "kami", tool_id: name, name, detail: "demo" });
  const end = (name: string) => ({ event: "tool.end", bot: "kami", tool_id: name, name, ok: true });
  await emit(start("terminal"));
  await expect(bot.getByTestId("bot-sub")).toContainText("Running a command");
  const rowFace = bot.locator(".ui-ring-w");
  for (const where of [rowFace, tl]) await expect(where.locator('[data-pose="run"]')).toHaveCount(1);
  await expect(tl.getByTestId("bubble-bot").locator("[data-pose]")).toHaveCount(0);
  if (process.env.POSE_SHOTS) await page.screenshot({ path: join(SHOTS, `${TAG}-pose.png`) });
  await emit(start("read_file"));
  await expect(rowFace.locator('[data-pose="read"]')).toBeVisible();
  await emit(end("read_file"));
  await expect(rowFace.locator('[data-pose="run"]')).toBeVisible();
  await emit(end("terminal"), start("patch"), end("patch"));
  await expect(rowFace.locator('[data-pose="focus"]')).toBeVisible();
  await emit({ event: "delta", bot: "kami", text: "Result of the comparison.\n" });
  await expect(tl.locator('[data-pose="reply"]')).toHaveCount(1);
  await expect(tl.getByTestId("face-ring")).toHaveCSS("animation-play-state", "paused");
  await emit({ event: "turn.end", bot: "kami", outcome: "interrupted" });
  for (const where of [rowFace, tl]) await expect(where.locator("[data-pose]")).toHaveCount(0);
});

test("a pose change cross-fades, the end settles, and an answer mid-turn keeps the live face", async ({ page }) => {
  await page.clock.install();
  await page.goto("/");
  const bot = page.getByTestId("bot-kami");
  const tl = page.getByTestId("timeline");
  await expect(bot).toHaveAttribute("aria-current", "true");
  // time moves only when the test says so: the 160 ms fade must not run out between two checks
  await page.clock.pauseAt(await page.evaluate(() => Date.now() + 1000));
  await page.getByTestId("composer").fill("Check the docs build");
  await page.keyboard.press("Enter");
  const rowFace = bot.locator(".ui-ring-w");
  await emit({ event: "tool.start", bot: "kami", tool_id: "a", name: "terminal", detail: "demo" });
  await page.clock.runFor(1000);
  await expect(rowFace.locator('.wp[data-pose="run"]')).toBeVisible();
  // a read starts while the command still runs: past the 250 ms debounce the face hands over from run to read, and the
  // outgoing pose stays under the new one for the 160 ms fade, then goes
  await emit({ event: "tool.start", bot: "kami", tool_id: "b", name: "read_file", detail: "demo" });
  await page.clock.runFor(300);
  await expect(rowFace.locator('.wp[data-pose="read"] .wp-out[data-layer="run"]')).toHaveCount(1);
  // the command takes the face back mid-fade: the same run layer turns around, never a second copy of it
  await emit({ event: "tool.end", bot: "kami", tool_id: "b", name: "read_file", ok: true });
  await page.clock.runFor(50);
  await expect(rowFace.locator('.wp[data-pose="run"] .wp-out[data-layer="read"]')).toHaveCount(1);
  await expect(rowFace.locator('[data-layer="run"]')).toHaveCount(1);
  await page.clock.runFor(400);
  await expect(rowFace.locator(".wp-out")).toHaveCount(0);
  await emit({ event: "tool.start", bot: "kami", tool_id: "b2", name: "read_file", detail: "demo" });
  await page.clock.runFor(700);
  await emit({ event: "tool.end", bot: "kami", tool_id: "a", name: "terminal", ok: true });
  // an answer lands mid-turn and the bot keeps working: the bubble's face is the live one
  await emit({ event: "message", bot: "kami", id: "mid-1", text: "The config points at a renamed file." });
  await emit({ event: "tool.end", bot: "kami", tool_id: "b2", name: "read_file", ok: true },
    { event: "tool.start", bot: "kami", tool_id: "c", name: "patch", detail: "demo" });
  await page.clock.runFor(1000);
  await expect(tl.getByTestId("bubble-bot").last().locator('.wp[data-pose="write"]')).toBeVisible();
  await expect(tl.locator(".wp[data-pose]")).toHaveCount(1);
  // the work ends mid-tool: the pose settles into the resting face instead of vanishing in one frame
  await emit({ event: "turn.end", bot: "kami", outcome: "done" });
  await page.clock.runFor(100);
  await expect(rowFace.locator('.wp[data-settle="write"] .wp-rest')).toHaveCount(1);
  // the answer that carried the live face settles in place too, instead of turning still in one frame
  await expect(tl.getByTestId("bubble-bot").last().locator('.wp[data-settle="write"]')).toHaveCount(1);
  await page.clock.runFor(1000);
  await expect(tl.getByTestId("bubble-bot").last().locator(".wp")).toHaveCount(0);
  await expect(rowFace.locator(".wp")).toHaveCount(0);
  for (const where of [rowFace, tl]) await expect(where.locator("[data-pose]")).toHaveCount(0);
});

test("incomplete lines keep the live face awake without refreshing the transcript", async ({ page }) => {
  await page.clock.install();
  await page.goto("/");
  await page.getByTestId("composer").fill("Review the output");
  await page.keyboard.press("Enter");
  const face = page.getByTestId("timeline").locator("[data-pose]");
  await expect(face).toHaveCount(1);
  await page.clock.fastForward(120_000);
  await emit({ event: "delta", bot: "kami", text: "partial" });
  await expect(page.getByTestId("bot-kami").getByTestId("bot-time")).toContainText("2m");
  await page.clock.fastForward(65_000);
  await expect(face).toHaveCount(1);
  await page.clock.fastForward(120_000);
  await expect(face).toHaveCount(0);
});

test("a personal picture stays still; a saved built-in gets its own pose, not a photo badge", async ({ page }) => {
  await page.goto("/");
  const bot = page.getByTestId("bot-kami");
  await expect(bot).toHaveAttribute("aria-current", "true");
  const data = await page.evaluate(() => {
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = 256;
    const ctx = canvas.getContext("2d")!;
    ctx.fillStyle = "#637594";
    ctx.fillRect(0, 0, 256, 256);
    return canvas.toDataURL();
  });
  await mock("bots.set_avatar", { bot: "kami", data });
  await expect(bot.locator("img[data-own]")).toHaveAttribute("src", data);
  await emit({ event: "turn.start", bot: "kami" }, { event: "tool.start", bot: "kami", name: "web_search", tool_id: "q", detail: "demo" });
  // the current pose's corner (a fading-out corner sits under it for 160 ms after each change)
  const badge = bot.locator('[data-pose="search"] .wp-cur .wp-corner');
  await expect(badge).toBeVisible();
  await expect(bot.locator("img[data-own]")).toHaveAttribute("src", data);
  await expect(bot.locator("img[data-own]")).toHaveCSS("transform", "none");
  await expect(badge).toHaveCSS("animation-name", "wp-float");
  await page.emulateMedia({ reducedMotion: "reduce" });
  await expect(badge).toHaveCSS("animation-name", "none");
  const chosen = await page.evaluate(async () => {
    const path = "/src/addbot/faces.ts";
    return (await import(path)).facePicture("mochi");
  });
  await mock("bots.set_avatar", { bot: "kami", data: chosen });
  await expect(bot.locator('[data-rig="mochi"]')).toBeVisible();
  await expect(badge).toHaveCount(0);
  await expect(bot.locator(".wp-lens")).toHaveCSS("animation-name", "none");
  await emit({ event: "approval.request", bot: "kami", request_id: "waiting", command: "ls", choices: ["once", "deny"] });
  await expect(bot.locator("[data-pose]")).toHaveCount(0);
  await expect(bot.getByTestId("needs")).toBeVisible();
});
