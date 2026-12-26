// The Diff tab's ship row (BOUNDARY rule 93): Commit, Push and Open PR, each only on its own press, against the mock
// bridge. Each step's result line is what the bridge said; a failure shows git's own words; a protected branch offers
// no Push.
import { expect, test, type Page } from "@playwright/test";
import { dockPanel } from "./panel-dock";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);

async function mock(op: string, params: Record<string, unknown> = {}): Promise<any> {
  const ws = new WebSocket(`ws://127.0.0.1:${MOCK}/?token=e2e`);
  await new Promise<void>((res, rej) => {
    ws.onopen = () => res();
    ws.onerror = () => rej(new Error("mock websocket error"));
  });
  const reply = await new Promise<any>((res) => {
    ws.onmessage = (m) => {
      const msg = JSON.parse(String(m.data));
      if (msg.id === "s1") res(msg);
    };
    ws.send(JSON.stringify({ id: "s1", op, ...params }));
  });
  ws.close();
  return reply.result;
}

const WRITES = ["panel.commit", "panel.push", "panel.open_pr"];
const writes = async () => ((await mock("mock.calls")).calls as { op: string; params: any }[]).filter((c) => WRITES.includes(c.op));

async function openDiff(page: Page, path: string) {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await page.getByTestId("places").click();
  await dockPanel(page);
  await page.getByTestId("panel-tab-diff").click();
  await expect(page.getByTestId("panel-diff-patch")).toBeVisible();
  await page.getByTestId("panel-diff-pick").selectOption(path);
}

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("commit, push and open a PR, each on its own press, with the result line of each", async ({ page }) => {
  await openDiff(page, "/w/gateway-keepalive");
  const ship = page.getByTestId("diff-ship");
  await expect(page.getByTestId("diff-ship-branch")).toHaveText("fix/keepalive");
  await expect(page.getByTestId("diff-ship-files")).toHaveText("3 of 3 files");
  // only Commit makes sense before anything is committed; nothing was written by opening the tab
  await expect(page.getByTestId("diff-ship-commit")).toBeEnabled();
  await expect(page.getByTestId("diff-ship-push")).toBeDisabled();
  await expect(page.getByTestId("diff-ship-pr")).toBeDisabled();
  expect(await writes()).toEqual([]);

  const msg = 'Lower idle_timeout to 55 — "재시도" fix\n\nUpstream closes at 60s.';
  await page.getByTestId("diff-ship-message").fill(msg);
  await page.getByTestId("diff-ship-commit").click();
  await expect(page.getByTestId("diff-ship-result")).toContainText("Committed c0ffee1 Lower idle_timeout to 55");
  let w = await writes();
  expect(w.map((c) => c.op)).toEqual(["panel.commit"]);
  expect(w[0].params).toMatchObject({ bot: "kami", path: "/w/gateway-keepalive", message: msg });
  // all three by name: a file the bot writes after this diff was read is not part of the commit
  expect(w[0].params.files).toEqual(["gateway/upstream.py", "tests/test_upstream.py", "notes/재시도.md"]);

  await expect(page.getByTestId("diff-ship-push")).toBeEnabled();
  await expect(page.getByTestId("diff-ship-ab")).toHaveText("not pushed");
  await page.getByTestId("diff-ship-push").click();
  await expect(page.getByTestId("diff-ship-result")).toContainText("Pushed fix/keepalive to origin");
  await expect(page.getByTestId("diff-ship-pr")).toBeEnabled();
  await expect(page.getByTestId("diff-ship-push")).toBeDisabled();

  await page.getByTestId("diff-ship-pr").click();
  await expect(page.getByTestId("diff-ship-url")).toHaveText("https://github.com/acme/gateway/pull/42");
  w = await writes();
  expect(w.map((c) => c.op)).toEqual(["panel.commit", "panel.push", "panel.open_pr"]);
  expect(w[2].params).toMatchObject({ title: 'Lower idle_timeout to 55 — "재시도" fix', body: "Upstream closes at 60s." });
  await expect(ship).toBeVisible();
});

test("unticked files go as a list; git's own error text is shown verbatim", async ({ page }) => {
  await openDiff(page, "/w/gateway-keepalive");
  await page.getByTestId("diff-ship-files").click();
  await page.getByTestId("diff-ship-list").getByText("notes/재시도.md").click();
  await expect(page.getByTestId("diff-ship-files")).toHaveText("2 of 3 files");
  await mock("mock.shipFail", { step: "commit" });
  await page.getByTestId("diff-ship-message").fill("x");
  await page.getByTestId("diff-ship-commit").click();
  await expect(page.getByTestId("diff-ship-result")).toHaveText("lint failed: gateway/upstream.py:41 line too long");
  await expect(page.getByTestId("diff-ship-result")).toHaveClass(/sh-bad/);
  const w = await writes();
  expect(w[0].params.files).toEqual(["gateway/upstream.py", "tests/test_upstream.py"]);
});

test("a main branch offers no Push and says why", async ({ page }) => {
  await openDiff(page, "/w/gateway");
  await expect(page.getByTestId("diff-ship-branch")).toHaveText("main");
  await expect(page.getByTestId("diff-ship-push")).toBeDisabled();
  await expect(page.getByTestId("diff-ship-block")).toHaveText("omher never pushes main. Start a feature branch first.");
  expect(await writes()).toEqual([]);
});

test("an SSH peer bot gets no ship row in the Diff tab", async ({ page }) => {
  await page.goto("/");
  await page.evaluate(() => localStorage.removeItem("omher.mockPeers"));
  await page.reload();
  await expect(page.getByTestId("bot-kami")).toBeVisible();
  await page.getByRole("button", { name: "Add a bot" }).click();
  await page.getByTestId("addbot-ssh").click();
  const card = page.getByTestId("peer-card");
  await expect(card).toBeVisible();
  await card.getByTestId("peer-host").fill("demo@host.example");
  await card.getByTestId("peer-label").fill("Mac mini");
  await card.getByTestId("peer-check").click();
  await expect(card.getByTestId("peer-found")).toBeVisible();
  await card.getByTestId("peer-connect").click();
  await expect(page.getByTestId("bot-mac-mini:mini")).toBeVisible();
  await page.getByTestId("bot-mac-mini:mini").click();
  await page.getByRole("button", { name: /^Panel/ }).click();
  await page.getByTestId("panel-tab-diff").click();
  await expect(page.getByTestId("panel-diff-patch")).toBeVisible();
  await expect(page.getByTestId("diff-ship")).toHaveCount(0);
  const shipCalls = ((await mock("mock.calls")).calls as { op: string }[]).filter((c) =>
    ["panel.ship_state", "panel.commit", "panel.push", "panel.open_pr"].includes(c.op),
  );
  expect(shipCalls).toEqual([]);
  await page.evaluate(() => localStorage.removeItem("omher.mockPeers"));
});

test("Branch scope switches via keyboard, hides DiffShip, notes uncommitted files, and names base..head in comments", async ({ page }) => {
  await openDiff(page, "/w/gateway-keepalive");
  const uncommTab = page.getByTestId("panel-diff-scope-uncommitted");
  const branchTab = page.getByTestId("panel-diff-scope-branch");
  await expect(uncommTab).toHaveAttribute("aria-selected", "true");
  await expect(uncommTab).toHaveAttribute("tabindex", "0");
  await expect(branchTab).toHaveAttribute("aria-selected", "false");
  await expect(branchTab).toHaveAttribute("tabindex", "-1");
  await expect(page.getByTestId("diff-ship")).toBeVisible();

  // Keyboard navigation switches to Branch and moves focus
  await uncommTab.focus();
  await page.keyboard.press("ArrowRight");
  await expect(branchTab).toBeFocused();
  await expect(branchTab).toHaveAttribute("aria-selected", "true");
  await expect(branchTab).toHaveAttribute("tabindex", "0");
  await expect(uncommTab).toHaveAttribute("tabindex", "-1");

  // Header shows short base..head commits, comparison ref + source, and uncommitted notice; DiffShip is absent
  await expect(page.getByTestId("panel-diff-branch-meta")).toContainText("a91b0c2..f123456");
  await expect(page.getByTestId("panel-diff-branch-meta")).toContainText("origin/main (remote HEAD, as of last fetch)");
  await expect(page.getByTestId("panel-diff-branch-uncommitted")).toContainText("3 uncommitted files");
  await expect(page.getByTestId("panel-diff-patch")).toContainText("gateway/config.py");
  await expect(page.getByTestId("diff-ship")).toHaveCount(0);
  expect(await writes()).toEqual([]);

  // Line comment in Branch hands over text naming base..head into the bot's composer draft
  await page.getByTestId("diff-line").first().focus();
  await page.keyboard.press("c");
  await page.getByTestId("diff-comment-input").fill("check keepalive default");
  await page.getByTestId("diff-comment-save").click();
  await page.getByTestId("diff-comments-send").click();
  await page.getByTestId("diff-send-bot").click();
  await expect(page.locator("textarea").first()).toHaveValue(/Review comments on fix\/keepalive \(a91b0c2\.\.f123456\) \(1\):/);

  // Clicking the uncommitted notice link returns to Uncommitted and restores DiffShip
  await page.getByTestId("panel-diff-branch-uncommitted").getByRole("button", { name: "Uncommitted" }).click();
  await expect(uncommTab).toHaveAttribute("aria-selected", "true");
  await expect(page.getByTestId("diff-ship")).toBeVisible();

  // On the comparison branch itself (main), Branch is unavailable with a stated reason
  await page.getByTestId("panel-diff-pick").selectOption("/w/gateway");
  await branchTab.click();
  await expect(page.getByTestId("panel-diff-unavailable")).toContainText("origin/main");
  await expect(page.getByTestId("diff-ship")).toHaveCount(0);
  expect(await writes()).toEqual([]);
});
