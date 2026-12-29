import { expect, test, type Page } from "@playwright/test";
import { mock, openApp } from "./term-find-helpers";

async function project(page: Page, waiting = false) {
  await mock("mock.reset");
  const calls: { op: string; bot: string; thread: string }[] = [];
  page.on("websocket", (ws) => ws.on("framesent", ({ payload }) => {
    const frame = JSON.parse(String(payload));
    if (frame.op) calls.push(frame);
  }));
  const cwd = "/w/fitness";
  await mock("mock.projects", { bot: "kami", supported: true, session_projects: {},
    projects: [{ id: "fit", name: "Fitness", path: cwd, folders: [cwd], is_auto: false }] });
  await mock("mock.threads", { bot: "kami", threads: [
    { title: "Workout", cwd, bg_waiting: waiting ? 1 : 0 }, { title: "Keep", cwd },
  ] });
  await openApp(page);
  await page.getByTestId("sidebar-mode-spaces").click();
  const group = page.getByTestId("space-group").filter({ hasText: "Fitness" });
  await group.getByTestId("space-open").click();
  const side = group.locator(".sp-thread").filter({ hasText: "Workout" });
  await expect(side).toBeVisible();
  const session = (await side.getAttribute("data-testid"))!.slice("space-thread-".length);
  const detail = page.getByTestId(`space-page-thread-${session}`).or(page.getByTestId(`space-wait-thread-${session}`));
  await expect(detail).toBeVisible();
  const writes = () => calls.filter(({ op }) => /remove|interrupt|delete|send|respond/.test(op));
  return { side, detail, session, writes, group };
}

for (const surface of ["side", "detail"] as const) {
  for (const state of ["idle", "done", "running", "waiting", "needs_you"]) {
    test(`${surface}: cancel then archive ${state}`, async ({ page }, info) => {
      const p = await project(page, state === "waiting");
      if (state === "needs_you") {
        // Load history before emitting a live prompt; the mock has no saved approvals to replay.
        await p.side.locator(".sp-row-open").click();
        await expect(page.getByTestId("thread-chat")).toHaveAttribute("data-thread", p.session);
        await p.group.getByTestId("space-open").click();
      }
      const target = { bot: "kami", session: p.session };
      if (state !== "idle" && state !== "waiting") {
        await mock("mock.emit", { events: [
          { ...target, event: "turn.start" },
          ...(state === "done" ? [{ ...target, event: "turn.end", outcome: "done" }] : []),
          ...(state === "needs_you" ? [{ ...target, event: "approval.request", request_id: "a", title: "Run", command: "pwd", choices: ["once", "deny"] }] : []),
        ] });
      }
      await expect(p.side).toHaveAttribute("data-state", state);
      const row = p[surface];
      const x = row.getByTestId("thread-x");
      await row.hover();
      await expect(x).toBeVisible();
      await x.press("Enter");
      await expect(page.getByTestId("thread-cancel")).toBeFocused();
      const ask = page.getByRole("alertdialog");
      await expect(ask).toContainText("archived in Hermes");
      if (state === "running" || state === "needs_you") await expect(ask).toContainText("Stop");
      if (state === "waiting") await expect(ask).toContainText("background");
      if (state === "running") await page.screenshot({ path: info.outputPath(`${surface}.png`) });
      await page.keyboard.press("Escape");
      await expect(x).toBeFocused();
      await expect(p.side).toHaveAttribute("data-state", state);
      await expect(p.detail).toBeVisible();
      expect(p.writes()).toEqual([]);
      await x.click();
      await page.getByTestId("thread-confirm-remove").evaluate((button: HTMLButtonElement) => { button.click(); button.click(); });
      await expect(p.side).toHaveCount(0);
      await expect(p.detail).toHaveCount(0);
      await expect(p.group).toContainText("Keep");
      expect(p.writes()).toEqual([expect.objectContaining({ op: "thread.remove", bot: "kami", thread: p.session })]);
    });
  }
}
test("changed state, replacement title and external removal invalidate consent", async ({ page }) => {
  const p = await project(page);
  const dialog = page.getByTestId("thread-confirm");
  for (const event of [{ event: "turn.start" }, { event: "session.title", title: "Renamed" }]) {
    await p.side.getByTestId("thread-x").click();
    await expect(dialog).toBeVisible();
    await mock("mock.emit", { events: [{ ...event, bot: "kami", session: p.session }] });
    await expect(dialog).toHaveCount(0);
  }
  await p.detail.getByTestId("thread-x").click();
  await expect(dialog).toBeVisible();
  await mock("mock.emit", { events: [{ event: "thread.removed", bot: "kami", thread: p.session }] });
  await expect(dialog).toHaveCount(0);
  await expect(p.detail).toHaveCount(0);
  expect(p.writes()).toEqual([]);
});

test("a refused archive keeps both rows and permits a retry", async ({ page }) => {
  let refused = 0;
  await page.routeWebSocket(`ws://127.0.0.1:${process.env.OMHER_MOCK_PORT || 5308}/**`, (socket) => {
    const server = socket.connectToServer();
    socket.onMessage((data) => {
      const request = JSON.parse(String(data));
      if (request.op !== "thread.remove" || refused === 2) return server.send(data);
      if (++refused === 2) {
        socket.send(JSON.stringify({ id: request.id, ok: true, result: { thread: "other", archived: false } }));
        return;
      }
      socket.send(JSON.stringify({ id: request.id, ok: false, error: { code: "busy", message: "busy" } }));
    });
  });
  const p = await project(page);
  for (const [attempt, row] of [p.detail, p.side, p.detail].entries()) {
    await expect(p.side).toBeVisible();
    await expect(p.detail).toBeVisible();
    await row.getByTestId("thread-x").click();
    await page.getByTestId("thread-confirm-remove").click();
    if (attempt < 2) {
      await expect(page.getByRole("alertdialog")).toContainText("Could not remove the thread");
      await page.keyboard.press("Escape");
    }
  }
  await expect(p.detail).toHaveCount(0);
  await expect(p.side).toHaveCount(0);
});

test("cancel keeps open chat, draft, running turn and held message; archive never drains it", async ({ page }) => {
  const p = await project(page);
  await mock("mock.manual", { bot: "kami" });
  await mock("mock.steerMode", { bot: "kami", mode: "reject" });
  await p.detail.locator(".sp-card-open").click();
  const chat = page.getByTestId("thread-chat");
  await expect(chat).toHaveAttribute("data-thread", p.session);
  const box = page.getByTestId("composer");
  for (const text of ["start", "hold"]) {
    await box.fill(text);
    await box.press("Enter");
    await expect(page.getByTestId("stop")).toBeVisible();
  }
  const held = page.locator("[data-testid=bubble-user][data-held]", { hasText: "hold" });
  await expect(held).toBeVisible();
  await box.fill("draft");
  const before = p.writes();
  const row = p.group.getByTestId(`space-thread-${p.session}`);
  await row.getByTestId("thread-x").click();
  await page.getByTestId("thread-cancel").click();
  await expect(chat).toHaveAttribute("data-thread", p.session);
  await expect(box).toHaveValue("draft");
  await expect(held).toBeVisible();
  await expect(row).toHaveAttribute("data-state", "running");
  expect(p.writes()).toEqual(before);
  await row.getByTestId("thread-x").click();
  await page.getByTestId("thread-confirm-remove").click();
  await expect(chat).toHaveCount(0);
  await mock("mock.emit", { events: [{ event: "turn.end", bot: "kami", session: p.session, outcome: "done" }] });
  await expect(p.group.getByTestId("space-summary")).toHaveAttribute("title", /1 thread/);
  await page.getByTestId("sidebar-mode-bots").click();
  await expect(page.getByTestId("threads-kami")).toContainText("Keep");
  await expect(page.getByTestId(`thread-row-${p.session}`)).toHaveCount(0);
  await page.reload();
  await page.getByTestId("sidebar-mode-spaces").click();
  await expect(p.group).toContainText("Keep");
  await expect(row).toHaveCount(0);
  expect(p.writes().slice(before.length)).toEqual([expect.objectContaining({ op: "thread.remove", bot: "kami", thread: p.session })]);
});

test.describe("touch", () => {
  test.use({ hasTouch: true });
  test("Space actions do not depend on hover", async ({ page }) => {
    const p = await project(page);
    for (const row of [p.side, p.detail]) {
      const x = row.getByTestId("thread-x");
      await expect(x).toHaveCSS("opacity", "1");
      await x.tap();
      await page.getByTestId("thread-cancel").tap();
      await expect(p.detail).toBeVisible();
    }
    expect(p.writes()).toEqual([]);
  });
});
const bridge = `ws://127.0.0.1:${process.env.OMHER_MOCK_PORT || 5308}/**`;

for (const [name, choice] of [["Deny", "deny"], ["Allow once", "once"]] as const) {
  test(`a busy archive leaves the pending approval for the user to answer: ${name}`, async ({ page }) => {
    const actions: unknown[] = [];
    await page.routeWebSocket(bridge, (socket) => {
      const server = socket.connectToServer();
      socket.onMessage((data) => {
        const req = JSON.parse(String(data));
        if (/remove|interrupt|respond|delete/.test(req.op)) actions.push(req);
        if (req.op === "thread.remove") {
          socket.send(JSON.stringify({ id: req.id, ok: false, error: { code: "busy", message: "busy" } }));
        } else server.send(data);
      });
    });
    const p = await project(page);
    await p.side.locator(".sp-row-open").click();
    const box = page.getByTestId("composer");
    await box.fill("/approve");
    await box.press("Enter");
    await expect(page.getByTestId("card-approval")).toBeVisible();
    await p.group.getByTestId("space-open").click();
    const answer = p.detail.getByRole("button", { name, exact: true });
    await expect(answer).toBeVisible();
    await p.detail.getByTestId("thread-x").click();
    await page.getByTestId("thread-confirm-remove").click();
    await expect.poll(() => actions.length).toBe(1);
    await expect(p.side).toHaveAttribute("data-state", "needs_you");
    await expect(page.getByRole("alertdialog")).toContainText("Could not remove the thread");
    await page.keyboard.press("Escape");
    await answer.click();
    await expect(answer).toHaveCount(0);
    expect(actions).toEqual([
      expect.objectContaining({ op: "thread.remove", bot: "kami", thread: p.session }),
      expect.objectContaining({ op: "approval.respond", bot: "kami", session: p.session, choice }),
    ]);
  });
}

test("server mode: losing the socket drops consent before the same profile reconnects", async ({ page }) => {
  await page.addInitScript(() => Object.assign(window, { __OMHER_GATE__: {
    status: async () => ({ state: "ready", mode: "remote", host: "demo@vps" }),
    remoteStatus: async () => ({ state: "connected", mode: "remote", host: "demo@vps", label: "VPS" }),
  } }));
  let disconnect!: () => Promise<void>;
  let connections = 0;
  const requests: unknown[] = [];
  await page.routeWebSocket(bridge, (socket) => {
    const server = socket.connectToServer();
    socket.onMessage((data) => {
      const request = JSON.parse(String(data));
      if (request.op === "thread.remove") requests.push(request);
      server.send(data);
    });
    connections++;
    disconnect = () => socket.close();
  });
  const p = await project(page);
  await expect(p.side.locator(".sp-move-btn")).toHaveCount(0);
  await p.detail.getByTestId("thread-x").click();
  await expect(page.getByRole("alertdialog")).toBeVisible();
  const first = connections;
  await disconnect();
  await expect(page.getByRole("alertdialog")).toHaveCount(0);
  await expect.poll(() => connections).toBeGreaterThan(first);
  expect(requests).toEqual([]);
  await p.side.getByTestId("thread-x").click();
  await page.getByTestId("thread-confirm-remove").click();
  await expect(p.detail).toHaveCount(0);
  expect(requests).toEqual([expect.objectContaining({ bot: "kami", thread: p.session })]);
  await page.reload();
  await page.getByTestId("sidebar-mode-spaces").click();
  await expect(p.group).toContainText("Keep");
  await expect(p.side).toHaveCount(0);
});

test("identical titles and stored ids on this computer and a peer stay separate", async ({ page }) => {
  await mock("mock.reset");
  await mock("mock.peerBots", { bots: [{ name: "kami", display_name: "Kami" }] });
  await mock("peers.attach", { peer: "mini", label: "Mini", host: "demo@host.example", url: `ws://127.0.0.1:5308/?token=${"ab".repeat(16)}` });
  const peer = "mini:kami";
  for (const bot of ["kami", peer]) await mock("mock.threads", { bot, threads: [{ title: "Twin", cwd: "" }] });
  await page.addInitScript(() => localStorage.setItem("omher.roster", JSON.stringify(["kami", "mini:kami"])));
  // The mock allocator is global. Give each bridge namespace its own first id on the wire.
  const removes: unknown[] = [];
  await page.routeWebSocket(bridge, (socket) => {
    const server = socket.connectToServer();
    server.onMessage((data) => socket.send(String(data).replaceAll("stored-th-2", "stored-th-1")));
    socket.onMessage((data) => {
      const req = JSON.parse(String(data));
      if (req.op === "thread.remove") removes.push(req);
      server.send(req.bot === peer ? String(data).replaceAll("stored-th-1", "stored-th-2") : data);
    });
  });
  await openApp(page);
  await page.getByTestId("sidebar-mode-spaces").click();
  const twins = page.getByTestId("space-thread-stored-th-1");
  await expect(twins).toHaveCount(2);
  await twins.filter({ has: page.getByRole("button", { name: "Remove thread Twin · kami", exact: true }) }).locator(".sp-row-open").click();
  const chat = page.getByTestId("thread-chat");
  await expect(chat).toHaveAttribute("data-thread", "stored-th-1");
  await page.getByRole("button", { name: "Remove thread Twin · mini:kami" }).click();
  await expect(page.getByRole("alertdialog")).toContainText("mini:kami");
  await page.getByTestId("thread-confirm-remove").click();
  await expect(twins).toHaveCount(1);
  await expect(chat).toHaveAttribute("data-thread", "stored-th-1");
  expect(removes).toEqual([expect.objectContaining({ bot: peer, thread: "stored-th-1" })]);
  await page.reload();
  await page.getByTestId("sidebar-mode-bots").click();
  await expect(page.getByTestId("threads-kami")).toContainText("Twin");
  await expect(page.getByTestId("threads-mini:kami")).toHaveCount(0);
});
test("a late list cannot revive an archive, but a later restore can be archived again", async ({ page }) => {
  let hold = false;
  let release: (() => void) | undefined;
  let archives = 0;
  await page.routeWebSocket(bridge, (socket) => {
    const server = socket.connectToServer();
    const reads = new Set<string>();
    socket.onMessage((data) => {
      const req = JSON.parse(String(data));
      if (req.op === "thread.list" && req.bot === "kami" && hold) reads.add(req.id);
      if (req.op === "thread.remove") {
        // The next fresh list models a restore in Hermes. Keep the mock's saved row.
        archives++;
        socket.send(JSON.stringify({ id: req.id, ok: true, result: { thread: req.thread, archived: true } }));
      } else server.send(data);
    });
    server.onMessage((data) => {
      if (reads.delete(JSON.parse(String(data)).id)) release = () => socket.send(data);
      else socket.send(data);
    });
  });
  const p = await project(page);
  const list = () => mock("mock.emit", { events: [{ event: "thread.added", bot: "kami", thread: "other", title: "" }] });
  hold = true;
  await list();
  await expect.poll(() => !!release).toBe(true);
  const archive = async () => {
    await p.side.getByTestId("thread-x").click();
    await page.getByTestId("thread-confirm-remove").click();
    await expect(p.side).toHaveCount(0);
  };
  await archive();
  release!();
  await mock("mock.emit", { events: [{ event: "thread.moved", bot: "kami", thread: p.session, cwd: "" },
    { event: "bot.status", bot: "kami", status: "offline", running: false }] });
  await expect(p.group.getByTestId("thread-x")).toHaveCount(0);
  await expect(page.getByTestId(`space-thread-${p.session}`)).toHaveCount(0);
  hold = false;
  await mock("mock.emit", { events: [{ event: "bot.status", bot: "kami", status: "online", running: false }] });
  await list();
  await expect(p.side).toBeVisible();
  await archive();
  expect(archives).toBe(2);
});
