// A bot's backup model (BOUNDARY rule 71): Settings › Bots › <bot> lists Hermes' own fallback chain under the model line
// (`fallback.get`), Add picks from the bot's own model list and Remove takes one out, each sending the whole list through
// `fallback.set` (Hermes' `config set`); a chain written in Hermes' config is shown read-only. When Hermes switches a
// turn to the backup model, its marked status line leaves one lasting row in that chat.
// Shots (the section with one backup listed, the notice in a chat): OMHER_SHOTS=<dir>.
import { expect, test, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { join } from "node:path";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const SHOTS = process.env.OMHER_SHOTS || "";

test.use({ colorScheme: "dark" });

async function mock(op: string, params: Record<string, unknown> = {}): Promise<any> {
  const reply = await request(op, params);
  expect(reply.ok, JSON.stringify(reply)).toBe(true);
  return reply.result;
}
/** One request to the mock bridge, answered or refused. */
async function request(op: string, params: Record<string, unknown> = {}): Promise<any> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  const reply = await new Promise<any>((res) => {
    ws.onmessage = (m) => {
      const msg = JSON.parse(String(m.data));
      if (msg.id === "x1") res(msg);
    };
    ws.send(JSON.stringify({ id: "x1", op, ...params }));
  });
  ws.close();
  return reply;
}

type Call = { op: string; params: Record<string, unknown> };
const sets = async (): Promise<Call[]> => ((await mock("mock.calls")).calls as Call[]).filter((c) => c.op === "fallback.set");

async function shot(page: Page, name: string, el = page.locator("body")) {
  if (!SHOTS) return;
  mkdirSync(SHOTS, { recursive: true });
  await el.screenshot({ path: join(SHOTS, name) });
}

/** The row menu's Edit bot: the bot's page in Settings. */
async function botPage(page: Page, bot: string) {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await page.getByTestId(`bot-${bot}`).click({ button: "right" });
  await page.getByTestId("row-menu").getByRole("menuitem", { name: "Edit bot" }).click();
  await expect(page.getByTestId(`settings-page-bot-${bot}`)).toBeVisible();
}

async function pickTerra(page: Page) {
  const pop = page.getByTestId("backup-pop");
  await pop.getByTestId("backup-search").fill("terra");
  const option = pop.getByTestId("backup-opt");
  await expect(option).toHaveCount(1);
  await expect(option).toHaveAccessibleName("GPT-6.1 Terra");
  await option.click();
}

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("empty, then a backup added from the bot's own models, listed, and removed", async ({ page }) => {
  await botPage(page, "kami");
  const section = page.getByTestId("backup-model");
  await expect(section.getByTestId("backup-empty")).toHaveText(
    "No backup model: if Kami's model cannot respond, the turn stops. A backup model lets Hermes go on with another one.",
  );
  await expect(section).toContainText("A change applies from the next turn.");

  await section.getByTestId("backup-add").click();
  const pop = page.getByTestId("backup-pop");
  // the bot's own list (models.options), its main model left out; the mock's Claude (proxy) ids ("Opus 5.5") hold a
  // space, which omher cannot set, so that whole group is left out too
  await expect(pop.getByRole("group", { name: "OpenAI" }).getByTestId("backup-opt")).toHaveCount(2);
  await expect(pop.getByRole("group", { name: "Claude (proxy)" })).toHaveCount(0);
  await pop.getByTestId("backup-search").fill("grok");
  await expect(pop.getByTestId("backup-opt")).toHaveCount(1);
  await pop.getByTestId("backup-opt").click();
  await expect(section.getByTestId("backup-saving")).toBeVisible();
  await expect(section.getByTestId("backup-entry")).toHaveCount(1);
  await expect(section.getByTestId("backup-entry")).toContainText("OpenRouter · x-ai/grok-4.7");
  await expect(section.getByTestId("backup-saving")).toHaveCount(0);
  expect((await sets()).map((c) => c.params.chain)).toEqual([[{ provider: "openrouter", model: "x-ai/grok-4.7" }]]);
  // with the list it was built from
  expect((await sets())[0].params.base).toEqual([]);
  await shot(page, "backup-section.png", page.getByTestId("settings-view"));

  // a second one goes after it, and the picker no longer offers the first
  await section.getByTestId("backup-add").click();
  await pop.getByTestId("backup-search").fill("grok");
  await expect(pop.getByTestId("backup-none")).toBeVisible();
  await pickTerra(page);
  await expect(section.getByTestId("backup-entry")).toHaveCount(2);
  await expect(section.getByTestId("backup-entry").nth(1)).toContainText("OpenAI · gpt-6.1-terra");

  // Remove sends the list without it; the read after a reload is what was stored
  await section.getByTestId("backup-remove").first().click();
  await expect(section.getByTestId("backup-entry")).toHaveCount(1);
  await expect(section.getByTestId("backup-entry")).toContainText("gpt-6.1-terra");
  expect((await sets()).at(-1)!.params.chain).toEqual([{ provider: "openai", model: "gpt-6.1-terra" }]);
  await section.getByTestId("backup-remove").click();
  await expect(section.getByTestId("backup-empty")).toBeVisible();
  expect((await sets()).at(-1)!.params).toEqual({ bot: "kami", chain: [], base: [{ provider: "openai", model: "gpt-6.1-terra" }] });
});

test("a provider missing from the backup aliases does not keep rereading the chain or undo an edit", async ({ page }) => {
  let reads = 0;
  await page.routeWebSocket((url) => url.port === String(MOCK), (ws) => {
    const server = ws.connectToServer();
    ws.onMessage((raw) => {
      const msg = JSON.parse(String(raw));
      if (msg.op === "fallback.get" && msg.bot === "kami") {
        reads++;
        // The chat can use a provider from another profile that this config does not name.
        ws.send(JSON.stringify({ id: msg.id, ok: true, result: { chain: [], editable: true, ids: { other: "other" } } }));
        return;
      }
      server.send(raw);
    });
  });
  await botPage(page, "kami");
  const section = page.getByTestId("backup-model");
  await expect(section.getByTestId("backup-empty")).toBeVisible();
  await section.getByTestId("backup-add").click();
  await pickTerra(page);
  await expect(section.getByTestId("backup-entry")).toContainText("gpt-6.1-terra");
  expect(await sets()).toHaveLength(1);
  expect(reads).toBe(1);
});

test("a list changed elsewhere since the page read it is not written over: the page shows it as it is now", async ({ page }) => {
  await botPage(page, "kami");
  const section = page.getByTestId("backup-model");
  await expect(section.getByTestId("backup-empty")).toBeVisible();
  // someone else (Hermes' own `hermes fallback add`, another omher) sets a backup model after the page read none
  await mock("mock.fallback", { bot: "kami", chain: [{ provider: "openrouter", model: "x-ai/grok-4.7" }] });
  await section.getByTestId("backup-add").click();
  await pickTerra(page);
  await expect(section.getByTestId("backup-error")).toHaveText("The backup models were changed elsewhere; this is the list as it is now.");
  await expect(section.getByTestId("backup-entry")).toHaveCount(1);
  await expect(section.getByTestId("backup-entry")).toContainText("OpenRouter · x-ai/grok-4.7");
  expect(await mock("fallback.get", { bot: "kami" })).toEqual({
    chain: [{ provider: "openrouter", model: "x-ai/grok-4.7" }],
    editable: true,
    // each provider of the list and the bot's own, as the bridge compares it
    ids: { openrouter: "openrouter", "claude-proxy": "claude-proxy" },
  });
  // Capture the value at autofocus. Waiting for an empty field before filling would hide a late reset.
  const reopened = await page.evaluateHandle(() => {
    const values: string[] = [];
    document.addEventListener("focusin", function record(e) {
      if (!(e.target instanceof HTMLInputElement) || e.target.dataset.testid !== "backup-search") return;
      values.push(e.target.value);
      document.removeEventListener("focusin", record);
    });
    return values;
  });
  // the next press builds on the fresh list
  await section.getByTestId("backup-add").click();
  await pickTerra(page);
  expect(await reopened.jsonValue()).toEqual([""]);
  await expect(section.getByTestId("backup-entry")).toHaveCount(2);
  await expect(section.getByTestId("backup-error")).toHaveCount(0);
});

test("the picker offers nothing the bridge refuses: a provider's alias names the same route", async ({ page }) => {
  // Hermes reads `openai` as `openrouter` (the mock keeps that one alias): a listed openai · x-ai/grok-4.7 is the
  // OpenRouter grok, so the picker does not offer it again
  await mock("mock.fallback", { bot: "kami", chain: [{ provider: "openai", model: "x-ai/grok-4.7" }] });
  await botPage(page, "kami");
  const section = page.getByTestId("backup-model");
  await expect(section.getByTestId("backup-entry")).toHaveCount(1);
  await section.getByTestId("backup-add").click();
  const pop = page.getByTestId("backup-pop");
  await pop.getByTestId("backup-search").fill("grok");
  await expect(pop.getByTestId("backup-none")).toBeVisible();
  await pop.getByTestId("backup-search").fill("qwen3");
  await expect(pop.getByTestId("backup-opt")).toHaveCount(1);
  await pop.getByTestId("backup-opt").click();
  await expect(section.getByTestId("backup-entry")).toHaveCount(2);
  await expect(section.getByTestId("backup-error")).toHaveCount(0);
});

test("the mock, as the bridge, takes the bot's own model in any case as no backup model", async () => {
  await mock("chat.set_model", { bot: "kami", provider: "openai", model: "gpt-6.1-terra" });
  const reply = await request("fallback.set", { bot: "kami", chain: [{ provider: "OpenAI", model: "GPT-6.1-Terra" }], base: [] });
  expect(reply.ok).toBe(false);
  expect(reply.error.code).toBe("bad_request");
  expect(reply.error.message).toContain("own model");
});

test("a stale backup matching the bot's current main model is tagged and dropped when adding or removing backups", async ({ page }) => {
  await mock("chat.set_model", { bot: "kami", provider: "openai", model: "gpt-6.1-terra" });
  await mock("mock.fallback", {
    bot: "kami",
    chain: [{ provider: "openai", model: "gpt-6.1-terra" }],
  });
  await botPage(page, "kami");
  const section = page.getByTestId("backup-model");
  await expect(section.getByTestId("backup-entry")).toHaveCount(1);
  await expect(section.getByTestId("backup-own")).toHaveText("current main model");

  // Adding another model drops the stale own-model entry while sending the original chain as `base`
  await section.getByTestId("backup-add").click();
  const pop = page.getByTestId("backup-pop");
  await pop.getByTestId("backup-search").fill("grok");
  await pop.getByTestId("backup-opt").click();
  await expect(section.getByTestId("backup-error")).toHaveCount(0);
  await expect(section.getByTestId("backup-entry")).toHaveCount(1);
  await expect(section.getByTestId("backup-entry")).toContainText("OpenRouter · x-ai/grok-4.7");
  await expect(section.getByTestId("backup-own")).toHaveCount(0);
  const last = (await sets()).at(-1)!;
  expect(last.params.base).toEqual([{ provider: "openai", model: "gpt-6.1-terra" }]);
  expect(last.params.chain).toEqual([{ provider: "openrouter", model: "x-ai/grok-4.7" }]);

  // Removing a different entry when a stale own-model entry is present also succeeds by dropping the stale entry
  await mock("mock.fallback", {
    bot: "kami",
    chain: [
      { provider: "openai", model: "gpt-6.1-terra" },
      { provider: "openrouter", model: "x-ai/grok-4.7" },
      { provider: "openrouter", model: "qwen/qwen3-coder" },
    ],
  });
  await botPage(page, "kami");
  await expect(section.getByTestId("backup-entry")).toHaveCount(3);
  await expect(section.getByTestId("backup-own")).toHaveCount(1);
  await section.getByTestId("backup-remove").nth(2).click();
  await expect(section.getByTestId("backup-error")).toHaveCount(0);
  await expect(section.getByTestId("backup-entry")).toHaveCount(1);
  await expect(section.getByTestId("backup-entry")).toContainText("OpenRouter · x-ai/grok-4.7");
});

test("Hermes' refusal shows its words, and the list stays as Hermes keeps it", async ({ page }) => {
  await mock("mock.fallback", { bot: "kami", fail: "✗ Value for 'fallback_providers' is not valid YAML/JSON — nothing was written." });
  await botPage(page, "kami");
  const section = page.getByTestId("backup-model");
  await section.getByTestId("backup-add").click();
  await pickTerra(page);
  await expect(section.getByTestId("backup-error")).toContainText("nothing was written");
  await expect(section.getByTestId("backup-empty")).toBeVisible();
});

test("a chain written in Hermes' config is shown read-only", async ({ page }) => {
  await mock("mock.fallback", {
    bot: "kami",
    editable: false,
    chain: [{ provider: "custom", model: "local-llm", custom: true }, { provider: "openrouter", model: "x-ai/grok-4.7" }],
  });
  await botPage(page, "kami");
  const section = page.getByTestId("backup-model");
  await expect(section.getByTestId("backup-entry")).toHaveCount(2);
  await expect(section.getByTestId("backup-entry").first()).toContainText("custom · local-llm");
  await expect(section.getByTestId("backup-entry").first()).toContainText("set in Hermes");
  await expect(section.getByTestId("backup-readonly")).toHaveText(
    "This list was written in Hermes' config, and omher will not rewrite it.",
  );
  await expect(section.getByTestId("backup-add")).toHaveCount(0);
  await expect(section.getByTestId("backup-remove")).toHaveCount(0);
  expect(await sets()).toEqual([]);
});

test("a switch to the backup model during a turn leaves a compact expandable pill in that chat", async ({ page }) => {
  await page.goto("/");
  await page.getByTestId("bot-friren").click();
  await expect(page.getByTestId("bot-friren")).toHaveAttribute("aria-current", "true");
  const line =
    "⚠️ Model fallback: Sonnet 5.5 via claude-proxy could not respond (rate limit: HTTP 429: All credentials are cooling down); using x-ai/grok-4.7 via openrouter. Primary retry eligible in ~22701 s; recovery is not guaranteed.";
  const expectedDetail =
    "Sonnet 5.5 via claude-proxy could not respond (rate limit: HTTP 429: All credentials are cooling down); using x-ai/grok-4.7 via openrouter. Primary retry eligible in ~22701 s; recovery is not guaranteed.";
  const ev = (event: string, extra: Record<string, unknown> = {}) => ({ event, bot: "friren", ...extra });
  await mock("mock.emit", { events: [ev("turn.start"), ev("status", { text: line, fallback: true })] });
  const notice = page.getByTestId("backup-notice");
  const toggle = notice.getByTestId("backup-toggle");
  await expect(notice).toHaveCount(1);
  // collapsed by default: quiet one-line model switch pill, verbose HTTP 429 detail stays hidden
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await expect(toggle).toHaveAttribute("aria-label", /Sonnet 5\.5 → x-ai\/grok-4\.7/);
  await expect(toggle).toContainText("Sonnet 5.5");
  await expect(toggle).toContainText("x-ai/grok-4.7");
  await expect(toggle).toContainText("rate limit");
  await expect(notice.getByTestId("system-detail")).toHaveCount(0);
  // compact single row without dead pseudo-element spacer height, and painted with a real surface token
  const box = await notice.boundingBox();
  expect(box && box.height).toBeLessThan(48);
  const pillBg = await toggle.evaluate((el) => getComputedStyle(el).backgroundColor);
  expect(pillBg).not.toBe("rgba(0, 0, 0, 0)");
  // the passing status line still says it while the turn runs
  await expect(page.getByTestId("activity").last()).toContainText("Model fallback");
  await mock("mock.emit", { events: [ev("status", { text: "Retrying (2/3)" }), ev("turn.end", { outcome: "done" })] });
  // the turn ran no tool: once it ends it leaves no line, and the notice pill stays
  await expect(page.locator("[data-testid=activity][data-state=live]")).toHaveCount(0);
  await expect(notice).toHaveCount(1);
  await shot(page, "backup-notice.png");

  // clicking the pill expands Hermes' full switch sentence; clicking again collapses it
  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  const controlsId = await toggle.getAttribute("aria-controls");
  expect(controlsId).toBeTruthy();
  await expect(notice.getByTestId("backup-detail-card")).toHaveAttribute("id", controlsId!);
  await expect(notice).toContainText("Hermes switched to a backup model");
  await expect(notice.getByTestId("system-detail")).toHaveText(expectedDetail);
  await shot(page, "backup-notice-open.png");

  // its title and reason follow a language change made after the switch
  await page.getByTestId("nav-settings").click();
  await page.getByTestId("language").getByRole("radio", { name: "한국어" }).click();
  await page.getByTestId("bot-friren").click();
  await expect(notice).toHaveCount(1);
  await expect(toggle).toContainText("한도 초과");
  await toggle.click();
  await expect(notice).toContainText("Hermes가 예비 모델로 전환했어요");
  await expect(notice.getByTestId("system-detail")).toHaveText(expectedDetail);
});
