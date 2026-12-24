// Small faults of the pages outside the chat, held by measurement: words clear of a segment's edge, one height for a
// button, an icon in the middle of its tile, cards that do not touch, and the keyboard back on the button that opened
// a dialog.
import { expect, test, type Locator, type Page } from "@playwright/test";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const NOW = Math.floor(Date.now() / 1000);

async function mock(op: string, params: Record<string, unknown> = {}): Promise<any> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  const reply = await new Promise<any>((res) => {
    ws.onmessage = (m) => {
      const msg = JSON.parse(String(m.data));
      if (msg.id === "pd1") res(msg);
    };
    ws.send(JSON.stringify({ id: "pd1", op, ...params }));
  });
  ws.close();
  expect(reply.ok, JSON.stringify(reply)).toBe(true);
  return reply.result;
}

async function settings(page: Page, nav: string) {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await page.getByTestId("nav-settings").click();
  await page.getByTestId(`settings-nav-${nav}`).click();
}

/** The smallest space between the words of `sel`'s elements and their own left and right edges. */
const inset = (page: Page, sel: string) =>
  page.evaluate((s) => {
    const all = [...document.querySelectorAll(s)].map((e) => {
      const range = document.createRange();
      range.selectNodeContents(e);
      const words = range.getBoundingClientRect();
      const box = e.getBoundingClientRect();
      return Math.min(words.left - box.left, box.right - words.right);
    });
    return all.length ? Math.min(...all) : -1;
  }, sel);

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("Settings › Usage: the words of a quota source stay clear of the segment's edges", async ({ page }) => {
  await settings(page, "usage");
  await expect(page.getByTestId("usage-source-row-codex")).toBeVisible();
  expect(await inset(page, "[data-testid^='usage-source-row-'] .mseg button")).toBeGreaterThanOrEqual(9.5);
});

test("Room board: Unblock is as tall as the other buttons and as wide as its note", async ({ page }) => {
  await mock("mock.board", {
    board: {
      state: "ok",
      board: "default",
      boards: ["default"],
      hermes_version_ok: true,
      min: "0.23.5",
      dispatcher_presence: "observed",
      selection_capped: false,
      tasks: [
        {
          id: "t_00000021", title: "Pick the release date", status: "blocked", lane: "blocked", evidence: "blocked", assignee: "kami",
          parents: [], children: [], created_at: NOW - 240, updated_at: NOW - 20, started_at: NOW - 200, completed_at: null, runs: 1,
          retry_pending: false, block_reason: "Needs a date",
        },
      ],
    },
  });
  await mock("mock.roomSeed", { room_id: "room-eng", name: "Engineering", members: ["kami", "friren"] });
  await page.setViewportSize({ width: 1440, height: 860 });
  await page.goto("/");
  await page.getByTestId("side-room-room-eng").click();
  const unblock = page.getByTestId("room-card-unblock");
  await expect(unblock).toBeVisible();
  const b = (await unblock.boundingBox())!;
  const note = (await page.locator(".rmb-note-in").boundingBox())!;
  expect(b.height).toBeCloseTo(28, 0);
  expect(b.width).toBeCloseTo(note.width, 0);
});

test("Settings › Memory: the icon sits in the middle of its tile", async ({ page }) => {
  await settings(page, "memory");
  const tile = page.locator(".mem-head-ic");
  await expect(tile).toBeVisible();
  const t = (await tile.boundingBox())!;
  const i = (await tile.locator("svg").boundingBox())!;
  expect(i.x + i.width / 2).toBeCloseTo(t.x + t.width / 2, 0);
  expect(i.y + i.height / 2).toBeCloseTo(t.y + t.height / 2, 0);
});

test("Settings › Accounts: an empty GitHub list keeps its line inside the card", async ({ page }) => {
  await settings(page, "accounts");
  const line = page.getByTestId("accounts-github").locator(".st-grp > .st-note");
  await expect(line).toBeVisible();
  const gap = await line.evaluate((e) => {
    const range = document.createRange();
    range.selectNodeContents(e);
    const words = range.getBoundingClientRect();
    const card = e.parentElement!.getBoundingClientRect();
    return { top: words.top - card.top, left: words.left - card.left, bottom: card.bottom - words.bottom };
  });
  expect(gap.top).toBeGreaterThanOrEqual(10);
  expect(gap.left).toBeGreaterThanOrEqual(12);
  expect(Math.abs(gap.top - gap.bottom)).toBeLessThanOrEqual(1);
});

test("Bot page: no two cards touch", async ({ page }) => {
  await settings(page, "bots");
  await page.getByTestId("bot-card-kami").click();
  await expect(page.getByTestId("bp-thread-mode-group")).toBeVisible();
  const gap = await page.evaluate(() => {
    const top = document.querySelector("[data-testid=bp-thread-mode-group]")!;
    return top.getBoundingClientRect().top - top.previousElementSibling!.getBoundingClientRect().bottom;
  });
  expect(gap).toBeGreaterThanOrEqual(10);
});

test("Settings › Providers: the model count ends at the row's padding, and Add key takes its place under the pointer", async ({ page }) => {
  await settings(page, "providers");
  const row = page.getByTestId("provider-row-openrouter");
  await expect(row).toBeVisible();
  const head = page.locator(".pv-head", { has: row });
  const end = async () => {
    const h = (await head.boundingBox())!;
    const c = (await head.locator(".pv-chev").boundingBox())!;
    return h.x + h.width - (c.x + c.width);
  };
  const rest = await end();
  expect(rest).toBeCloseTo(12, 0);
  await head.hover();
  const key = page.getByTestId("provider-key-openrouter");
  await expect(key).toHaveCSS("opacity", "1");
  await expect(head.locator(".pv-count")).toHaveCSS("opacity", "0");
  expect(await end()).toBe(rest);
  const k = (await key.boundingBox())!;
  const c = (await head.locator(".pv-chev").boundingBox())!;
  expect(k.x + k.width).toBeLessThanOrEqual(c.x);
  // the keyboard reaches it without the pointer
  await page.mouse.move(0, 0);
  await row.focus();
  await page.keyboard.press("Tab");
  await expect(key).toBeFocused();
  await expect(key).toHaveCSS("opacity", "1");
});

test("Escape in New bot returns the keyboard to Add a bot", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  const add = page.getByRole("button", { name: "Add a bot" });
  await add.click();
  await expect(page.getByTestId("addbot-name")).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("addbot")).toHaveCount(0);
  await expect(add).toBeFocused();
});

test("New bot returns the keyboard to Add a bot when the press did not focus it (WebKit on macOS)", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  const add = page.getByRole("button", { name: "Add a bot" });
  await add.evaluate((b: HTMLButtonElement) => ((document.activeElement as HTMLElement | null)?.blur(), b.click()));
  await expect(page.getByTestId("addbot-name")).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(add).toBeFocused();
});

test("Escape in Delete bot returns the keyboard to the button or the row that opened it", async ({ page }) => {
  await settings(page, "bots");
  await page.getByTestId("bot-card-friren").click();
  const open = page.getByTestId("bp-delete-open");
  await open.evaluate((b: HTMLButtonElement) => ((document.activeElement as HTMLElement | null)?.blur(), b.click()));
  await expect(page.getByTestId("delete-name")).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("delete-dialog")).toHaveCount(0);
  await expect(open).toBeFocused();

  await page.getByTestId("bot-friren").hover();
  await page.getByTestId("bot-more-friren").click();
  await page.getByTestId("row-delete").click();
  await expect(page.getByTestId("delete-name")).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("delete-dialog")).toHaveCount(0);
  await expect(page.getByTestId("bot-more-friren")).toBeFocused();
});

/** Deletes the bot the open dialog names, by keyboard and pointer as a person does. */
async function confirmDelete(page: Page, bot: string) {
  await page.getByTestId("delete-name").fill(bot);
  await page.getByTestId("delete-go").click();
  await expect(page.getByTestId("delete-dialog")).toHaveCount(0);
  await expect(page.getByTestId(`bot-${bot}`)).toHaveCount(0);
}

for (const [bot, next] of [["friren", "default"], ["omh-tui", "default"]] as const) {
  test(`deleting ${bot} from its row moves the keyboard to the row beside it`, async ({ page }) => {
    await page.goto("/");
    await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
    await page.getByTestId(`bot-${bot}`).hover();
    await page.getByTestId(`bot-more-${bot}`).click();
    await page.getByTestId("row-delete").click();
    await confirmDelete(page, bot);
    await expect(page.getByTestId(`bot-${next}`)).toBeFocused();
  });
}

test("deleting a bot from its Settings page moves the keyboard to All bots in the list of pages", async ({ page }) => {
  await settings(page, "bots");
  await page.getByTestId("bot-card-friren").click();
  await page.getByTestId("bp-delete-open").click();
  await confirmDelete(page, "friren");
  await expect(page.getByTestId("settings-page-bots")).toBeVisible();
  await expect(page.getByTestId("settings-nav-bots")).toBeFocused();
});

test("Escape in Connect over SSH returns the keyboard to Add a bot, from New bot and from the list of bots here", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  const add = page.getByRole("button", { name: "Add a bot" });
  for (const here of [false, true]) {
    await add.click();
    if (here) await page.getByTestId("addbot-tab-here").click();
    await page.getByTestId("addbot-ssh").click();
    await expect(page.getByTestId("peer-host")).toBeFocused();
    await page.keyboard.press("Escape");
    await expect(page.getByTestId("peer-card")).toHaveCount(0);
    await expect(add).toBeFocused();
  }
});

test("Escape in Connect over SSH returns the keyboard to the Terminals and Settings buttons that open it", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  const back = async (opener: Locator) => {
    await opener.click();
    await expect(page.getByTestId("peer-host")).toBeFocused();
    await page.keyboard.press("Escape");
    await expect(page.getByTestId("peer-card")).toHaveCount(0);
    await expect(opener).toBeFocused();
  };
  await back(page.getByTestId("session-add-machine"));
  await page.getByTestId("nav-settings").click();
  await page.getByTestId("settings-nav-general").click();
  await back(page.getByTestId("remote-add"));
});
