// Add bot and New bot (plan B0-B5), against the mock bridge. B0: with 30 profiles outside the list in a 1280x600
// window, the popover stays inside the window, its list scrolls inside it and the SSH row stays visible and works;
// a search narrows the list, same-prefix profiles fold into one group row, and OMH's own runtime profile is never listed.
import { expect, test, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { join } from "node:path";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
// Screenshots stay out of the repo (OMHER_SHOTS_DIR, else Playwright's ignored test-results).
const SHOTS = process.env.OMHER_SHOTS_DIR || "test-results/addbot-create-shots";

async function mock(op: string, params: Record<string, unknown> = {}): Promise<any> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  const reply = await new Promise<any>((res) => {
    ws.onmessage = (m) => {
      const msg = JSON.parse(String(m.data));
      if (msg.id === "c1") res(msg);
    };
    ws.send(JSON.stringify({ id: "c1", op, ...params }));
  });
  ws.close();
  expect(reply.ok, JSON.stringify(reply)).toBe(true);
  return reply.result;
}

type Call = { op: string; params: Record<string, unknown> };
const calls = async (op: string): Promise<Call[]> => ((await mock("mock.calls")).calls as Call[]).filter((c) => c.op === op);

// a real machine's scratch profiles (00-spec: h2h5-{dsv4,glm,h55,kimi,o55,s55,sol62}-{omn,van}, rfaon, rfaoff) plus
// fourteen more, 30 in all, none of them in the sidebar list
const H2H5 = ["dsv4", "glm", "h55", "kimi", "o55", "s55", "sol62"].flatMap((m) => [`h2h5-${m}-omn`, `h2h5-${m}-van`]);
const THIRTY = [...H2H5, "rfaon", "rfaoff", ...Array.from({ length: 14 }, (_, i) => `scratch${String(i + 1).padStart(2, "0")}`)];

async function openPopover(page: Page) {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toBeVisible();
  await page.getByRole("button", { name: "Add a bot" }).click();
  await expect(page.getByTestId("addbot")).toBeVisible();
}

test.beforeEach(async () => {
  await mock("mock.reset");
});

test.describe("B0: the Add-bot popover fits the window", () => {
  test.use({ viewport: { width: 1280, height: 600 } });

  test("30 profiles: the popover stays in the window, the list scrolls inside it, and SSH is visible and works", async ({ page }) => {
    expect(THIRTY).toHaveLength(30);
    await mock("mock.manyBots", { names: THIRTY });
    // omh-tui is a profile here but not in the list: it must not be offered
    await page.addInitScript(() => localStorage.setItem("omher.roster", JSON.stringify(["kami", "friren", "default"])));
    await openPopover(page);
    const pop = page.locator(".ui-pop.ab-pop");
    const box = (await pop.boundingBox())!;
    expect(box.y + box.height).toBeLessThanOrEqual(600);
    await expect(page.getByTestId("addbot-omh-tui")).toHaveCount(0);
    const ssh = page.getByTestId("addbot-ssh");
    await expect(ssh).toBeInViewport({ ratio: 1 });
    await expect(page.getByTestId("addbot-new-open")).toBeInViewport({ ratio: 1 });
    // the list holds more than it shows and scrolls by itself
    const list = page.getByTestId("addbot-list");
    const { scroll, client } = await list.evaluate((el) => ({ scroll: el.scrollHeight, client: el.clientHeight }));
    expect(scroll).toBeGreaterThan(client);
    mkdirSync(SHOTS, { recursive: true });
    await page.screenshot({ path: join(SHOTS, "addbot-30-popover-dark.png"), animations: "disabled" });
    await page.emulateMedia({ colorScheme: "light" });
    await page.screenshot({ path: join(SHOTS, "addbot-30-popover-light.png"), animations: "disabled" });
    await ssh.click();
    await expect(page.getByTestId("peer-card")).toBeVisible();
  });

  test("a search narrows the list; same-prefix profiles fold into one group that opens and closes", async ({ page }) => {
    await mock("mock.manyBots", { names: THIRTY });
    await openPopover(page);
    // fourteen h2h5-* profiles are one row, closed
    const group = page.getByTestId("addbot-group-h2h5");
    await expect(group).toHaveText(/h2h5 · 14/);
    await expect(group).toHaveAttribute("aria-expanded", "false");
    await expect(page.getByTestId("addbot-h2h5-glm-omn")).toHaveCount(0);
    await group.click();
    await expect(group).toHaveAttribute("aria-expanded", "true");
    await expect(page.getByTestId("addbot-h2h5-glm-omn")).toBeVisible();
    await expect(page.getByTestId("addbot-h2h5-sol62-van")).toBeAttached();
    await group.click();
    await expect(page.getByTestId("addbot-h2h5-glm-omn")).toHaveCount(0);
    // rfaon and rfaoff have no dash: two plain rows
    await expect(page.getByTestId("addbot-rfaon")).toBeAttached();
    const search = page.getByTestId("addbot-search");
    await search.fill("kimi");
    await expect(page.getByTestId("addbot-list").locator(".ab-row")).toHaveCount(2);
    await expect(page.getByTestId("addbot-h2h5-kimi-omn")).toBeVisible();
    await search.fill("rfa omn");
    await expect(page.getByTestId("addbot-list").locator(".ab-row")).toHaveCount(0);
    await search.fill("rfa off");
    await expect(page.getByTestId("addbot-list").locator(".ab-row")).toHaveCount(1);
    await search.fill("zzz");
    await expect(page.getByTestId("addbot-nomatch")).toBeVisible();
    await search.fill("");
    await expect(page.getByTestId("addbot-group-h2h5")).toBeVisible();
    // Add from a group row brings that bot in
    await page.getByTestId("addbot-group-h2h5").click();
    await page.getByTestId("addbot-h2h5-glm-van").getByRole("button", { name: "Add" }).click();
    await expect(page.getByTestId("bot-h2h5-glm-van")).toHaveAttribute("aria-current", "true");
  });

  test("a short list has no search field", async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem("omher.roster", JSON.stringify(["kami"])));
    await openPopover(page);
    await expect(page.getByTestId("addbot-friren")).toBeVisible();
    await expect(page.getByTestId("addbot-omh-tui")).toHaveCount(0);
    await expect(page.getByTestId("addbot-search")).toHaveCount(0);
  });
});
