// With no local Hermes, start opens setup: the default bot's face, one greeting, two plain steps (Get ready with
// Install; Connect an AI account, next in the chat), and Details (closed) holding the command, the full output and the
// way to a server over SSH. A person who never used a terminal reaches the bot's chat by pressing buttons, and a
// failed install is named in one sentence with Try again. `window.__OMHER_GATE__` stands in for the Tauri shell: it
// reports Hermes missing and plays scripted installer runs (one plan per Install press, the last one repeats).
import { expect, test, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { join } from "node:path";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const SHOTS = process.env.OMHER_SHOTS || "";
const CMD = "curl -fsSL https://raw.githubusercontent.com/rlaope/oh-my-hermes/main/install.sh | OMH_WITH_DESKTOP=0 sh -s -- omher";

test.use({ storageState: { cookies: [], origins: [] }, colorScheme: "dark" });

async function mock(op: string, params: Record<string, unknown> = {}): Promise<void> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  await new Promise<void>((res) => {
    ws.onmessage = () => res();
    ws.send(JSON.stringify({ id: "o1", op, ...params }));
  });
  ws.close();
}

test.beforeEach(async () => {
  await mock("mock.reset");
});

type Plan = { exit: number | null; lines: string[]; holdMs?: number };

const OK: Plan = { exit: 0, lines: ["OMH installer", "[hermes] Install Hermes Agent with its official installer (non-interactive)", "[ok] Hermes Agent", "[ok] done"] };
const OFFLINE: Plan = {
  exit: 1,
  lines: [
    "OMH installer",
    "[hermes] Install Hermes Agent with its official installer (non-interactive)",
    "curl: (6) Could not resolve host: raw.githubusercontent.com",
    "[failed] Could not download https://hermes-agent.nousresearch.com/install.sh",
  ],
};

/** Hermes missing until a run exits 0; each Install press plays the next plan (the last one repeats). */
async function stub(page: Page, plans: Plan[], ready = false) {
  await page.addInitScript(
    ({ plans, cmd, ready }) => {
      const w = window as unknown as Record<string, unknown>;
      let installed = ready;
      let n = 0;
      const calls: string[] = [];
      w.__setupCalls = calls;
      w.__OMHER_GATE__ = {
        status: async () => (installed ? { state: "ready" } : { state: "failed", error: "Hermes not found: install Hermes Agent first", missing: "hermes" }),
        retry: async () => void calls.push("retry"),
        installCommand: async () => cmd,
        install: async (onEvent: (e: unknown) => void) => {
          const plan = plans[Math.min(n++, plans.length - 1)];
          calls.push("install");
          for (const text of plan.lines) {
            onEvent({ kind: "line", text });
            await new Promise((r) => setTimeout(r, 20));
          }
          if (plan.holdMs) await new Promise((r) => setTimeout(r, plan.holdMs));
          onEvent({ kind: "exit", code: plan.exit });
          if (plan.exit === 0) installed = true;
          return plan.exit;
        },
      };
    },
    { plans, cmd: CMD, ready },
  );
}

/** With OMHER_SHOTS set: the screen as it is now, dark and light. */
async function shot(page: Page, name: string) {
  if (!SHOTS) return;
  mkdirSync(SHOTS, { recursive: true });
  for (const theme of ["dark", "light"] as const) {
    await page.evaluate((th) => (document.documentElement.dataset.theme = th), theme);
    await page.screenshot({ path: join(SHOTS, `firstrun-${name}-${theme}.png`), animations: "disabled" });
  }
  await page.evaluate(() => (document.documentElement.dataset.theme = "dark"));
}

const setupCalls = (page: Page) => page.evaluate(() => (window as unknown as { __setupCalls: string[] }).__setupCalls);

async function openSetup(page: Page) {
  await page.goto("/");
  await page.getByTestId("welcome-start").click();
}

test("welcome and setup switch languages in place, keeping start lowercase and installation separate", async ({ page }) => {
  await stub(page, [OK]);
  await page.goto("/");
  const welcome = page.getByTestId("welcome-screen");
  const start = page.getByTestId("welcome-start");
  await expect(welcome).toBeVisible();
  await expect(start).toBeVisible();
  await expect(start).toHaveText("start", { useInnerText: true });
  await expect(start).toBeFocused();
  await expect(page.getByTestId("setup-screen")).toHaveCount(0);
  await expect(page.getByTestId("setup-install")).toHaveCount(0);
  await expect(page.getByTestId("remote-host")).toHaveCount(0);
  await shot(page, "welcome");

  const languages = [
    ["en", "en", "Your agents. One terminal.", "Install"],
    ["ko", "ko", "여러 에이전트를 한 터미널에서.", "설치"],
    ["ja", "ja", "複数のエージェントを、ひとつのターミナルで。", "インストール"],
    ["zh", "zh-CN", "一个终端，多个智能体。", "安装"],
  ] as const;
  const navigations: string[] = [];
  page.on("framenavigated", (frame) => {
    if (frame === page.mainFrame()) navigations.push(frame.url());
  });
  const switchTo = async (lang: string, tag: string) => {
    const button = page.getByTestId("welcome-lang-" + lang);
    await button.click();
    await expect(button).toHaveAttribute("aria-pressed", "true");
    await expect(page.getByTestId("welcome-language").getByRole("button", { pressed: true })).toHaveCount(1);
    await expect(page.locator("html")).toHaveAttribute("lang", tag);
    expect(await page.evaluate(() => localStorage.getItem("omher.lang"))).toBe(lang);
  };
  for (const [lang, tag, promise] of languages) {
    await switchTo(lang, tag);
    await expect(page.getByTestId("welcome-promise")).toHaveText(promise);
    await expect(start).toBeVisible();
    await expect(start).toHaveText("start", { useInnerText: true });
    await expect(start).toHaveAccessibleName("start");
  }
  expect(await setupCalls(page)).toEqual([]);
  await start.click();
  await expect(welcome).toHaveCount(0);
  await expect(page.getByTestId("setup-install")).toHaveText("安装");
  await page.getByTestId("setup-details-toggle").click();
  for (const [lang, tag, , install] of languages) {
    await switchTo(lang, tag);
    await expect(page.getByTestId("setup-install")).toHaveText(install);
    await expect(page.getByTestId("setup-command")).toHaveText(CMD);
    await expect(page.getByTestId("gate-choice-remote")).toBeVisible();
  }
  expect(navigations).toEqual([]);
  expect(await setupCalls(page)).toEqual([]);

  // A real reload keeps the chosen language and the pending decision to install.
  await page.reload();
  await expect(page.getByTestId("setup-install")).toHaveText("安装");
  await expect(welcome).toHaveCount(0);
  expect(await setupCalls(page)).toEqual([]);
});

test("holding Enter on start cannot also install", async ({ page }) => {
  await stub(page, [OK]);
  await page.goto("/");
  await expect(page.getByTestId("welcome-start")).toBeFocused();
  await page.keyboard.down("Enter");
  await expect(page.getByTestId("setup-install")).toBeFocused();
  await page.keyboard.down("Enter"); // repeat while the same key is held
  await page.keyboard.up("Enter");
  expect(await setupCalls(page)).toEqual([]);
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("bot-default")).toHaveAttribute("aria-current", "true");
  expect(await setupCalls(page)).toEqual(["install"]);
});

test("the welcome mark animates once and respects reduced motion", async ({ page }) => {
  await stub(page, [OK]);
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await page.goto("/");
  const mark = page.getByTestId("welcome-mark");
  await expect(mark).toHaveCSS("animation-name", "welcome-mark");
  await expect(mark).toHaveCSS("animation-iteration-count", "1");
  await page.emulateMedia({ reducedMotion: "reduce" });
  await expect(mark).toHaveCSS("animation-name", "none");
  await expect(page.getByTestId("welcome-start")).toBeEnabled();
});

test("an existing Hermes goes straight to the app even with empty storage", async ({ page }) => {
  await stub(page, [OK], true);
  await page.goto("/");
  await expect(page.getByTestId("sidebar")).toBeVisible();
  await expect(page.getByTestId("welcome-screen")).toHaveCount(0);
  await expect(page.getByTestId("setup-screen")).toHaveCount(0);
  expect(await setupCalls(page)).toEqual([]);
});

test("a saved workspace bypasses welcome when Hermes needs reinstalling", async ({ page }) => {
  await stub(page, [OK]);
  await page.addInitScript(() => {
    localStorage.setItem("omher.resume", JSON.stringify({ v: 1, at: Date.now(), bot: "default", view: "chat", sessions: [], drafts: { default: "unsent" } }));
  });
  await page.goto("/");
  await expect(page.getByTestId("setup-install")).toBeVisible();
  await expect(page.getByTestId("welcome-screen")).toHaveCount(0);
  expect(await page.evaluate(() => JSON.parse(localStorage.getItem("omher.resume")!).drafts.default)).toBe("unsent");
  expect(await setupCalls(page)).toEqual([]);
});

test("Hermes missing: the face, the greeting and two steps, with no shell text until Details opens", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await stub(page, [OK]);
  await openSetup(page);
  const screen = page.getByTestId("setup-screen");
  await expect(screen).toBeVisible();
  await expect(page.getByTestId("setup-face")).toBeVisible();
  await expect(page.getByTestId("setup-head")).toHaveText("Hi. Let’s get your first bot ready.");
  await expect(page.getByTestId("setup-step-ready")).toContainText("Get ready");
  await expect(page.getByTestId("setup-step-connect")).toContainText("Connect an AI account");
  await expect(page.getByTestId("setup-step-connect")).toContainText("Next, in the chat.");
  await expect(page.getByTestId("setup-install")).toBeFocused();
  // nothing a terminal person would type is in view: no curl, no pipe, no command box, no SSH form
  expect(await screen.innerText()).not.toMatch(/curl|\| *sh|install\.sh|ssh /i);
  for (const id of ["setup-command", "setup-copy", "setup-log", "gate-choice-remote", "remote-host"]) await expect(page.getByTestId(id)).toHaveCount(0);
  await expect(page.getByTestId("setup-details-toggle")).toHaveAttribute("aria-expanded", "false");
  await shot(page, "first");
  // Details holds the command with Copy, and the way to a server
  await page.getByTestId("setup-details-toggle").click();
  await expect(page.getByTestId("setup-details-toggle")).toHaveAttribute("aria-expanded", "true");
  await expect(page.getByTestId("setup-command")).toHaveText(CMD);
  await expect(page.getByTestId("setup-copy")).toBeVisible();
  await expect(screen).toContainText("curl");
  await expect(page.getByTestId("gate-choice-remote")).toHaveText("Use Hermes on a server (SSH)");
});

test("install succeeds: a thin progress line and the newest output line, then the default bot's chat", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await mock("mock.ready", { bot: "default", ok: false });
  await stub(page, [{ ...OK, holdMs: 1200 }]);
  await openSetup(page);
  await page.getByTestId("setup-install").click();
  await expect(page.getByTestId("setup-install")).toHaveText("Installing…");
  await expect(page.getByTestId("setup-progress")).toBeVisible();
  await expect(page.getByTestId("setup-latest")).toHaveText("[ok] done");
  // the full output stays under Details
  await expect(page.getByTestId("setup-log")).toHaveCount(0);
  await shot(page, "running");
  await expect(page.getByTestId("setup-screen")).toHaveCount(0, { timeout: 5000 });
  await expect(page.getByTestId("bot-default")).toHaveAttribute("aria-current", "true");
  // step 2 happens here: the chat asks for an AI account
  await expect(page.getByTestId("connect-block")).toHaveAttribute("data-bot", "default");
});

test("while installing, the step line never shows curl or a shell command before Details", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const RAW: Plan = {
    exit: 0,
    holdMs: 1500,
    lines: [
      "OMH installer",
      "[hermes] Install Hermes Agent with its official installer (non-interactive)",
      "curl -fsSL https://hermes-agent.nousresearch.com/install.sh | bash",
      "curl: (28) Operation timed out after 3000 milliseconds",
    ],
  };
  await stub(page, [RAW]);
  await openSetup(page);
  await page.getByTestId("setup-install").click();
  await expect(page.getByTestId("setup-install")).toHaveText("Installing…");
  await expect(page.getByTestId("setup-latest")).toHaveText("[hermes] Install Hermes Agent with its official installer (non-interactive)");
  expect(await page.getByTestId("setup-screen").innerText()).not.toMatch(/curl|\| *(ba)?sh|install\.sh|ssh /i);
  await expect(page.getByTestId("setup-log")).toHaveCount(0);
});

test("install fails offline: one network sentence and Try again; the second attempt succeeds", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await stub(page, [OFFLINE, OK]);
  await openSetup(page);
  await page.getByTestId("setup-install").click();
  const failed = page.getByTestId("setup-failed");
  await expect(failed).toHaveText("Couldn’t reach the internet. Check your connection and try again.");
  await expect(failed).toHaveAttribute("data-kind", "network");
  await expect(page.getByTestId("setup-head")).toHaveText("Install didn’t finish");
  await expect(page.getByTestId("setup-install")).toHaveText("Try again");
  await expect(page.getByTestId("setup-install")).toBeFocused();
  // the curl line itself is not in view until Details opens
  expect(await page.getByTestId("setup-screen").innerText()).not.toContain("curl");
  await shot(page, "failed");
  await page.getByTestId("setup-details-toggle").click();
  await expect(page.getByTestId("setup-log")).toContainText("Could not resolve host");
  // Translation keeps the failed attempt and its output until an explicit retry.
  await page.getByTestId("welcome-lang-ko").click();
  await expect(page.getByTestId("setup-install")).toHaveText("다시 시도");
  await expect(failed).toHaveText("인터넷에 연결할 수 없었어요. 연결을 확인하고 다시 시도하세요.");
  await expect(page.getByTestId("setup-log")).toContainText("Could not resolve host");
  expect(await setupCalls(page)).toEqual(["install"]);
  await page.getByTestId("setup-install").click();
  await expect(page.getByTestId("setup-screen")).toHaveCount(0, { timeout: 5000 });
  await expect(page.getByTestId("bot-default")).toHaveAttribute("aria-current", "true");
  expect(await setupCalls(page)).toEqual(["install", "install"]);
});

for (const [name, plan, text] of [
  ["permission", { exit: 1, lines: ["mkdir: /usr/local/bin: Permission denied"] }, "This computer didn’t let the install write its files. Details shows where it stopped."],
  ["interrupted", { exit: 143, lines: ["[hermes] Install Hermes Agent"] }, "The install was stopped before it finished."],
  ["unknown", { exit: 2, lines: ["[failed] Install OMH package"] }, "Install stopped (code 2). Details shows why."],
] as const) {
  test(`a ${name} failure says so in one sentence`, async ({ page }) => {
    await stub(page, [{ exit: plan.exit, lines: [...plan.lines] }]);
    await openSetup(page);
    await page.getByTestId("setup-install").click();
    await expect(page.getByTestId("setup-failed")).toHaveText(text);
    await expect(page.getByTestId("setup-failed")).toHaveAttribute("data-kind", name);
    await expect(page.getByTestId("setup-install")).toHaveText("Try again");
  });
}

test("Details holds the SSH choice; its form opens and the way back returns to the steps", async ({ page }) => {
  await stub(page, [OK]);
  await openSetup(page);
  await page.getByTestId("setup-details-toggle").click();
  await page.getByTestId("gate-choices").getByTestId("gate-choice-remote").click();
  await expect(page.getByTestId("setup-head")).toHaveText("Use Hermes on a server");
  await expect(page.getByTestId("remote-host")).toBeFocused();
  await expect(page.getByTestId("setup-install")).toHaveCount(0);
  await page.getByTestId("gate-choice-install").click();
  await expect(page.getByTestId("setup-install")).toBeVisible();
  await expect(page.getByTestId("setup-steps")).toBeVisible();
});

test("the face breathes slowly, and stands still under reduced motion", async ({ page }) => {
  await stub(page, [{ ...OK, holdMs: 2000 }]);
  await openSetup(page);
  const face = page.getByTestId("setup-face");
  expect(await face.evaluate((el) => getComputedStyle(el).animationName)).toBe("gate-breathe");
  expect(await face.evaluate((el) => getComputedStyle(el).animationDuration)).toBe("3s");
  await page.emulateMedia({ reducedMotion: "reduce" });
  expect(await face.evaluate((el) => getComputedStyle(el).animationName)).toBe("none");
  // the running line stands still too
  await page.getByTestId("setup-install").click();
  await expect(page.getByTestId("setup-progress")).toBeVisible();
  expect(await page.getByTestId("setup-progress").evaluate((el) => getComputedStyle(el, "::after").animationName)).toBe("none");
});

for (const width of [1024, 1440]) {
  test(`at ${width}px nothing on the first screen overlaps, with Details open after a failure`, async ({ page }) => {
    await page.setViewportSize({ width, height: 800 });
    await stub(page, [OFFLINE]);
    await openSetup(page);
    await page.getByTestId("setup-install").click();
    await expect(page.getByTestId("setup-failed")).toBeVisible();
    await page.getByTestId("setup-details-toggle").click();
    await expect(page.getByTestId("setup-log")).toBeVisible();
    const boxes = await page.evaluate(() => {
      const ids = ["setup-face", "setup-head", "setup-step-ready", "setup-step-connect", "setup-details-toggle", "setup-command", "setup-log", "gate-choices"];
      return ids.map((id) => {
        const r = document.querySelector(`[data-testid="${id}"]`)!.getBoundingClientRect();
        return { id, top: r.top, bottom: r.bottom, left: r.left, right: r.right };
      });
    });
    for (const b of boxes) {
      expect(b.left, b.id).toBeGreaterThanOrEqual(0);
      expect(b.right, b.id).toBeLessThanOrEqual(width);
    }
    // stacked top to bottom, each below the one before
    for (let i = 1; i < boxes.length; i++) expect(boxes[i].top, `${boxes[i].id} under ${boxes[i - 1].id}`).toBeGreaterThanOrEqual(boxes[i - 1].bottom - 0.5);
  });
}
