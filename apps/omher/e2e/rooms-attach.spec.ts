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

for (const scenario of ["first, uploaded", "first, uploading", "reply, uploading", "reply, untouched"] as const) {
  test(`a rejected room send restores only an untouched draft (${scenario})`, async ({ page }) => {
    const reply = scenario.startsWith("reply");
    const untouched = scenario.endsWith("untouched");
    const holdUpload = scenario.endsWith("uploading");
    const sends: Record<string, unknown>[] = [];
    const receipts = new Map<string, unknown>();
    let room = "room-drop";
    let refuse: (() => void) | undefined;
    let releaseUpload: (() => void) | undefined;
    await page.routeWebSocket((url) => url.port === String(MOCK), (ws) => {
      const server = ws.connectToServer();
      const uploads = new Map<string, string>();
      let createId: string | undefined;
      ws.onMessage((raw) => {
        const msg = JSON.parse(String(raw));
        if (msg.op === "rooms.create") createId = msg.id;
        if (msg.op === "rooms.attachUpload") uploads.set(msg.id, msg.name);
        if (msg.op === "rooms.send") {
          sends.push(msg);
          if (sends.length === 1) {
            refuse = () => ws.send(JSON.stringify({ id: msg.id, ok: true, result: { accepted: false, driver_started: false } }));
            return;
          }
        }
        server.send(raw);
      });
      server.onMessage((raw) => {
        const msg = JSON.parse(String(raw));
        if (createId && msg.id === createId) room = msg.result.room_id;
        const name = uploads.get(msg.id);
        if (name) receipts.set(name, msg.result);
        if (name === "new.txt" && holdUpload) releaseUpload = () => ws.send(raw);
        else ws.send(raw);
      });
    });

    if (reply) await mock("mock.roomSeed", {
      room_id: room,
      events: [{ seq: 1, event_id: "ev-1", sender: "user", profile: "user", kind: "message.user", text: "Earlier message", created_at: 1 }],
    });
    await openRoom(page);
    const input = page.getByTestId("room-msg-input");
    const send = page.getByTestId("room-send-btn");
    const staged = page.locator(".rm-att-chip.staged");
    const banner = page.getByTestId("room-reply-banner");
    const pick = (name: string) => page.locator(".rm-composer input[type=file]").setInputFiles({
      name, mimeType: "text/plain", buffer: Buffer.from(name),
    });
    if (reply) {
      await page.getByTestId("room-reply-1").click();
      await expect(banner).toBeVisible();
      await pick("old.txt");
      await expect(staged).toContainText("old.txt");
    } else {
      await page.getByTestId("room-new-toggle").click();
      await page.getByTestId("room-name-input").fill("New Room");
    }
    await input.fill("first message");
    await send.click();
    await expect.poll(() => !!refuse).toBe(true);
    expect(sends[0]).toMatchObject({ room_id: room, text: "first message" });
    if (reply) expect(sends[0]).toMatchObject({ thread_id: "t-1", attachments: [receipts.get("old.txt")] });
    else expect(room).not.toBe("room-drop");
    await expect(input).toHaveValue("");
    await expect(staged).toHaveCount(0);
    await expect(banner).toHaveCount(0);
    if (!untouched) {
      await pick("new.txt");
      if (holdUpload) await expect.poll(() => !!releaseUpload).toBe(true);
      else await expect(staged).toContainText("new.txt");
    }
    const optimistic = page.getByTestId("room-msg-optimistic");
    await expect(optimistic).toBeVisible();
    refuse!();
    await expect(optimistic).toHaveCount(0);
    releaseUpload?.();
    await expect(input).toHaveValue(untouched ? "first message" : "");
    await expect(staged).toHaveText([untouched ? /old\.txt/ : /new\.txt/]);
    await expect(banner).toHaveCount(untouched ? 1 : 0);
    expect(sends).toHaveLength(1);
    await send.click();
    await expect.poll(() => sends.length).toBe(2);
    expect(sends[1]).toMatchObject({
      room_id: room, text: untouched ? "first message" : "",
      attachments: [receipts.get(untouched ? "old.txt" : "new.txt")],
    });
    if (untouched) expect(sends[1].thread_id).toBe("t-1");
    else expect(sends[1]).not.toHaveProperty("thread_id");
  });
}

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
