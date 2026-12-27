// SSH peers in the UI, against the mock bridge and the browser's mock peers host (BOUNDARY rule 31):
// 1. sidebar `+` -> Connect over SSH: host suggestions from ~/.ssh/config, Check shows the exact ssh command, the
//    remote Hermes and its bots; Cancel comes first; only Connect adds the computer, and its bots join the list;
// 2. the SSH marker on the sidebar row, the chat header, the bot card and the bot page, with the host in the tooltip,
//    and the link state (reconnecting / failed) on the header marker;
// 3. a bot asked "connect the Mac mini" answers with an omher-peer block: a Connect over SSH chip under the reply opens
//    the same card prefilled with "Proposed by"; an invalid draft shows a disabled chip with the reason;
// 4. errors in plain words: key refused (with ssh-copy-id), unreachable, Hermes missing;
// 5. folder chats and Restart refuse a bot on another computer; Settings › Remote machines removes one after asking.
// Shots (dark and light, animations off): OMHER_SHOTS=<dir>.
import { expect, test, type Page } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { join } from "node:path";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const SHOTS = process.env.OMHER_SHOTS || "";

async function mock(op: string, params: Record<string, unknown> = {}): Promise<any> {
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
const calls = async (): Promise<{ op: string; params: Record<string, unknown> }[]> => (await mock("mock.calls")).result.calls;

async function shot(page: Page, name: string) {
  if (!SHOTS) return;
  mkdirSync(SHOTS, { recursive: true });
  await page.screenshot({ path: join(SHOTS, name), animations: "disabled" });
}

async function open(page: Page, theme: "dark" | "light" = "dark") {
  await page.emulateMedia({ colorScheme: theme });
  await page.goto("/");
  await page.evaluate(() => localStorage.removeItem("omher.mockPeers"));
  await page.reload();
  await expect(page.getByTestId("bot-kami")).toBeVisible();
}

/** The whole attach flow through the sidebar `+`, ending with the remote bot in the list. */
async function attachMini(page: Page, label = "Mac mini") {
  await page.getByRole("button", { name: "Add a bot" }).click();
  await page.getByTestId("addbot-ssh").click();
  const card = page.getByTestId("peer-card");
  await expect(card).toBeVisible();
  await card.getByTestId("peer-host").fill("demo@host.example");
  await card.getByTestId("peer-label").fill(label);
  await card.getByTestId("peer-check").click();
  await expect(card.getByTestId("peer-found")).toBeVisible();
  await card.getByTestId("peer-connect").click();
  await expect(card).toHaveCount(0);
  await expect(page.locator('button.bot[data-testid$=":mini"]')).toBeVisible();
}

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("sidebar + → Connect over SSH: suggestions, Check, the exact command, Cancel first, then Connect", async ({ page }) => {
  await open(page);
  await page.getByRole("button", { name: "Add a bot" }).click();
  const pop = page.getByTestId("addbot");
  await expect(pop.getByTestId("addbot-ssh")).toContainText("Connect over SSH");
  await shot(page, "peer-popover-dark.png");
  await pop.getByTestId("addbot-ssh").click();
  const card = page.getByTestId("peer-card");
  // suggestions from ~/.ssh/config (the mock host's: no wildcard patterns)
  await expect(card.getByTestId("peer-suggestions")).toContainText("mini");
  await card.getByRole("button", { name: "build-box" }).click();
  await expect(card.getByTestId("peer-host")).toHaveValue("build-box");
  await expect(card.getByTestId("peer-label")).toHaveValue("build-box");
  // a host the shell refuses cannot be checked
  await card.getByTestId("peer-host").fill("-oProxyCommand=sh");
  await expect(card.getByTestId("peer-host-bad")).toBeVisible();
  await expect(card.getByTestId("peer-check")).toBeDisabled();
  await card.getByTestId("peer-host").fill("demo@host.example");
  await card.getByTestId("peer-label").fill("Mac mini");
  await card.getByTestId("peer-check").click();
  const found = card.getByTestId("peer-found");
  await expect(found).toBeVisible();
  // shown one option per line; read back as one line it is the shell's exact argv
  const shown = (await card.getByTestId("peer-command").innerText()).replace(/ \\\n\s*/g, " ");
  expect(shown).toMatch(/^ssh -o BatchMode=yes -o ConnectTimeout=10 .* -L 127\.0\.0\.1:\d+:127\.0\.0\.1:\d+ -- demo@host\.example sh -c '<remote script>'$/);
  await expect(card.getByTestId("peer-command")).toContainText("-o BatchMode=yes \\\n");
  await expect(card.getByTestId("peer-hermes")).toContainText("Hermes 0.23.1 · Python 3.14.9");
  await expect(card.getByTestId("peer-bots")).toContainText("mini");
  // Cancel first, Connect second
  const buttons = card.locator(".upd-dlg-f button");
  await expect(buttons.nth(0)).toHaveText("Cancel");
  await expect(buttons.nth(1)).toHaveText("Connect");
  await card.locator("#peer-card-t").click();
  await shot(page, "peer-confirm-dark.png");
  // the probe read hello and bots.list only; nothing attached before Connect
  expect((await calls()).map((c) => c.op).filter((op) => op.startsWith("peers."))).toEqual(["peers.probe"]);
  await card.getByTestId("peer-connect").click();
  await expect(card).toHaveCount(0);
  // the new computer's bots join the sidebar list and the first one opens
  await expect(page.getByTestId("bot-mac-mini:mini")).toBeVisible();
  await expect(page.getByTestId("head-ssh")).toContainText("SSH · Mac mini");
  const attach = (await calls()).filter((c) => c.op === "peers.attach");
  expect(attach.map((c) => [c.params.peer, c.params.label, c.params.host])).toEqual([["mac-mini", "Mac mini", "demo@host.example"]]);
});

test("the SSH marker: sidebar row, chat header, bot card and page; link state on the header", async ({ page }) => {
  await open(page);
  await attachMini(page);
  const row = page.getByTestId("ssh-mark-mac-mini:mini");
  await expect(row).toContainText("SSH");
  await expect(row).toContainText("Mac mini");
  await expect(row).toHaveAttribute("title", /demo@host\.example/);
  // the local bots carry none
  await expect(page.getByTestId("ssh-mark-kami")).toHaveCount(0);
  // readable at the type scale's floor (11px), in the row's own line, with the label ending in an ellipsis when long
  const size = (sel: string) => row.locator(sel).evaluate((el) => parseFloat(getComputedStyle(el).fontSize));
  expect(await size(".ssh-k")).toBeGreaterThanOrEqual(11);
  expect(await size(".ssh-l")).toBeGreaterThanOrEqual(11);
  const rowBox = (await page.getByTestId("bot-mac-mini:mini").locator(".bot-r1").boundingBox())!;
  const markBox = (await row.boundingBox())!;
  expect(markBox.y).toBeGreaterThanOrEqual(rowBox.y - 1);
  expect(markBox.y + markBox.height).toBeLessThanOrEqual(rowBox.y + rowBox.height + 1);
  await expect(row.locator(".ssh-l")).toHaveCSS("text-overflow", "ellipsis");
  await expect(page.getByTestId("bot-mac-mini:mini").locator(".bot-nt")).toHaveText("mini");
  expect(await page.getByTestId("bot-mac-mini:mini").locator(".bot-nt").evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
  await page.getByTestId("bot-mac-mini:mini").click();
  const head = page.getByTestId("head-ssh");
  await expect(head).toContainText("SSH · Mac mini");
  await expect(page.getByTestId("timeline")).toContainText("All 412 tests passed");
  await shot(page, "peer-marker-dark.png");
  // the link drops: the header says so, then it comes back
  await page.evaluate(() => (window as any).__omherPeerState("mac-mini", { state: "reconnecting", attempt: 1, kind: "dropped" }));
  await expect(head).toHaveAttribute("data-state", "reconnecting");
  await expect(head).toContainText("reconnecting");
  await page.evaluate(() => (window as any).__omherPeerState("mac-mini", { state: "failed", kind: "auth", reason: "Permission denied (publickey)." }));
  await expect(head).toContainText("key refused");
  await expect(head).toHaveAttribute("title", /did not accept your ssh key/);
  await shot(page, "peer-marker-failed-dark.png");
  await page.evaluate(() => (window as any).__omherPeerState("mac-mini", { state: "connected", kind: undefined, reason: "" }));
  await expect(head).toHaveAttribute("data-state", "connected");
  // Settings: the bot card and the bot's page
  await page.keyboard.press(process.platform === "darwin" ? "Meta+," : "Control+,");
  await page.getByTestId("settings-nav-bots").click();
  await expect(page.getByTestId("card-ssh-mac-mini:mini")).toContainText("Mac mini");
  await page.getByTestId("bot-card-mac-mini:mini").click();
  await expect(page.getByTestId("page-ssh")).toContainText("SSH · Mac mini");
  await page.emulateMedia({ colorScheme: "light" });
  await page.getByTestId("bot-mac-mini:mini").click();
  await expect(page.getByTestId("head-ssh")).toBeVisible();
  await shot(page, "peer-marker-light.png");
});

test("a long computer name ends in an ellipsis on the row; the name and the time keep their room", async ({ page }) => {
  await open(page);
  await attachMini(page, "Build server in the office rack");
  const bot = page.locator('button.bot[data-testid$=":mini"]');
  const mark = bot.locator(".ssh-mark");
  const label = mark.locator(".ssh-l");
  await expect(label).toHaveText("Build server in the office rack");
  expect(await label.evaluate((el) => el.scrollWidth > el.clientWidth)).toBe(true);
  // the name is whole, never cut for the marker
  expect(await bot.locator(".bot-nt").evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
  const name = (await bot.locator(".bot-nt").boundingBox())!;
  const markBox = (await mark.boundingBox())!;
  const r1 = (await bot.locator(".bot-r1").boundingBox())!;
  expect(markBox.x).toBeGreaterThanOrEqual(name.x + name.width);
  expect(markBox.x + markBox.width).toBeLessThanOrEqual(r1.x + r1.width);
  await shot(page, "peer-marker-long-dark.png");
});

for (const theme of ["dark", "light"] as const) {
test(`a bot asked to connect the Mac mini drafts it (${theme}): the chip opens the same card, prefilled, Proposed by`, async ({ page }) => {
  await open(page, theme);
  await page.getByTestId("bot-friren").click();
  await page.getByTestId("composer").fill("맥미니 헤르메스 붙여줘");
  await page.getByTestId("send").click();
  // the bridge added its one note to the turn; the person's bubble shows only what they typed
  await expect.poll(async () => (await mock("mock.submits")).result.submits.at(-1)?.text ?? "").toContain("```omher-peer");
  await expect(page.getByTestId("bubble-user").last().locator(".b")).toHaveText("맥미니 헤르메스 붙여줘");
  const chip = page.getByTestId("peer-chip");
  await expect(chip).toBeVisible();
  await expect(chip).toContainText("Connect over SSH");
  await expect(chip).toContainText("Mac mini");
  // the chip stands for the block: no raw JSON and no user@host in the bubble above it
  const reply = page.getByTestId("bubble-bot").last();
  await expect(reply.locator(".b")).toContainText("SSH");
  await expect(reply.locator("pre")).toHaveCount(0);
  await expect(reply.locator(".b")).not.toContainText("host.example");
  await shot(page, `peer-chip-${theme}.png`);
  expect((await calls()).some((c) => c.op === "peers.attach")).toBe(false); // the chip alone connects nothing
  await chip.click();
  const card = page.getByTestId("peer-card");
  await expect(card.getByTestId("peer-by")).toHaveText("Proposed by Friren");
  await expect(card.getByTestId("peer-host")).toHaveValue("demo@host.example");
  await expect(card.getByTestId("peer-label")).toHaveValue("Mac mini");
  await card.getByTestId("peer-check").click();
  await expect(card.getByTestId("peer-found")).toBeVisible();
  await card.locator("#peer-card-t").click();
  await shot(page, `peer-chip-card-${theme}.png`);
  await card.getByTestId("peer-cancel").click();
  await expect(card).toHaveCount(0);
  expect((await calls()).some((c) => c.op === "peers.attach")).toBe(false);
});
}

test("an invalid draft shows a disabled chip with its reason", async ({ page }) => {
  await open(page);
  await page.getByTestId("bot-kami").click();
  const text = 'Try this.\n\n```omher-peer\n{"host": "-oProxyCommand=sh", "label": "x"}\n```\n\n```omher-peer\n{not json}\n```';
  await mock("mock.emit", { events: [{ event: "turn.start", bot: "kami" }, { event: "message", bot: "kami", id: "bad-draft", text }, { event: "turn.end", bot: "kami", outcome: "done" }] });
  const chips = page.getByTestId("peer-chip");
  await expect(chips).toHaveCount(2);
  await expect(chips.nth(0)).toBeDisabled();
  await expect(chips.nth(0)).toHaveAttribute("data-why", "host");
  await expect(chips.nth(0)).toContainText("not a host omher can use");
  await expect(chips.nth(1)).toHaveAttribute("data-why", "json");
});

for (const theme of ["dark", "light"] as const) {
  test(`errors in plain words (${theme}): key refused, unreachable, Hermes missing`, async ({ page }) => {
    await open(page, theme);
    await page.getByRole("button", { name: "Add a bot" }).click();
    await page.getByTestId("addbot-ssh").click();
    const card = page.getByTestId("peer-card");
    await card.getByTestId("peer-host").fill("demo@denied");
    await card.getByTestId("peer-label").fill("Mac mini");
    await card.getByTestId("peer-check").click();
    const fail = card.getByTestId("peer-fail");
    await expect(fail).toHaveAttribute("data-kind", "auth");
    await expect(fail).toContainText("did not accept your ssh key");
    await expect(fail).toContainText("ssh-copy-id demo@denied");
    await expect(card.getByTestId("peer-check")).toHaveText("Check again");
    await expect(card.getByTestId("peer-connect")).toHaveCount(0);
    await card.locator("#peer-card-t").click();
    await shot(page, `peer-error-${theme}.png`);
    await card.getByTestId("peer-host").fill("nowhere");
    await card.getByTestId("peer-check").click();
    await expect(fail).toHaveAttribute("data-kind", "unreachable");
    await expect(fail).toContainText("Could not reach nowhere");
    await card.getByTestId("peer-host").fill("bare");
    await card.getByTestId("peer-check").click();
    const sshOnly = card.getByTestId("peer-ssh-only");
    await expect(sshOnly).toBeVisible();
    await expect(sshOnly).toContainText("Hermes is not installed");
    await expect(card.getByTestId("peer-connect")).toHaveText("Connect for terminals");
    expect((await calls()).some((c) => c.op.startsWith("peers."))).toBe(false);
  });
}

test("connecting a computer without Hermes saves it as an SSH-only terminal peer", async ({ page }) => {
  await open(page);
  await page.getByRole("button", { name: "Add a bot" }).click();
  await page.getByTestId("addbot-ssh").click();
  const card = page.getByTestId("peer-card");
  await card.getByTestId("peer-host").fill("bare");
  await card.getByTestId("peer-label").fill("Lab Mac");
  await card.getByTestId("peer-check").click();
  await expect(card.getByTestId("peer-ssh-only")).toBeVisible();
  await card.getByTestId("peer-connect").click();
  await expect(card).toHaveCount(0);
  // Available in the New terminal device picker as an SSH-only machine
  await page.getByTestId("session-new").or(page.getByTestId("session-start")).first().click();
  await page.getByTestId("session-device-trigger").click();
  await expect(page.getByTestId("session-device-lab-mac")).toContainText("Lab Mac");
  await expect(page.getByTestId("session-device-lab-mac")).toContainText("SSH");
});

test("a remote bot: folder chats and Restart refuse it; Settings removes the computer after asking once", async ({ page }) => {
  await open(page);
  await attachMini(page);
  const restart = await mock("bots.restart", { bot: "mac-mini:mini" });
  expect(restart.ok).toBe(false);
  expect(restart.error.code).toBe("remote_bot");
  const folder = await mock("folder.open", { bot: "mac-mini:mini", cwd: "/tmp" });
  expect(folder.error.code).toBe("remote_bot");
  await page.keyboard.press(process.platform === "darwin" ? "Meta+," : "Control+,");
  await page.getByTestId("settings-nav-general").click();
  const section = page.getByTestId("remote-machines");
  await expect(section.getByTestId("remote-mac-mini")).toContainText("demo@host.example");
  await section.getByTestId("remote-remove-mac-mini").click();
  await expect(section).toContainText("Remove Mac mini?");
  await section.getByTestId("remote-remove-yes-mac-mini").click();
  await expect(section.getByTestId("remote-mac-mini")).toHaveCount(0);
  await expect(page.getByTestId("bot-mac-mini:mini")).toHaveCount(0);
  expect((await calls()).some((c) => c.op === "peers.detach")).toBe(true);
});

test("Settings › Remote machines shows when the link was up, the next try, and its history newest first", async ({ page }) => {
  await open(page);
  await attachMini(page);
  await page.keyboard.press(process.platform === "darwin" ? "Meta+," : "Control+,");
  await page.getByTestId("settings-nav-general").click();
  const row = page.getByTestId("remote-machines").getByTestId("remote-mac-mini");
  // the shell's status after a link that was up 40 s and dropped 20 s ago, then waiting 8 s
  await page.evaluate(() => {
    const now = Date.now();
    (window as any).__omherPeerState("mac-mini", {
      state: "reconnecting",
      attempt: 3,
      kind: "dropped",
      url: undefined,
      connected_at: now - 60_000,
      retry_at: now + 8_000,
      events: [
        { at: now - 60_000, what: "connected" },
        { at: now - 20_000, what: "dropped", kind: "dropped", reason: "Connection to host.example closed by remote host." },
        { at: now - 20_000, what: "retrying", wait: 8 },
      ],
    });
  });
  const line = row.getByTestId("remote-line-mac-mini");
  // last connected when it dropped, not when it came up
  await expect(line).toContainText(/next try in [5-8]s · last connected 2\ds ago/);
  // the countdown ticks
  await expect(line).toContainText(/next try in [0-6]s/, { timeout: 4000 });
  const toggle = row.getByTestId("remote-history-mac-mini");
  await expect(toggle).toHaveText("History (3)");
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  const items = row.getByTestId("remote-events-mac-mini").locator("li");
  await expect(items).toHaveCount(3);
  await expect(items.nth(0)).toContainText("retrying in 8s");
  await expect(items.nth(1)).toContainText("dropped");
  await expect(items.nth(1)).toContainText("Connection to host.example closed by remote host.");
  await expect(items.nth(2)).toContainText(/1m ago/);
  await expect(items.nth(2)).toContainText("connected");
  await shot(page, "peer-history-dark.png");
  // back up: the line says for how long, the history stays
  await page.evaluate(() => (window as any).__omherPeerState("mac-mini", { state: "connected", kind: undefined, retry_at: undefined, connected_at: Date.now() - 3 * 60_000 }));
  await expect(line).toContainText("up for 3m");
  await expect(items).toHaveCount(3);
  await toggle.click();
  await expect(row.getByTestId("remote-events-mac-mini")).toHaveCount(0);
});

test("the card warns when the host names this computer, and not for another one", async ({ page }) => {
  await open(page);
  await page.getByRole("button", { name: "Add a bot" }).click();
  await page.getByTestId("addbot-ssh").click();
  const card = page.getByTestId("peer-card");
  const warn = card.getByTestId("peer-this-computer");
  for (const host of ["localhost", "me@127.0.0.1", "mybox", "MyBox.local"]) {
    await card.getByTestId("peer-host").fill(host);
    await expect(warn, host).toContainText(`${host} is this computer`);
  }
  await card.getByTestId("peer-host").fill("demo@host.example");
  await expect(warn).toHaveCount(0);
  // a warning, not a refusal: Check still runs
  await card.getByTestId("peer-host").fill("mybox");
  await expect(card.getByTestId("peer-check")).toBeEnabled();
});

test("a remote bot has threads (#3172): the row's + opens one, a send goes into it, its page lists it", async ({ page }) => {
  await open(page);
  await attachMini(page);
  const key = "mac-mini:mini";
  await page.getByTestId(`bot-row-${key}`).hover();
  await page.getByTestId(`bot-new-${key}`).click();
  await expect.poll(async () => (await calls()).filter((c) => c.op === "thread.create" && c.params.bot === key).length).toBe(1);
  const create = (await calls()).find((c) => c.op === "thread.create" && c.params.bot === key)!;
  expect(create.params.cwd).toBeUndefined(); // no folder from this computer
  const chat = page.getByTestId("thread-chat");
  await expect(chat).toHaveAttribute("data-thread", /^(?!pending-)/);
  const id = (await chat.getAttribute("data-thread"))!;
  await expect(page.getByTestId("composer")).toBeFocused();
  await page.getByTestId("composer").fill("tail the nightly build log");
  await page.keyboard.press("Enter");
  await expect
    .poll(async () => (await calls()).filter((c) => c.op === "chat.send" && c.params.bot === key && c.params.session === id).length)
    .toBe(1);
  // nothing went to that bot's main chat
  expect((await calls()).some((c) => c.op === "chat.send" && c.params.bot === key && c.params.session === undefined)).toBe(false);
  await shot(page, "peer-thread-dark.png");
  // its page lists the thread instead of saying threads are this computer's only
  await page.getByTestId(`bot-${key}`).click({ button: "right" });
  await page.getByTestId("row-menu").getByRole("menuitem", { name: "Edit bot" }).click();
  await expect(page.getByTestId("bot-sections")).toBeVisible();
  await expect(page.getByTestId("bp-threads").getByTestId("bp-thread")).toHaveCount(1);
  // folder chats and Restart still refuse it, and so does a folder from this computer for a new thread
  expect((await mock("thread.create", { bot: key, cwd: "/tmp" })).error.code).toBe("remote_bot");
  expect((await mock("folder.open", { bot: key, cwd: "/tmp" })).error.code).toBe("remote_bot");
});

test("ko: the card and the marker read in Korean", async ({ page }) => {
  await open(page);
  await page.evaluate(() => localStorage.setItem("omher.lang", "ko"));
  await page.reload();
  await page.getByRole("button", { name: "봇 추가" }).click();
  await expect(page.getByTestId("addbot-ssh")).toContainText("SSH로 연결");
  await page.getByTestId("addbot-ssh").click();
  await expect(page.getByTestId("peer-card")).toContainText("다른 컴퓨터의 Hermes");
  await expect(page.getByTestId("peer-card")).not.toContainText("peer.");
});

test("a saved computer comes back on the next start without changing the list the person keeps", async ({ page }) => {
  await open(page);
  await attachMini(page);
  // take its bot off the list, then start again: the link reattaches, the bot stays off the list (the + offers it)
  await page.getByTestId("bot-mac-mini:mini").click({ button: "right" });
  await page.getByTestId("row-remove").click();
  await expect(page.getByTestId("bot-mac-mini:mini")).toHaveCount(0);
  await page.reload();
  await expect(page.getByTestId("bot-kami")).toBeVisible();
  await expect.poll(async () => (await calls()).filter((c) => c.op === "peers.attach").length).toBe(2);
  await expect(page.getByTestId("bot-mac-mini:mini")).toHaveCount(0);
  await page.getByRole("button", { name: "Add a bot" }).click();
  await page.getByTestId("addbot-tab-here").click();
  await expect(page.getByTestId("addbot-mac-mini:mini")).toContainText("SSH");
});

test("a remote bot's row menu has no Restart; a local bot's keeps it", async ({ page }) => {
  await open(page);
  await attachMini(page);
  await page.getByTestId("bot-mac-mini:mini").click({ button: "right" });
  const menu = page.getByTestId("row-menu");
  await expect(menu).toBeVisible();
  await expect(menu.getByTestId("row-restart")).toHaveCount(0);
  await expect(menu.getByTestId("row-remove")).toBeVisible();
  await page.keyboard.press("Escape");
  await page.getByTestId("bot-kami").click({ button: "right" });
  await expect(page.getByTestId("row-menu").getByTestId("row-restart")).toBeVisible();
});

test("removing the computer whose bot is open leaves a bot open, not Pick a bot", async ({ page }) => {
  await open(page);
  await attachMini(page);
  await page.getByTestId("bot-mac-mini:mini").click();
  await page.keyboard.press(process.platform === "darwin" ? "Meta+," : "Control+,");
  await page.getByTestId("settings-nav-general").click();
  const section = page.getByTestId("remote-machines");
  await section.getByTestId("remote-remove-mac-mini").click();
  await section.getByTestId("remote-remove-yes-mac-mini").click();
  await expect(page.getByTestId("bot-mac-mini:mini")).toHaveCount(0);
  await page.keyboard.press(process.platform === "darwin" ? "Meta+," : "Control+,");
  await expect(page.getByTestId("chat-empty")).toHaveCount(0);
  await expect(page.getByTestId("composer")).toBeVisible();
});

test("cancelling the card while Check runs closes the tunnel the check opened", async ({ page }) => {
  await open(page);
  await page.evaluate(() => {
    const h = (window as unknown as { __omherPeers: { checkClose: (id: string) => Promise<void> } }).__omherPeers;
    const closed: string[] = [];
    (window as unknown as { __closed: string[] }).__closed = closed;
    const orig = h.checkClose.bind(h);
    h.checkClose = (id: string) => (closed.push(id), orig(id));
  });
  await page.getByRole("button", { name: "Add a bot" }).click();
  await page.getByTestId("addbot-ssh").click();
  const card = page.getByTestId("peer-card");
  await card.getByTestId("peer-host").fill("demo@host.example");
  await card.getByTestId("peer-label").fill("Mac mini");
  await card.getByTestId("peer-check").click();
  await card.getByTestId("peer-cancel").click();
  await expect(card).toHaveCount(0);
  await expect.poll(() => page.evaluate(() => (window as unknown as { __closed: string[] }).__closed.length)).toBe(1);
});

test("Windows OpenSSH never offers a POSIX terminal when Hermes is missing", async ({ page }) => {
  await open(page);
  await page.getByRole("button", { name: "Add a bot" }).click();
  await page.getByTestId("addbot-ssh").click();
  const card = page.getByTestId("peer-card");
  const windows = card.getByRole("checkbox", { name: /Windows OpenSSH/ });
  await expect(windows).toBeVisible();
  await expect(windows).not.toBeChecked();
  await card.getByTestId("peer-host").fill("demo@box");
  await card.getByTestId("peer-check").click();
  await expect(card.getByTestId("peer-found")).toBeVisible();
  await windows.check();
  await expect(card.getByTestId("peer-connect")).toHaveCount(0);
  await card.getByTestId("peer-host").fill("demo@bare");
  await card.getByTestId("peer-check").click();
  await expect(card.getByTestId("peer-fail")).toHaveAttribute("data-kind", "no_hermes");
  await expect(card.getByTestId("peer-ssh-only")).toHaveCount(0);
});

test("peer Check: composition, blank label, delayed close and Windows handoff survive reload", async ({ page }) => {
  await open(page);
  await page.getByRole("button", { name: "Add a bot" }).click();
  await page.getByTestId("addbot-ssh").click();
  await page.evaluate(() => {
    const w = window as any;
    const peer = w.__omherPeers;
    w.peerCalls = [];
    for (const name of ["check", "checkClose", "add"]) {
      const original = peer[name].bind(peer);
      peer[name] = async (...args: unknown[]) => {
        w.peerCalls.push([name, ...args]);
        if (name === "checkClose") await new Promise((resolve) => (w.finishClose = resolve));
        return original(...args);
      };
    }
  });
  await page.getByTestId("peer-host").fill("demo@box");
  await page.getByTestId("peer-check").click();
  await expect(page.getByTestId("peer-found")).toBeVisible();
  const label = page.getByTestId("peer-label");
  await label.fill("서울");
  await label.dispatchEvent("keydown", { key: "Enter", isComposing: true });
  await label.dispatchEvent("keydown", { key: "Enter", keyCode: 229 });
  await label.fill("   ");
  await expect(page.getByTestId("peer-connect")).toBeDisabled();
  await label.press("Enter");
  await expect(page.getByTestId("peer-found")).toBeVisible();
  await label.fill("Box");
  await page.getByRole("checkbox", { name: /Windows OpenSSH/ }).check();
  await label.press("Enter");
  const before = [["check", "demo@box", undefined, "posix"], ["checkClose", "c1"]];
  expect(await page.evaluate(() => (window as any).peerCalls)).toEqual(before);
  await page.evaluate(() => (window as any).finishClose());
  await expect(page.getByTestId("peer-command")).toContainText("powershell.exe");
  const preview = page.getByTestId("peer-found").locator("details.peer-script");
  await preview.locator("summary").click();
  await expect(preview.locator("pre")).toContainText("OMHER_PEER_BOOT");
  await page.getByTestId("peer-connect").click();
  await expect(page.getByTestId("peer-card")).toHaveCount(0);
  expect(await page.evaluate(() => (window as any).peerCalls)).toEqual([
    ...before, ["check", "demo@box", undefined, "windows"], ["add", "Box", "demo@box", undefined, "c2", "hermes", "windows"],
  ]);
  await page.reload();
  await expect(page.getByTestId("bot-kami")).toBeVisible();
  expect(await page.evaluate(() => (window as any).__omherPeers.list())).toMatchObject([{ host: "demo@box", bootstrap: "windows" }]);
});

test("a stalled bot lookup times out and releases the Check exactly once", async ({ page }) => {
  await open(page);
  await page.getByRole("button", { name: "Add a bot" }).click();
  await page.getByTestId("addbot-ssh").click();
  await page.clock.install();
  await page.evaluate(() => {
    const w = window as any;
    const peer = w.__omherPeers;
    const close = peer.checkClose.bind(peer);
    w.closedChecks = [];
    peer.checkClose = (id: string) => {
      w.closedChecks.push(id);
      return close(id);
    };
    const send = WebSocket.prototype.send;
    WebSocket.prototype.send = function (data) {
      if (typeof data === "string" && JSON.parse(data).op === "peers.probe") {
        w.pendingProbe = true;
        return;
      }
      send.call(this, data);
    };
  });
  await page.getByTestId("peer-host").fill("demo@box");
  await page.getByTestId("peer-check").click();
  await expect.poll(() => page.evaluate(() => (window as any).pendingProbe)).toBe(true);
  await page.clock.fastForward(15_000);
  await expect(page.getByTestId("peer-fail")).toHaveAttribute("data-kind", "timeout");
  const closed = () => page.evaluate(() => (window as any).closedChecks);
  expect(await closed()).toEqual(["c1"]);
  await page.getByTestId("peer-cancel").click();
  expect(await closed()).toEqual(["c1"]);
});

test("a computer that finishes connecting does not take the chat the person went on to", async ({ page }) => {
  await open(page);
  await page.getByRole("button", { name: "Add a bot" }).click();
  await page.getByTestId("addbot-ssh").click();
  const card = page.getByTestId("peer-card");
  await card.getByTestId("peer-host").fill("demo@host.example");
  await card.getByTestId("peer-label").fill("Mac mini");
  await card.getByTestId("peer-check").click();
  await expect(card.getByTestId("peer-found")).toBeVisible();
  await mock("mock.attachDelay", { ms: 1200 });
  await card.getByTestId("peer-connect").click();
  await expect(card).toHaveCount(0);
  await page.getByTestId("bot-friren").click();
  await page.getByTestId("composer").click();
  await page.keyboard.type("words for Friren");
  await expect(page.getByTestId("bot-mac-mini:mini")).toBeVisible({ timeout: 5000 }); // listed all the same
  await page.waitForTimeout(300);
  await page.keyboard.press("Enter");
  await expect.poll(async () => (await calls()).filter((c) => c.op === "chat.send").map((c) => c.params.bot)).toEqual(["friren"]);
});

const MINI_LINK = { peer: "mac-mini", label: "Mac mini", host: "demo@host.example", url: `ws://127.0.0.1:5999/?token=${"0".repeat(32)}` };
test("the open bot's computer is removed while the person types: Home, and the words go to no other bot", async ({ page }) => {
  await open(page);
  await attachMini(page);
  await page.getByTestId("bot-mac-mini:mini").click();
  await expect(page.getByTestId("header")).toContainText("Mac mini");
  await page.getByTestId("composer").click();
  await page.keyboard.type("private words");
  await mock("peers.detach", { peer: "mac-mini" });
  await expect(page.getByTestId("header")).toHaveCount(0);
  await expect(page.getByTestId("composer")).toHaveCount(0);
  await expect(page.getByTestId("home-computer-gone")).toContainText("Mac mini was removed from omher");
  await page.keyboard.type(" and more");
  await page.keyboard.press("Enter");
  await mock("peers.attach", MINI_LINK);
  await page.getByTestId("bot-mac-mini:mini").click();
  await expect(page.getByTestId("composer")).toHaveValue("private words"); // kept for the bot it was typed to
  expect((await calls()).filter((c) => c.op === "chat.send")).toEqual([]);
});

test("the bridge does not know the open bot's computer for a moment: the chat stays, and so does what is typed", async ({ page }) => {
  await open(page);
  await attachMini(page);
  await page.getByTestId("bot-mac-mini:mini").click();
  await expect(page.getByTestId("header")).toContainText("Mac mini");
  const box = page.getByTestId("composer");
  await box.click();
  await page.keyboard.type("private words");
  await mock("mock.forgetPeer", { peer: "mac-mini" });
  await expect(page.getByTestId("send")).toBeDisabled();
  await page.keyboard.type(" and more");
  await page.keyboard.press("Enter");
  await expect(box).toHaveValue("private words and more");
  await expect(page.getByTestId("header")).toContainText("Mac mini");
  expect((await calls()).filter((c) => c.op === "chat.send")).toEqual([]);
  await mock("peers.attach", MINI_LINK);
  await expect(page.getByTestId("send")).toBeEnabled();
  await expect(box).toBeFocused();
  await page.keyboard.press("Enter");
  await expect.poll(async () => (await calls()).filter((c) => c.op === "chat.send").map((c) => [c.params.bot, c.params.text])).toEqual([["mac-mini:mini", "private words and more"]]);
});
