// A picture sent while the bot works: its bubble waits (grey clock) with the picture in it, and the picture is
// attached when the message goes out after the turn. A reload while it waits cannot keep the picture's bytes: the
// bubble then keeps its file row and says the files were not kept (never a text-only bubble that would go out
// without the picture), and the words go back to the box.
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

test("a picture sent mid-turn waits in its bubble with the clock, and is attached when it goes out after the turn", async ({ page }) => {
  await running(page);
  await pastePng(page);
  await page.getByTestId("composer").fill("wiper photo, take a look");
  await page.getByTestId("composer").press("Enter");
  const row = page.locator("[data-testid=bubble-user][data-held]", { hasText: "wiper photo" });
  await expect(row.getByTestId("bubble-clock")).toBeVisible();
  await expect(row.getByTestId("media-image").locator("img")).toHaveJSProperty("naturalWidth", 480);
  expect((await sendOps()).map((c) => c.op)).toEqual(["chat.send"]); // only the running turn's message so far
  await shoot(page, "held");
  await mock("mock.endTurn", { bot: "kami", outcome: "done" });
  await expect.poll(async () => (await sendOps()).map((c) => [c.op, c.params.name ?? c.params.text])).toEqual([
    ["chat.send", "Refactor the gateway retry code"],
    ["chat.attach", "wiper.png"],
    ["chat.send", "wiper photo, take a look"],
  ]);
  expect((await sendOps())[2].params.attachment_ids).toHaveLength(1);
  const sent = page.locator("[data-testid=bubble-user]", { hasText: "wiper photo" });
  await expect(sent).not.toHaveAttribute("data-held", /.*/);
  await expect(sent.getByTestId("media-image")).toHaveCount(1);
});

test("a reload while it waits: the bubble keeps its file row and says the files were not kept; nothing goes without them", async ({ page }) => {
  await running(page);
  // the picture on its own (pasted, Enter), then the words: two held rows, as a person often sends them
  await pastePng(page);
  await page.getByTestId("send").click();
  await expect(page.getByTestId("attach-chip")).toHaveCount(0);
  await page.getByTestId("composer").fill("wiper photo, take a look");
  await page.getByTestId("composer").press("Enter");
  await expect(page.locator("[data-testid=bubble-user][data-held]")).toHaveCount(2);
  await page.reload();
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await expect(page.getByTestId("bubble-user").filter({ hasText: "wiper photo" })).toHaveCount(1);
  await shoot(page, "reload");
  // the picture's row is still there, its file named, and it says why it was not sent
  const pic = page.getByTestId("bubble-user").filter({ has: page.getByTestId("sent-file") });
  await expect(pic).toHaveCount(1);
  await expect(pic.getByTestId("media-file-name")).toHaveText("wiper.png");
  await expect(pic.locator(".msg-err")).toHaveText("Not sent · files were not kept across the reload, attach them again");
  await expect(pic.getByTestId("bubble-clock")).toHaveCount(0);
  await mock("mock.endTurn", { bot: "kami", outcome: "done" });
  await page.waitForTimeout(800);
  // the words still go after the turn (they were text only); no attach and no picture-less copy of the picture's row
  expect((await sendOps()).map((c) => c.op)).toEqual(["chat.send", "chat.send"]);
});

test("a reload while a message with its picture waits: the row stays with its file and the words are back in the box", async ({ page }) => {
  await running(page);
  await pastePng(page);
  await page.getByTestId("composer").fill("wiper photo, take a look");
  await page.getByTestId("composer").press("Enter");
  await expect(page.locator("[data-testid=bubble-user][data-held]")).toHaveCount(1);
  await page.reload();
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  const row = page.getByTestId("bubble-user").filter({ hasText: "wiper photo" });
  await expect(row).toHaveCount(1);
  await expect(row.getByTestId("media-file-name")).toHaveText("wiper.png");
  await expect(row.locator(".msg-err")).toContainText("files were not kept");
  await expect(row).not.toHaveAttribute("data-held", /.*/);
  await expect(page.getByTestId("composer")).toHaveValue("wiper photo, take a look");
  await mock("mock.endTurn", { bot: "kami", outcome: "done" });
  await page.waitForTimeout(800);
  expect((await sendOps()).map((c) => c.op)).toEqual(["chat.send"]); // never sent without its picture
});
