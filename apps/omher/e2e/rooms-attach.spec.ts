// Rows of a room composer: files dropped on the room or pasted into its box stage through the same
// `rooms.attachUpload` path as the + button, and go out with `rooms.send`.
import { expect, test, type Page } from "@playwright/test";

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
      if (msg.id === "x1") res(msg);
    };
    ws.send(JSON.stringify({ id: "x1", op, ...params }));
  });
  ws.close();
  expect(reply.ok, JSON.stringify(reply)).toBe(true);
  return reply.result;
}

const sendCalls = async () =>
  (await mock("mock.calls")).calls.filter((c: any) => c.op === "rooms.attachUpload" || c.op === "rooms.send");

async function openRoom(page: Page) {
  await page.goto("/");
  await expect(page.getByTestId("side-room-room-drop")).toBeVisible();
  await page.getByTestId("side-room-room-drop").click();
  await expect(page.getByTestId("room-msg-input")).toBeEnabled();
}

test.beforeEach(async () => {
  await mock("mock.reset");
  await mock("mock.roomSeed", {
    room_id: "room-drop",
    name: "Drop Room",
    revision: 1,
    members: ["kami", "friren"],
    events: [],
  });
});

test("dropping files on a room stages them and sends them with the message", async ({ page }) => {
  await openRoom(page);

  const dt = await page.evaluateHandle(() => {
    const d = new DataTransfer();
    d.items.add(new File(["dropped text"], "dropped.txt", { type: "text/plain" }));
    return d;
  });
  const main = page.locator(".rm-main");
  await main.dispatchEvent("dragenter", { dataTransfer: dt });
  await main.dispatchEvent("dragover", { dataTransfer: dt });
  await expect(page.getByTestId("attach-drop")).toHaveText("Drop to attach");
  await main.dispatchEvent("drop", { dataTransfer: dt });
  await expect(page.getByTestId("attach-drop")).toHaveCount(0);

  const chip = page.locator(".rm-att-chip.staged");
  await expect(chip).toHaveCount(1);
  await expect(chip).toContainText("dropped.txt");

  await page.getByTestId("room-send-btn").click();
  await expect.poll(async () => (await sendCalls()).map((c: any) => c.op)).toEqual(["rooms.attachUpload", "rooms.send"]);
  const sent = (await sendCalls()).find((c: any) => c.op === "rooms.send");
  expect(sent.params.attachments).toHaveLength(1);
  expect(sent.params.attachments[0].name).toBe("dropped.txt");
});

test("pasting a file into a room's box stages it like a drop", async ({ page }) => {
  await openRoom(page);

  const input = page.getByTestId("room-msg-input");
  await input.evaluate((el) => {
    const d = new DataTransfer();
    d.items.add(new File(["pasted"], "pasted.txt", { type: "text/plain" }));
    el.dispatchEvent(new ClipboardEvent("paste", { clipboardData: d, bubbles: true, cancelable: true }));
  });

  const chip = page.locator(".rm-att-chip.staged");
  await expect(chip).toHaveCount(1);
  await expect(chip).toContainText("pasted.txt");
});

test("leaving and returning to a room discards its pending file read without unlocking a newer one", async ({ page }) => {
  await mock("mock.roomSeed", { room_id: "other", name: "Other Room" });
  await openRoom(page);
  const attach = page.getByTestId("room-attach-btn");
  // Hold the read until the room switch has actually happened, without relying on upload timing.
  const pasteAndHold = (name: string) => page.getByTestId("room-msg-input").evaluateHandle((el, filename) => {
    const read = FileReader.prototype.readAsDataURL;
    let resume!: () => Promise<void>;
    FileReader.prototype.readAsDataURL = function (file) {
      FileReader.prototype.readAsDataURL = read;
      resume = () => new Promise<void>((resolve) => {
        this.addEventListener("loadend", () => resolve(), { once: true });
        read.call(this, file);
      });
    };
    const d = new DataTransfer();
    d.items.add(new File(["text"], filename, { type: "text/plain" }));
    el.dispatchEvent(new ClipboardEvent("paste", { clipboardData: d, bubbles: true, cancelable: true }));
    return resume;
  }, name);

  const oldRead = await pasteAndHold("old.txt");
  await expect(attach).toBeDisabled();
  await page.getByTestId("side-room-other").click();
  await expect(attach).toBeEnabled();
  await page.getByTestId("side-room-room-drop").click();
  const newRead = await pasteAndHold("new.txt");
  await expect(attach).toBeDisabled();
  await oldRead.evaluate((resume) => resume());
  await expect(attach).toBeDisabled();
  await newRead.evaluate((resume) => resume());
  await expect(attach).toBeEnabled();
  await expect(page.locator(".rm-att-chip.staged")).toHaveText([/new\.txt/]);
  expect((await sendCalls()).map((c: any) => c.params.name)).toEqual(["new.txt"]);
});
