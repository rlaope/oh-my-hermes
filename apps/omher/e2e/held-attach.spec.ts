// A picture sent while the bot works goes into Hermes' own queue at once (`chat.send` with `queued` and its
// attachment_ids), never held in the app; a reload then shows the bubble as typed with the picture Hermes saved, read
// back through media.read. Only behind a message the app itself holds (a `/` command typed mid-turn) does the picture
// wait in the app: a reload then cannot keep its bytes, so the bubble keeps its file row and says the files were not
// kept (never a text-only bubble that would go out without the picture), and the words go back to the box.
// Shots (light, 2x): OMHER_SHOTS=<dir> OMHER_TAG=before|after.
import { expect, test, type Page } from "@playwright/test";
import { mkdirSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const SHOTS = process.env.OMHER_SHOTS || "";
const TAG = process.env.OMHER_TAG || "after";
const PNG = readFileSync(join(dirname(fileURLToPath(import.meta.url)), "fixtures", "media", "chart.png"));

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
const sendOps = async () =>
  ((await mock("mock.calls")).calls as { op: string; params: any }[]).filter((c) => c.op === "chat.attach" || c.op === "chat.send");

test.beforeEach(async () => {
  await mock("mock.reset");
  await mock("mock.manual", { bot: "kami" });
});

/** kami's chat with a turn running (the test ends it). */
async function running(page: Page) {
  await page.emulateMedia({ colorScheme: "light" });
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await expect(page.getByTestId("bubble-user").first()).toBeVisible();
  await page.getByTestId("composer").fill("Refactor the gateway retry code");
  await page.getByTestId("composer").press("Enter");
  await expect(page.getByTestId("stop")).toBeVisible();
}
/** A real PNG pasted into the box, as a screenshot from the clipboard arrives. */
async function pastePng(page: Page) {
  await page.getByTestId("composer").evaluate((el, b64) => {
    const bin = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
    const d = new DataTransfer();
    d.items.add(new File([bin], "wiper.png", { type: "image/png" }));
    el.dispatchEvent(new ClipboardEvent("paste", { clipboardData: d, bubbles: true, cancelable: true }));
  }, PNG.toString("base64"));
  await expect(page.getByTestId("attach-chip")).toHaveCount(1);
}
async function shoot(page: Page, name: string) {
  if (!SHOTS) return;
  mkdirSync(SHOTS, { recursive: true });
  await page.waitForTimeout(300);
  await page.getByTestId("timeline").screenshot({ path: join(SHOTS, `${TAG}-${name}.png`) });
}

test("a picture sent mid-turn goes to Hermes' queue at once with its attachment_ids, before the turn ends", async ({ page }) => {
  await running(page);
  await pastePng(page);
  await page.getByTestId("composer").fill("wiper photo, take a look");
  await page.getByTestId("composer").press("Enter");
  // out while the turn still runs: attached, then sent queued with its attachment id
  await expect.poll(async () => (await sendOps()).map((c) => [c.op, c.params.name ?? c.params.text])).toEqual([
    ["chat.send", "Refactor the gateway retry code"],
    ["chat.attach", "wiper.png"],
    ["chat.send", "wiper photo, take a look"],
  ]);
  const sent = (await sendOps())[2].params;
  expect(sent.queued).toBe(true);
  expect(sent.attachment_ids).toHaveLength(1);
  await expect(page.getByTestId("stop")).toBeVisible();
  const row = page.locator("[data-testid=bubble-user]", { hasText: "wiper photo" });
  await expect(row).not.toHaveAttribute("data-held", /.*/);
  await expect(row.getByTestId("media-image").locator("img")).toHaveJSProperty("naturalWidth", 480);
  await shoot(page, "queued");
  await mock("mock.endTurn", { bot: "kami", outcome: "done" });
  await page.waitForTimeout(800);
  expect((await sendOps()).length).toBe(3); // nothing goes out again when the turn ends
});

test("after a reload the bubble shows the words as typed and the picture Hermes saved, no model-only text", async ({ page }) => {
  await running(page);
  await pastePng(page);
  await page.getByTestId("composer").fill("여기 잘림");
  await page.getByTestId("composer").press("Enter");
  await expect.poll(async () => (await sendOps()).length).toBe(3);
  await mock("mock.endTurn", { bot: "kami", outcome: "done" });
  await page.reload();
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  const row = page.getByTestId("bubble-user").filter({ hasText: "여기 잘림" });
  await expect(row).toHaveCount(1);
  // the tile reads the picture back through media.read (no local copy survives a reload)
  await expect(row.getByTestId("media-image").locator("img")).toHaveJSProperty("naturalWidth", 480);
  await expect(row.getByTestId("sent-missing")).toHaveCount(0);
  const text = (await row.innerText()).trim();
  for (const leak of ["[Image attached at:", "[screenshot]", "<reply-language>", "[User attached image:"]) expect(text).not.toContain(leak);
  await shoot(page, "reloaded");
});

test("behind a message the app holds, a picture waits too; a reload keeps its file row and says the files were not kept", async ({ page }) => {
  await running(page);
  // a `/` command typed mid-turn is held by the app (Hermes runs it itself, after the turn)
  await page.getByTestId("composer").fill("/help");
  await page.getByTestId("composer").press("Enter");
  await pastePng(page);
  await page.getByTestId("composer").fill("wiper photo, take a look");
  await page.getByTestId("composer").press("Enter");
  await expect(page.locator("[data-testid=bubble-user][data-held]")).toHaveCount(2);
  expect((await sendOps()).map((c) => c.op)).toEqual(["chat.send"]); // nothing jumps ahead of the held command
  await page.reload();
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  const row = page.getByTestId("bubble-user").filter({ hasText: "wiper photo" });
  await expect(row).toHaveCount(1);
  await shoot(page, "reload");
  await expect(row.getByTestId("media-file-name")).toHaveText("wiper.png");
  await expect(row.locator(".msg-err")).toHaveText("Not sent · files were not kept across the reload, attach them again");
  await expect(row.getByTestId("bubble-clock")).toHaveCount(0);
  await expect(row).not.toHaveAttribute("data-held", /.*/);
  await mock("mock.endTurn", { bot: "kami", outcome: "done" });
  await page.waitForTimeout(800);
  // the held command still goes after the turn; the picture's row is never sent without its picture
  expect((await sendOps()).map((c) => [c.op, c.params.text])).toEqual([
    ["chat.send", "Refactor the gateway retry code"],
    ["chat.send", "/help"],
  ]);
});
