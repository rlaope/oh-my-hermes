import { expect, test } from "@playwright/test";

const MOCK = process.env.OMHER_MOCK_PORT || "5308";

test("session YOLO needs confirmation and readback; main and thread stay separate", async ({ page }) => {
  const writes: boolean[] = [];
  let available = true;
  let main = "";
  await page.routeWebSocket((url) => url.port === MOCK, (ws) => {
    const server = ws.connectToServer();
    ws.onMessage((raw) => {
      const msg = JSON.parse(String(raw));
      if (msg.op !== "chat.approval_mode") return server.send(raw);
      expect(msg.bot).toBe("kami");
      expect(msg.session).toBeTruthy();
      main ||= msg.session;
      expect(!!msg.thread).toBe(msg.session !== main);
      const { id, op, ...params } = msg;
      const conversation = `conversation:${msg.session}`;
      expect(params).toStrictEqual({ bot: "kami", session: msg.session, ...(msg.session !== main && { thread: true }),
        ...(msg.yolo !== undefined && { yolo: msg.yolo, conversation }) });
      if (msg.yolo !== undefined) writes.push(msg.yolo);
      const result = available ? { yolo: msg.yolo ?? !!msg.thread, profile: "smart", conversation } : {};
      ws.send(JSON.stringify({ id, ok: true, result }));
    });
  });
  await page.goto("/");
  await expect(page.getByTestId("model-pill")).toBeVisible();
  const control = page.getByTestId("approval-mode");
  await expect(control).toHaveAttribute("aria-pressed", "false");
  await expect(page.getByTestId("approval-profile")).toHaveText("Smart approval");
  await page.evaluate(() => { Object.assign(window, { confirm: async () => false }); });
  await control.click();
  await page.waitForTimeout(150);
  expect(writes).toEqual([]);
  const dialog = page.getByRole("dialog", { name: "Enable YOLO for this conversation?" });
  await expect(dialog).toContainText("Actions can run without your approval.");
  await expect(dialog).toContainText("A running worker may keep its previous settings.");
  await expect(dialog.getByRole("button", { name: "Cancel" })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(control).toBeFocused();
  expect(writes).toEqual([]);
  await control.click();
  await page.getByRole("dialog", { name: "Enable YOLO for this conversation?" }).getByRole("button", { name: "Enable YOLO" }).click();
  await expect(control).toHaveAttribute("aria-pressed", "true");
  await expect.soft(control).toBeFocused({ timeout: 500 });
  available = false;
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect(control).toBeDisabled();
  const status = page.getByRole("status").filter({ hasText: "YOLO" });
  await expect.soft(status).toContainText("Unavailable", { timeout: 500 });
  const retry = page.getByRole("button", { name: "Check again" });
  await expect(retry).toBeVisible();
  available = true;
  await retry.press("Enter");
  await expect(control).toHaveAttribute("aria-pressed", "false");
  await expect.soft(control).toBeFocused({ timeout: 500 });
  await expect.soft(status).toContainText("OFF", { timeout: 500 });
  await page.getByTestId("bot-kami").click({ button: "right" });
  await page.getByTestId("row-menu").getByTestId("row-new-thread").click();
  await expect(control).toHaveAttribute("aria-pressed", "true");
  await control.click();
  await expect(control).toHaveAttribute("aria-pressed", "false");
  expect(writes).toEqual([true, false]);
  for (const width of [480, 320]) {
    await page.setViewportSize({ width, height: 760 });
    await expect.soft.poll(() => control.evaluate((button) => {
      const box = button.getBoundingClientRect();
      return box.left >= 0 && box.right <= innerWidth &&
        button.contains(document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2));
    }), { message: `YOLO hit target at ${width}`, timeout: 1200 }).toBe(true);
  }
});

for (const operation of ["read", "write"]) {
  test(`focus during a pending ${operation} requests one fresh read`, async ({ page }) => {
    const calls: (boolean | undefined)[] = [];
    let hold = false;
    let release: (() => void) | undefined;
    let current = false;
    await page.routeWebSocket((url) => url.port === MOCK, (ws) => {
      const server = ws.connectToServer();
      ws.onMessage((raw) => {
        const msg = JSON.parse(String(raw));
        if (msg.op !== "chat.approval_mode") return server.send(raw);
        const { id, op, ...params } = msg;
        const conversation = "current";
        expect(params).toStrictEqual({ bot: "kami", session: expect.any(String),
          ...(msg.yolo !== undefined && { yolo: msg.yolo, conversation }) });
        calls.push(msg.yolo);
        const result = { yolo: msg.yolo ?? current, profile: "manual", conversation };
        const reply = () => ws.send(JSON.stringify({ id, ok: true, result }));
        if (hold) release = reply;
        else reply();
      });
    });
    await page.goto("/");
    const control = page.getByTestId("approval-mode");
    await expect(control).toHaveAttribute("aria-pressed", "false");
    const focus = () => page.evaluate(() => window.dispatchEvent(new Event("focus")));
    calls.length = 0;
    hold = true;
    if (operation === "write") {
      await control.press("Enter");
      await page.getByRole("dialog", { name: "Enable YOLO for this conversation?" }).getByRole("button", { name: "Enable YOLO" }).click();
    } else await focus();
    await expect.poll(() => !!release).toBe(true);
    current = operation === "read";
    await focus();
    await focus();
    hold = false;
    release!();
    await expect(control).toHaveAttribute("aria-pressed", String(current));
    expect(calls).toEqual([operation === "write" ? true : undefined, undefined]);
  });
}
test("two windows: a delayed write reply cannot undo the other window's change on refocus", async ({ page, context }) => {
  const conversation = "same conversation";
  let session = "";
  let current = false;
  let release: (() => void) | undefined;
  const writes: boolean[] = [];
  await context.routeWebSocket(url => url.port === MOCK, ws => {
    const server = ws.connectToServer();
    ws.onMessage(raw => {
      const { id, op, ...params } = JSON.parse(String(raw));
      if (op !== "chat.approval_mode") return server.send(raw);
      session ||= params.session;
      expect(session).toBeTruthy();
      const { yolo } = params;
      expect(params).toStrictEqual({ bot: "kami", session, ...(yolo !== undefined && { yolo, conversation }) });
      if (yolo !== undefined) {
        writes.push(yolo);
        current = yolo;
      }
      const result = { yolo: current, profile: "manual", conversation };
      const reply = () => ws.send(JSON.stringify({ id, ok: true, result }));
      if (yolo === true) release = reply;
      else reply();
    });
  });
  await page.goto("/");
  const first = page.getByTestId("approval-mode");
  await expect(first).toHaveAttribute("aria-pressed", "false");
  await first.press("Enter");
  await page.getByRole("dialog", { name: "Enable YOLO for this conversation?" }).getByRole("button", { name: "Enable YOLO" }).click();
  await expect.poll(() => !!release).toBe(true);
  const other = await context.newPage();
  await other.goto("/");
  const second = other.getByTestId("approval-mode");
  await expect(second).toHaveAttribute("aria-pressed", "true");
  await second.press("Space");
  await expect(second).toHaveAttribute("aria-pressed", "false");
  await page.bringToFront();
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect(first).toBeDisabled();
  release!();
  await expect(first).toHaveAttribute("aria-pressed", "false");
  expect(writes).toStrictEqual([true, false]);
});
test("a re-read keeps the last answer drawn but not usable, and lets it go when Hermes does not answer", async ({ page }) => {
  let hold = false;
  await page.routeWebSocket((url) => url.port === MOCK, (ws) => {
    const server = ws.connectToServer();
    ws.onMessage((raw) => {
      const msg = JSON.parse(String(raw));
      if (msg.op !== "chat.approval_mode") return server.send(raw);
      if (!hold) ws.send(JSON.stringify({ id: msg.id, ok: true, result: { yolo: true, profile: "smart", conversation: "c" } }));
    });
  });
  await page.goto("/");
  const control = page.getByTestId("approval-mode");
  await expect(control).toHaveAttribute("aria-pressed", "true");
  const paint = () => control.evaluate(async (el) => {
    await Promise.all(el.getAnimations().map((a) => a.finished.catch(() => undefined))); // the colour fades in
    return [getComputedStyle(el).color, getComputedStyle(el).fontWeight, el.getBoundingClientRect().width];
  });
  const before = await paint();
  hold = true;
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect(control).toBeDisabled();
  await expect(control).toContainText("YOLO ON");
  expect(await paint()).toEqual(before);
  await expect(control).toContainText("YOLO …", { timeout: 5000 });
});
