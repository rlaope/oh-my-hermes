// The bots' switch on a Remote machines row (BOUNDARY rule 105), against the mock bridge and the browser's mock peers
// host: on registers the computer with Hermes (`machines.set` on: add + allow), off denies it, and the switch shows
// Hermes' list read back; a Hermes before 1.0.5 shows the switch disabled with "Needs Hermes 1.0.5 or newer".
// Shots (dark, animations off): OMHER_SHOTS=<dir>.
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

/** Settings › General with one SSH computer, `atlas`, in Remote machines. */
async function openWithAtlas(page: Page) {
  await page.emulateMedia({ colorScheme: "dark" });
  await page.goto("/");
  await page.evaluate(() =>
    localStorage.setItem("omher.mockPeers", JSON.stringify([{ id: "atlas", label: "atlas", host: "demo@atlas.example", port: 2222, mode: "ssh" }])),
  );
  await page.reload();
  await expect(page.getByTestId("bot-kami")).toBeVisible();
  await page.getByTestId("nav-settings").click();
  await page.getByTestId("settings-nav-general").click();
  return page.getByTestId("remote-machines").getByTestId("remote-atlas");
}

test.beforeEach(async () => {
  await mock("mock.reset");
});

test("the switch registers the computer with Hermes, then denies it, showing Hermes' list", async ({ page }) => {
  await mock("mock.machines", { machines: [], old: false });
  const row = await openWithAtlas(page);
  const sw = row.getByTestId("remote-bots-toggle-atlas");
  await expect(sw).toBeEnabled();
  await expect(sw).toHaveAttribute("aria-checked", "false");
  await expect(row).toContainText("Let bots run commands here");
  await expect(row.getByTestId("remote-bots-line-atlas")).toHaveText(
    "Ask a bot by this machine's name (e.g. \u201ccheck disk on atlas\u201d). Takes effect in a new chat.",
  );
  await sw.click();
  await expect(sw).toHaveAttribute("aria-checked", "true");
  const on = (await calls()).filter((c) => c.op === "machines.set").at(-1)!;
  expect(on.params).toMatchObject({ label: "atlas", host: "demo@atlas.example", port: 2222, on: true });
  expect((await mock("machines.list")).result.machines).toEqual([
    { id: "atlas", label: "atlas", target: "ssh://demo@atlas.example:2222", agent_exec: true },
  ]);
  if (SHOTS) {
    mkdirSync(SHOTS, { recursive: true });
    await row.scrollIntoViewIfNeeded();
    await page.screenshot({ path: join(SHOTS, "hermes-machines-on.png"), animations: "disabled" });
  }
  await sw.click();
  await expect(sw).toHaveAttribute("aria-checked", "false");
  expect((await calls()).filter((c) => c.op === "machines.set").at(-1)!.params).toMatchObject({ label: "atlas", on: false });
  expect((await mock("machines.list")).result.machines[0].agent_exec).toBe(false);
});

test("a permission on another SSH destination with the same name never lights this switch", async ({ page }) => {
  await mock("mock.machines", {
    machines: [{ id: "different", label: "Atlas", target: "ssh://demo@other.example:2222", agent_exec: true }],
    old: false,
  });
  const row = await openWithAtlas(page);
  const sw = row.getByTestId("remote-bots-toggle-atlas");
  await expect(row.getByTestId("remote-bots-line-atlas")).toContainText("Check the name, user, host and port");
  await expect(sw).toBeDisabled();
  await expect(sw).toHaveAttribute("aria-checked", "false");
  expect((await calls()).some((c) => c.op === "machines.set")).toBe(false);
});

test("returning to General retries an unavailable machine list", async ({ page }) => {
  await mock("mock.machines", { machines: [], old: true });
  const row = await openWithAtlas(page);
  const sw = row.getByTestId("remote-bots-toggle-atlas");
  await expect(row.getByTestId("remote-bots-line-atlas")).toHaveText("Needs Hermes 1.0.5 or newer");
  await page.getByTestId("settings-nav-agents").click();
  await expect(row).toHaveCount(0);
  await mock("mock.machines", {
    machines: [{ id: "atlas", label: "atlas", target: "ssh://demo@atlas.example:2222", agent_exec: true }],
    old: false,
  });
  await page.getByTestId("settings-nav-general").click();
  await expect(sw).toBeEnabled();
  await expect(sw).toHaveAttribute("aria-checked", "true");
  expect((await calls()).some((c) => c.op === "machines.set")).toBe(false);
});

test("a switch Hermes refuses stays as Hermes left it and shows Hermes' words", async ({ page }) => {
  await mock("mock.machines", { machines: [], old: false, next: { line: "Error: SSH target needs a host." } });
  const row = await openWithAtlas(page);
  const sw = row.getByTestId("remote-bots-toggle-atlas");
  await sw.click();
  await expect(row.getByTestId("remote-bots-err-atlas")).toHaveText("Error: SSH target needs a host.");
  await expect(sw).toHaveAttribute("aria-checked", "false");
});

test("a Hermes before 1.0.5 shows the switch off and disabled with why", async ({ page }) => {
  await mock("mock.machines", { machines: [], old: true });
  const row = await openWithAtlas(page);
  const sw = row.getByTestId("remote-bots-toggle-atlas");
  await expect(row.getByTestId("remote-bots-line-atlas")).toHaveText("Needs Hermes 1.0.5 or newer");
  await expect(sw).toBeDisabled();
  await expect(sw).toHaveAttribute("aria-checked", "false");
  if (SHOTS) {
    mkdirSync(SHOTS, { recursive: true });
    await row.scrollIntoViewIfNeeded();
    await page.screenshot({ path: join(SHOTS, "hermes-machines-old.png"), animations: "disabled" });
  }
  expect((await calls()).some((c) => c.op === "machines.set")).toBe(false);
});
