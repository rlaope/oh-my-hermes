// PR 4 E2E (rule 92): Reverse Remote/Cloud Agent -> Local PC user_device bridge
import { expect, test } from "@playwright/test";

const MOCK = Number(process.env.OMHER_MOCK_PORT || 5308);
const DEVICE_ID = "omher_browser_e2e_device";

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

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("Rule 92: default off refuses remote asks; Ask mode shows full consent card; once grant cannot replay; Revoke all stops immediately", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toBeVisible();

  // Default Off: incoming device.authorize is refused immediately with 4403 and zero consent card.
  await mock("mock.deviceRequest", {
    bot: "kami",
    method: "device.authorize",
    fields: {
      request_id: "rq-off-1",
      device_id: DEVICE_ID,
      tool: "terminal",
      summary: "Run ls",
      detail: "ls -la",
    },
  });
  await expect.poll(async () => (await mock("mock.deviceLog")).responses.length).toBe(1);
  let log = await mock("mock.deviceLog");
  expect(log.responses[0].error?.code).toBe(4403);
  expect(log.declarations.length).toBe(0);

  // Open Settings › General › Your computer (remote agents) and switch to Ask every time.
  await page.getByTestId("nav-settings").click();
  await expect(page.getByTestId("user-device-section")).toBeVisible();
  const modeSeg = page.getByTestId("ud-mode");
  const btnOff = modeSeg.getByRole("radio", { name: "Off" });
  const btnAsk = modeSeg.getByRole("radio", { name: "Ask every time" });
  const btnAlways = modeSeg.getByRole("radio", { name: "Always allow" });
  await expect(btnOff).toHaveAttribute("aria-checked", "true");
  await btnAsk.click();
  await expect(btnAsk).toHaveAttribute("aria-checked", "true");

  await expect.poll(async () => (await mock("mock.deviceLog")).declarations.length).toBeGreaterThanOrEqual(1);
  log = await mock("mock.deviceLog");
  expect(log.declarations.at(-1).device.mode).toBe("ask");

  // Wrong device_id is declined with 4404 without showing a card.
  await mock("mock.deviceRequest", {
    bot: "kami",
    method: "device.authorize",
    fields: {
      request_id: "rq-wrong-id",
      device_id: "some_other_install_9999",
      tool: "terminal",
      summary: "Wrong device",
    },
  });
  await expect.poll(async () => (await mock("mock.deviceLog")).responses.length).toBe(2);
  log = await mock("mock.deviceLog");
  expect(log.responses.at(-1).error?.code).toBe(4404);

  // Valid device.authorize in Ask mode opens the full-detail consent card; Allow once mints a once grant.
  await mock("mock.deviceRequest", {
    bot: "kami",
    method: "device.authorize",
    fields: {
      request_id: "rq-ask-once",
      device_id: DEVICE_ID,
      tool: "terminal",
      summary: "Check repository status",
      detail: "git status --short --branch",
    },
  });
  const card = page.getByTestId("device-authorize-card");
  await expect(card).toBeVisible();
  await expect(page.getByTestId("device-authorize-detail")).toContainText("git status --short --branch");
  await page.getByTestId("device-authorize-once").click();
  await expect(card).toBeHidden();

  await expect.poll(async () => (await mock("mock.deviceLog")).responses.length).toBe(3);
  log = await mock("mock.deviceLog");
  const granted = log.responses.at(-1).result;
  expect(granted.scope).toBe("once");
  expect(typeof granted.grant).toBe("string");

  // Execute once with the grant -> succeeds and appears in Recent local actions audit list.
  await mock("mock.deviceRequest", {
    bot: "kami",
    method: "device.exec",
    fields: {
      request_id: "rq-exec-1",
      device_id: DEVICE_ID,
      exec_id: "ex-1",
      grant: granted.grant,
      command: "git status --short --branch",
      login: false,
      timeout_s: 30,
    },
  });
  await expect.poll(async () => (await mock("mock.deviceLog")).responses.length).toBe(4);
  log = await mock("mock.deviceLog");
  expect(log.responses.at(-1).result.exit_code).toBe(0);
  await expect(page.getByTestId("ud-audit-list")).toContainText("git status --short --branch");

  // Replaying the same once-grant is refused with 4403.
  await mock("mock.deviceRequest", {
    bot: "kami",
    method: "device.exec",
    fields: {
      request_id: "rq-exec-replay",
      device_id: DEVICE_ID,
      exec_id: "ex-2",
      grant: granted.grant,
      command: "echo replay",
      login: false,
      timeout_s: 30,
    },
  });
  await expect.poll(async () => (await mock("mock.deviceLog")).responses.length).toBe(5);
  log = await mock("mock.deviceLog");
  expect(log.responses.at(-1).error?.code).toBe(4403);

  // Escape denies an open consent card.
  await mock("mock.deviceRequest", {
    bot: "kami",
    method: "device.authorize",
    fields: {
      request_id: "rq-ask-esc",
      device_id: DEVICE_ID,
      tool: "write_file",
      summary: "Edit README",
      detail: "README.md",
    },
  });
  await expect(card).toBeVisible();
  await card.press("Escape");
  await expect(card).toBeHidden();
  await expect.poll(async () => (await mock("mock.deviceLog")).responses.length).toBe(6);
  log = await mock("mock.deviceLog");
  expect(log.responses.at(-1).result.denied).toBe(true);

  // Always allow displays explicit warning and auto-mints a session-scoped grant when session_key is present; Revoke all & Stop resets to Off.
  await btnAlways.click();
  await expect(page.getByTestId("ud-always-warn")).toBeVisible();
  await mock("mock.deviceRequest", {
    bot: "kami",
    method: "device.authorize",
    fields: {
      request_id: "rq-always-1",
      device_id: DEVICE_ID,
      session_key: "sess-main-1",
      tool: "terminal",
      summary: "Auto-approved check",
    },
  });
  await expect.poll(async () => (await mock("mock.deviceLog")).responses.length).toBe(7);
  log = await mock("mock.deviceLog");
  expect(log.responses.at(-1).result.scope).toBe("session");
  await expect(page.getByTestId("ud-grants-list")).toBeVisible();

  await page.getByTestId("device-revoke-all").click();
  await expect(btnOff).toHaveAttribute("aria-checked", "true");
  await expect(page.getByTestId("ud-grants-list")).toHaveCount(0);
  log = await mock("mock.deviceLog");
  const lastDecl = log.declarations.at(-1).device;
  expect(lastDecl).toEqual({ device_id: DEVICE_ID, mode: "off" });
});
