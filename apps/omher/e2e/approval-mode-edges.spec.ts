import { expect, test, type Page } from "@playwright/test";

const MOCK = process.env.OMHER_MOCK_PORT || "5308";

async function open(page: Page, thread = false) {
  const control = page.getByTestId("approval-mode");
  const calls: (boolean | undefined)[] = [];
  let main = "";
  const bridge = {
    interrupts: 0,
    current: false, available: true, holdWrite: false, holdRead: false, connections: 0,
    session: "", holdOpen: false, resetOnProbe: false,
    marker: "initial" as unknown,
    writes: [] as { yolo: boolean; conversation?: unknown }[],
    gateway: (_status: "offline" | "online" | "restarted") => {},
    reopen: undefined as ((ok: boolean) => void) | undefined,
    event: (_event: "chat.reset" | "chat.resync") => {},
    barrier: () => {},
    release: undefined as (() => void) | undefined,
    disconnect: async () => {},
    turn: (_running: boolean) => {},
  };
  await page.routeWebSocket(url => url.port === MOCK, ws => {
    const server = ws.connectToServer();
    bridge.connections++;
    bridge.disconnect = () => ws.close();
    bridge.event = event => ws.send(JSON.stringify({
      event, bot: "kami", ...(thread && { session: bridge.session }),
    }));
    bridge.barrier = () => ws.send(JSON.stringify({
      event: "message", bot: "kami", ...(thread && { session: bridge.session }), id: "after-reply", text: "After the old reply", reply_stamp: "a".repeat(64),
    }));
    bridge.gateway = status => ws.send(JSON.stringify(status === "restarted"
      ? { event: "bot.restarted", bot: "kami", ok: true }
      : { event: "bot.status", bot: "kami", status, running: false }));
    bridge.turn = running => ws.send(JSON.stringify({
      event: running ? "turn.start" : "turn.end", bot: "kami", outcome: "done",
      ...(thread && { session: bridge.session }),
    }));
    ws.onMessage(raw => {
      const msg = JSON.parse(String(raw));
      if (msg.op === "chat.interrupt") bridge.interrupts++;
      if (bridge.resetOnProbe && msg.op === "hello") {
        bridge.resetOnProbe = false;
        bridge.event("chat.reset");
      }
      if (bridge.holdOpen && msg.bot === "kami" && (thread
        ? msg.op === "thread.open" && msg.thread === bridge.session
        : msg.op === "chat.open" && !msg.existing_only)) {
        bridge.reopen = ok => {
          bridge.reopen = undefined;
          if (ok) server.send(raw);
          else ws.send(JSON.stringify({ id: msg.id, ok: false, error: { code: "refused", message: "reopen refused" } }));
        };
        return;
      }
      if (msg.op !== "chat.approval_mode") return server.send(raw);
      bridge.session = msg.session;
      calls.push(msg.yolo);
      const { id, op, ...params } = msg;
      const { session, yolo, conversation } = params;
      expect(session).toBeTruthy();
      main ||= session;
      expect(params).toStrictEqual({ bot: "kami", session, ...(session !== main && { thread: true }),
        ...(yolo !== undefined && { yolo, conversation: expect.any(String) }) });
      if (yolo !== undefined) bridge.writes.push({ yolo, conversation });
      const result = bridge.available ? { yolo: msg.yolo ?? bridge.current, profile: "manual", conversation: bridge.marker } : {};
      const reply = () => ws.send(JSON.stringify({ id, ok: true, result }));
      if (msg.yolo === undefined ? bridge.holdRead : bridge.holdWrite) bridge.release = reply;
      else reply();
    });
  });
  await page.goto("/");
  await expect(control).toHaveAttribute("aria-pressed", "false");
  if (thread) {
    await page.getByTestId("bot-kami").click({ button: "right" });
    await page.getByTestId("row-menu").getByTestId("row-new-thread").click();
    await expect(page.getByTestId("thread-chat").getByTestId("approval-mode")).toHaveAttribute("aria-pressed", "false");
    await expect(page.getByTestId("thread-chat")).toHaveAttribute("data-thread", bridge.session);
  }
  calls.length = 0;
  return { bridge, calls, control };
}

test("global shortcuts stay outside the YOLO dialog and resume after dismissal", async ({ page }) => {
  const { bridge, control } = await open(page);
  const chord = await page.evaluate(() => /Mac|iPhone|iPad/.test(navigator.platform)) ? "Meta" : "Control+Shift";
  const rows = page.locator("[data-testid=session-list] .ss-row");
  const dialog = page.getByRole("dialog", { name: "Enable YOLO for this conversation?" });
  await expect(rows).toHaveCount(0);
  await control.click();
  await expect(dialog.getByRole("button", { name: "Cancel" })).toBeFocused();
  await page.keyboard.press(`${chord}+t`);
  await expect(dialog).toBeVisible();
  await page.keyboard.press(`${chord}+p`);
  await expect(page.getByTestId("goto-picker")).toHaveCount(0);
  await expect(rows).toHaveCount(0);
  await page.keyboard.press("Escape");
  await expect(control).toBeFocused();
  expect(bridge.writes).toEqual([]);
  await page.keyboard.press(`${chord}+t`);
  await expect(rows).toHaveCount(1);
});

test("Escape closes only the YOLO dialog without clearing the reply target", async ({ page }) => {
  const { bridge, control } = await open(page);
  bridge.barrier();
  await page.getByTestId("message-reply").last().click();
  const target = page.getByTestId("reply-tag");
  await expect(target).toContainText("After the old reply");
  await control.click();
  const dialog = page.getByRole("dialog", { name: "Enable YOLO for this conversation?" });
  await expect(dialog).toBeVisible();
  await page.keyboard.press("Escape");
  await expect.soft(dialog).toBeHidden({ timeout: 1000 });
  await expect(target).toContainText("After the old reply");
  expect(bridge.writes).toEqual([]);
  await page.getByTestId("composer").press("Escape");
  await expect(target).toHaveCount(0);
});

test("visibility return without window focus refreshes external session changes", async ({ page }) => {
  const { bridge, calls, control } = await open(page);
  const visibility = (hidden: boolean) => page.evaluate(hidden => {
    Object.defineProperties(document, {
      hidden: { configurable: true, value: hidden },
      visibilityState: { configurable: true, value: hidden ? "hidden" : "visible" },
    });
    document.dispatchEvent(new Event("visibilitychange"));
  }, hidden);
  await control.click();
  const dialog = page.getByRole("dialog", { name: "Enable YOLO for this conversation?" });
  await expect(dialog).toBeVisible();
  await visibility(true);
  await expect(dialog).toBeHidden();
  expect(calls).toEqual([]);
  bridge.current = true;
  await visibility(false);
  await expect(control).toHaveAttribute("aria-pressed", "true");
  expect(calls).toEqual([undefined]);
});

test("a replacement socket refreshes the same session without focus", async ({ page }) => {
  const { bridge, calls, control } = await open(page);
  const connections = bridge.connections;
  bridge.current = true;
  await bridge.disconnect();
  await expect.poll(() => bridge.connections).toBeGreaterThan(connections);
  await expect(control).toHaveAttribute("aria-pressed", "true");
  expect(calls.every(value => value === undefined)).toBe(true);
});

test("failed confirmation leaves keyboard focus and never enables YOLO", async ({ page }) => {
  const { calls, control } = await open(page);
  const errors: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.evaluate(() => { HTMLDialogElement.prototype.showModal = () => { throw new Error("dialog unavailable"); }; });
  await control.press("Space");
  await expect(control).toBeFocused();
  await expect(control).toHaveAttribute("aria-pressed", "false");
  expect(calls).toEqual([]);
  expect(errors).toEqual([]);
});

test("automatic retry keeps focus when the retry button disappears", async ({ page }) => {
  const { bridge, control } = await open(page);
  const focus = () => page.evaluate(() => window.dispatchEvent(new Event("focus")));
  bridge.available = false;
  await focus();
  const retry = page.getByRole("button", { name: "Check again" });
  await retry.focus();
  await expect(retry).toBeFocused();
  bridge.available = true;
  await focus();
  await expect(control).toHaveAttribute("aria-pressed", "false");
  await expect(control).toBeFocused();
});

async function pendingWrite(page: Page) {
  const context = await open(page);
  context.bridge.holdWrite = true;
  await context.control.press("Space");
  await page.getByRole("dialog", { name: "Enable YOLO for this conversation?" }).getByRole("button", { name: "Enable YOLO" }).click();
  await expect.poll(() => !!context.bridge.release).toBe(true);
  await expect(context.control).toBeDisabled();
  return context;
}

test("busy transitions and focus bursts during a write coalesce without replay", async ({ page }) => {
  const { bridge, control, calls } = await pendingWrite(page);
  await control.press("Enter");
  for (const running of [true, false, true, false]) {
    bridge.turn(running);
    await expect(page.getByTestId("stop")).toHaveCount(running ? 1 : 0);
    await page.evaluate(() => {
      window.dispatchEvent(new Event("blur"));
      window.dispatchEvent(new Event("focus"));
    });
  }
  expect(calls).toEqual([true]);
  bridge.release!();
  await expect(control).toHaveAttribute("aria-pressed", "false");
  expect(calls).toEqual([true, undefined]);
});

test("a shared marker never transfers the opt-in to a thread or a new page", async ({ page }) => {
  const { control, bridge } = await open(page);
  const dialog = page.getByRole("dialog", { name: "Enable YOLO for this conversation?" });
  await control.click();
  await dialog.getByRole("checkbox").check();
  await dialog.getByRole("button", { name: "Enable YOLO" }).click();
  await expect(control).toHaveAttribute("aria-pressed", "true");
  await control.click();
  await expect(control).toHaveAttribute("aria-pressed", "false");
  await page.getByTestId("bot-kami").click({ button: "right" });
  await page.getByTestId("row-menu").getByTestId("row-new-thread").click();
  await page.getByTestId("thread-chat").getByTestId("approval-mode").click();
  await expect(dialog).toBeVisible();
  await page.keyboard.press("Escape");
  await page.getByTestId("thread-back").click();
  await expect(page.getByRole("button", { name: "Ask again", exact: true })).toBeVisible();
  await control.click();
  await expect(control).toHaveAttribute("aria-pressed", "true");
  await page.reload();
  await expect(control).toHaveAttribute("aria-pressed", "false");
  await control.click();
  await expect(dialog).toBeVisible();
  expect(bridge.writes.map(write => write.yolo)).toEqual([true, false, true]);
});

test("coalesced reads keep the opt-in only for an unchanged conversation", async ({ page }) => {
  const { control, bridge, calls } = await open(page);
  const dialog = page.getByRole("dialog", { name: "Enable YOLO for this conversation?" });
  await control.click();
  await dialog.getByRole("checkbox").check();
  await dialog.getByRole("button", { name: "Enable YOLO" }).click();
  await expect(control).toHaveAttribute("aria-pressed", "true");
  bridge.holdRead = true;
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect.poll(() => !!bridge.release).toBe(true);
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  bridge.holdRead = false;
  bridge.release!();
  await expect(control).toHaveAttribute("aria-pressed", "false");
  await control.click();
  await expect(control).toHaveAttribute("aria-pressed", "true");
  expect(calls).toEqual([true, undefined, undefined, true]);
});

test("late main write does not overwrite a newly opened thread or replay a queued read", async ({ page }) => {
  const { bridge, control, calls } = await pendingWrite(page);
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await page.getByTestId("bot-kami").click({ button: "right" });
  await page.getByTestId("row-menu").getByTestId("row-new-thread").click();
  await expect(control).toHaveAttribute("aria-pressed", "false");
  bridge.release!();
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect.poll(() => calls.length).toBe(3);
  await expect(control).toHaveAttribute("aria-pressed", "false");
  expect(calls).toEqual([true, undefined, undefined]);
});

test("gateway restart also reopens a thread whose first open is pending", async ({ page }) => {
  const { bridge, control, calls } = await open(page, true);
  const session = bridge.session;
  bridge.holdOpen = true;
  await page.evaluate(async session => {
    const { getStore, folderKey } = await import("/src/state/store.ts" as string);
    const { dispatch, actions } = getStore();
    dispatch({ type: "chat.forget", bot: folderKey("kami", session) });
    void actions.openThread("kami", session);
  }, session);
  await expect.poll(() => !!bridge.reopen).toBe(true);
  const first = bridge.reopen!;
  bridge.gateway("restarted");
  await expect.poll(() => !!bridge.reopen && bridge.reopen !== first).toBe(true);
  expect(calls).toStrictEqual([]);
  bridge.reopen!(true);
  await expect(control).toHaveAttribute("aria-pressed", "false");
  expect(calls).toStrictEqual([undefined]);
});

test("a restart retires a thread.open already in flight on the old gateway", async ({ page }) => {
  const { bridge, control, calls } = await open(page, true);
  bridge.holdOpen = true;
  bridge.event("chat.resync");
  await expect.poll(() => !!bridge.reopen).toBe(true);
  const oldOpen = bridge.reopen!;
  bridge.gateway("restarted");
  await expect.poll(() => !!bridge.reopen && bridge.reopen !== oldOpen).toBe(true);
  const newOpen = bridge.reopen!;
  oldOpen(true);
  await expect(control).toHaveCount(0);
  newOpen(false);
  await expect(page.getByTestId("chat-error")).toContainText("reopen refused");
  await expect(control).toHaveCount(0);
  expect(calls).toStrictEqual([]);
});

test("the store refuses a tokenless change even with a current scope", async ({ page }) => {
  const { bridge, calls } = await open(page);
  const result = await page.evaluate(async session => {
    const { getStore, approvalModeKey } = await import("/src/state/store.ts" as string);
    const { actions, getState } = getStore();
    const scope = approvalModeKey(getState(), "kami");
    if (!scope) throw new Error("missing open chat");
    return actions.approvalMode({ bot: "kami", session, yolo: true }, scope).then(() => "sent", () => "refused");
  }, bridge.session);
  expect(result).toBe("refused");
  expect(calls).toStrictEqual([]);
});

for (const thread of [false, true]) {
  const where = thread ? "thread" : "main";
  test(`${where}: Escape closes only the YOLO dialog during a running answer`, async ({ page }) => {
    const { bridge, control, calls } = await open(page, thread);
    bridge.turn(true);
    await expect(page.getByTestId("stop")).toBeVisible();
    await expect.poll(() => calls.length).toBeGreaterThan(0);
    await expect(control).toHaveAttribute("aria-pressed", "false");
    const dialog = page.getByRole("dialog", { name: "Enable YOLO for this conversation?" });
    await control.click();
    await expect(dialog.getByRole("button", { name: "Cancel" })).toBeFocused();
    await page.keyboard.press("Escape");
    await expect.soft(dialog).toBeHidden({ timeout: 1000 });
    expect(bridge.interrupts).toBe(0);
    expect(bridge.writes).toEqual([]);
    await expect(control).toBeFocused();
    await expect(page.getByTestId("stop")).toBeVisible();
    // The same shortcut outside the dialog must still reach the active turn.
    await page.keyboard.press("Escape");
    await expect.poll(() => bridge.interrupts).toBe(1);
  });

  test(`${where}: dismiss, refresh and repeated activation never grant an extra approval`, async ({ page }) => {
    const { calls, control } = await open(page, thread);
    const dialog = page.getByRole("dialog", { name: "Enable YOLO for this conversation?" });
    const enable = dialog.getByRole("button", { name: "Enable YOLO" });
    for (const action of ["cancel", "escape", "backdrop", "focus"]) {
      await control.press("Enter");
      await expect(dialog).toContainText(thread ? "Thread" : "Main chat");
      const cancel = dialog.getByRole("button", { name: "Cancel" });
      await expect(cancel).toBeFocused();
      if (action === "cancel") await cancel.click();
      if (action === "escape") await page.keyboard.press("Escape");
      if (action === "backdrop") await page.mouse.click(4, 4);
      if (action === "focus") await page.evaluate(() => window.dispatchEvent(new Event("focus")));
      await expect(dialog).toBeHidden();
      await expect(control).toBeFocused();
      await expect(control).toHaveAttribute("aria-pressed", "false");
      expect(calls).toEqual(action === "focus" ? [undefined] : []);
    }
    await control.press("Space");
    const skip = dialog.getByRole("checkbox", { name: "Don't ask again in this conversation" });
    await page.keyboard.press("Shift+Tab");
    await expect(skip).toBeFocused();
    await expect(skip).not.toBeChecked();
    await page.keyboard.press("Tab");
    await expect(dialog.getByRole("button", { name: "Cancel" })).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(enable).toBeFocused();
    await enable.evaluate(button => { button.click(); button.click(); });
    await expect(control).toHaveAttribute("aria-pressed", "true");
    await expect(control).toBeFocused();
    await control.press("Enter");
    await expect(control).toHaveAttribute("aria-pressed", "false");
    expect(calls).toEqual([undefined, true, false]);
  });

  test(`${where}: replay recovery rechecks the same session only after a confirmed reopen`, async ({ page }) => {
    const { bridge, calls, control } = await open(page, thread);
    const { session, connections } = bridge;
    const scope = () => page.evaluate(async ({ session, thread }) => {
      const { getStore, folderKey, approvalModeKey } = await import("/src/state/store.ts" as string);
      return approvalModeKey(getStore().getState(), thread ? folderKey("kami", session) : "kami");
    }, { session, thread });
    await control.press("Space");
    await page.getByRole("dialog", { name: "Enable YOLO for this conversation?" }).getByRole("button", { name: "Enable YOLO" }).click();
    await expect(control).toHaveAttribute("aria-pressed", "true");
    const before = await scope();
    expect(before).toBeTruthy();
    bridge.holdOpen = bridge.holdRead = true;
    bridge.marker = "after replay";
    bridge.event("chat.resync");
    await expect.poll(() => !!bridge.reopen).toBe(true);
    expect.soft(await scope()).toBeNull();
    await expect.soft(control).toHaveCount(0, { timeout: 1000 });
    expect(calls).toStrictEqual([true]);
    bridge.reopen!(true);
    await expect.poll(() => !!bridge.release, { timeout: 2000 }).toBe(true);
    expect(await scope()).toBeTruthy();
    expect(await scope()).not.toBe(before);
    await expect(control).toBeDisabled();
    await expect(control).not.toHaveAttribute("aria-pressed", "true");
    bridge.release!();
    await expect(control).toHaveAttribute("aria-pressed", "false");
    expect(bridge.session).toBe(session);
    expect(bridge.connections).toBe(connections);
    expect(calls).toStrictEqual([true, undefined]);
    expect(bridge.writes).toStrictEqual([{ yolo: true, conversation: "initial" }]);
  });

  test(`${where}: a late replay open cannot confirm a newer refused resync`, async ({ page }) => {
    const { bridge, calls, control } = await open(page, thread);
    bridge.holdOpen = true;
    bridge.event("chat.resync");
    await expect.poll(() => !!bridge.reopen).toBe(true);
    bridge.event("chat.resync");
    bridge.reopen!(true);
    await expect.poll(() => !!bridge.reopen).toBe(true);
    await expect.soft(control).toHaveCount(0, { timeout: 1000 });
    bridge.reopen!(false);
    await expect(page.getByTestId("chat-error")).toContainText("reopen refused");
    await expect(control).toHaveCount(0);
    expect(calls).toStrictEqual([]);
  });

  test(`${where}: gateway replacement on the same socket waits for a successful reopen`, async ({ page }) => {
    const { bridge, calls, control } = await open(page, thread);
    const { session, connections } = bridge;
    bridge.holdOpen = true;
    bridge.gateway("offline");
    await expect(control).toHaveCount(0);
    bridge.current = true;
    bridge.marker = "replacement";
    bridge.gateway("online");
    await expect.poll(() => page.evaluate(async () => {
      const { getStore } = await import("/src/state/store.ts" as string);
      return getStore().getState().bots.find((b: { name: string }) => b.name === "kami")?.status;
    })).toBe("online");
    await expect(control).toHaveCount(0);
    bridge.gateway("restarted");
    await expect.poll(() => !!bridge.reopen).toBe(true);
    await expect.soft(control).toHaveCount(0, { timeout: 1000 });
    await page.evaluate(() => window.dispatchEvent(new Event("focus")));
    bridge.reopen!(false);
    await expect(page.getByTestId("chat-error")).toContainText("reopen refused");
    await expect(control).toHaveCount(0);
    bridge.event("chat.resync");
    await expect.poll(() => !!bridge.reopen).toBe(true);
    await expect(control).toHaveCount(0);
    expect(calls).toStrictEqual([]);
    bridge.reopen!(true);
    await expect(control).toHaveAttribute("aria-pressed", "true");
    expect(bridge.session).toBe(session);
    expect(bridge.connections).toBe(connections);
    expect(calls).toStrictEqual([undefined]);
    await control.press("Enter");
    await expect(control).toHaveAttribute("aria-pressed", "false");
    expect(bridge.writes).toStrictEqual([{ yolo: false, conversation: "replacement" }]);
  });

  test(`${where}: absent or malformed read markers never enable writes`, async ({ page }) => {
    const { bridge, calls, control } = await open(page, thread);
    const retry = page.getByRole("button", { name: "Check again" });
    for (const marker of [undefined, "", "  ", 7, null]) {
      bridge.marker = marker;
      await page.evaluate(() => window.dispatchEvent(new Event("focus")));
      await expect(control).toBeDisabled({ timeout: 1500 });
      await expect(retry).toBeVisible();
      await control.press("Enter");
      expect(bridge.writes).toStrictEqual([]);
    }
    bridge.marker = "valid";
    await retry.click();
    await expect(control).toHaveAttribute("aria-pressed", "false");
    expect(calls).toStrictEqual(Array(6).fill(undefined));
  });

  test(`${where}: a stale confirmation carries the original marker and rejects a foreign reply`, async ({ page }) => {
    const { bridge, calls, control } = await open(page, thread);
    const before = bridge.marker;
    await control.press("Enter");
    await expect(page.getByRole("dialog", { name: "Enable YOLO for this conversation?" })).toBeVisible();
    await page.getByRole("dialog").getByRole("checkbox").check();
    // Another window reset the conversation without notifying this client.
    bridge.marker = "other conversation";
    await page.getByRole("dialog", { name: "Enable YOLO for this conversation?" }).getByRole("button", { name: "Enable YOLO" }).click();
    await expect.poll(() => bridge.writes.length).toBe(1);
    expect.soft(bridge.writes).toStrictEqual([{ yolo: true, conversation: before }]);
    const retry = page.getByRole("button", { name: "Check again" });
    await expect(retry).toBeVisible({ timeout: 1500 });
    await expect(control).toBeDisabled();
    expect(calls).toStrictEqual([true]);
    await retry.click();
    await expect(control).toHaveAttribute("aria-pressed", "false");
    expect(calls).toStrictEqual([true, undefined]);
    await control.press("Enter");
    await page.getByRole("dialog", { name: "Enable YOLO for this conversation?" }).getByRole("button", { name: "Enable YOLO" }).click();
    await expect(control).toHaveAttribute("aria-pressed", "true");
    expect(bridge.writes).toStrictEqual([
      { yolo: true, conversation: before }, { yolo: true, conversation: "other conversation" },
    ]);
    // An older bridge omitting the echo is not confirmation of disabling either.
    bridge.marker = undefined;
    await control.press("Space");
    await expect(retry).toBeVisible();
    await expect(control).toBeDisabled();
    expect(bridge.writes.at(-1)).toStrictEqual({ yolo: false, conversation: "other conversation" });
    expect(calls).toStrictEqual([true, undefined, true, false]);
  });

  test(`${where}: only a confirmed opt-in skips the next prompt, until revoked`, async ({ page }) => {
    const { calls, control } = await open(page, thread);
    const dialog = page.getByRole("dialog", { name: "Enable YOLO for this conversation?" });
    const skip = dialog.getByRole("checkbox");
    const ask = page.getByRole("button", { name: "Ask again", exact: true });
    await control.click();
    await skip.check();
    await page.keyboard.press("Escape");
    await control.click();
    await expect(skip).not.toBeChecked();
    await skip.press("Space");
    await dialog.getByRole("button", { name: "Enable YOLO" }).click();
    await expect(control).toHaveAttribute("aria-pressed", "true");
    await control.click();
    await expect(control).toHaveAttribute("aria-pressed", "false");
    await page.evaluate(() => window.dispatchEvent(new Event("focus")));
    await expect.poll(() => calls.length).toBe(3);
    await expect(ask).toBeVisible();
    expect(calls).toEqual([true, false, undefined]);
    await control.press("Enter");
    await expect(control).toHaveAttribute("aria-pressed", "true");
    await ask.press("Enter");
    await expect(control).toBeFocused();
    await control.click();
    await expect(control).toHaveAttribute("aria-pressed", "false");
    await control.click();
    await expect(skip).not.toBeChecked();
    await expect(dialog).toBeVisible();
    expect(calls).toEqual([true, false, undefined, true, false]);
  });

  for (const reason of ["marker", "reset", "unavailable", "disconnect"]) {
    test(`${where}: ${reason} invalidates a remembered confirmation`, async ({ page }) => {
      const { bridge, control, calls } = await open(page, thread);
      await control.click();
      await page.getByRole("dialog").getByRole("checkbox").check();
      await page.getByRole("button", { name: "Enable YOLO" }).click();
      await expect(page.getByRole("button", { name: "Ask again", exact: true })).toBeVisible();
      if (reason === "reset") bridge.event("chat.reset");
      else if (reason === "disconnect") await bridge.disconnect();
      else {
        if (reason === "marker") bridge.marker = "replacement";
        else bridge.available = false;
        await page.evaluate(() => window.dispatchEvent(new Event("focus")));
        if (!bridge.available) {
          const retry = page.getByRole("button", { name: "Check again" });
          await expect(retry).toBeVisible();
          bridge.available = true;
          await retry.click();
        }
      }
      await expect(control).toHaveAttribute("aria-pressed", "false");
      await control.click();
      await expect(page.getByRole("dialog", { name: "Enable YOLO for this conversation?" })).toBeVisible();
      expect(calls.filter(value => value !== undefined)).toEqual([true]);
    });
  }

  test(`${where}: idle reset drops YOLO even with the same runtime id`, async ({ page }) => {
    const { bridge, calls, control } = await open(page, thread);
    const session = bridge.session;
    bridge.current = true;
    await page.evaluate(() => window.dispatchEvent(new Event("focus")));
    await expect(control).toHaveAttribute("aria-pressed", "true");
    bridge.current = false;
    bridge.holdRead = true;
    bridge.event("chat.reset");
    await expect(page.getByText("Started a fresh conversation.")).toBeVisible();
    await expect(control).toBeDisabled();
    await expect(control).not.toHaveAttribute("aria-pressed", "true");
    await expect.poll(() => !!bridge.release).toBe(true);
    bridge.release!();
    await expect(control).toHaveAttribute("aria-pressed", "false");
    expect(bridge.session).toBe(session);
    expect(calls).toEqual([undefined, undefined]);
  });

  for (const op of ["read", "write"]) {
    test(`${where}: reset retires a deferred ${op} and its queued refresh`, async ({ page }) => {
      const { bridge, calls, control } = await open(page, thread);
      if (op === "write") {
        bridge.holdWrite = true;
        await control.press("Space");
        await page.getByRole("dialog", { name: "Enable YOLO for this conversation?" }).getByRole("button", { name: "Enable YOLO" }).click();
      } else {
        bridge.holdRead = bridge.current = true;
        await page.evaluate(() => window.dispatchEvent(new Event("focus")));
      }
      await expect.poll(() => !!bridge.release).toBe(true);
      await expect(control).toBeDisabled();
      await page.evaluate(() => window.dispatchEvent(new Event("focus")));
      bridge.holdRead = bridge.current = false;
      bridge.event("chat.reset");
      await expect(control).toHaveAttribute("aria-pressed", "false");
      bridge.release!();
      // Wait for a subsequent frame without invalidating the very snapshot under test.
      bridge.barrier();
      await expect(page.getByTestId("bubble-bot").getByText("After the old reply", { exact: true })).toBeVisible();
      await expect(control).toHaveAttribute("aria-pressed", "false");
      expect(calls).toEqual([op === "write" ? true : undefined, undefined]);
    });
  }

  test(`${where}: reconnect hides YOLO through stale, failed and retrying opens`, async ({ page }) => {
    const { bridge, calls, control } = await open(page, thread);
    const session = bridge.session;
    bridge.holdOpen = bridge.current = true;
    await bridge.disconnect();
    await expect.poll(() => !!bridge.reopen).toBe(true);
    await expect.soft(control).toHaveCount(0, { timeout: 1000 });
    bridge.reopen!(false);
    await expect(page.getByTestId("chat-error")).toContainText("reopen refused");
    await expect.soft(control).toHaveCount(0, { timeout: 1000 });
    bridge.event("chat.resync");
    await expect.poll(() => !!bridge.reopen).toBe(true);
    await expect.soft(control).toHaveCount(0, { timeout: 1000 });
    expect.soft(calls).toEqual([]);
    bridge.reopen!(true);
    await expect(page.getByTestId("chat-error")).toHaveCount(0);
    await expect(control).toHaveAttribute("aria-pressed", "true");
    expect(bridge.session).toBe(session);
    expect(calls).toEqual([undefined]);
  });

  test(`${where}: a wake probe cannot replay a confirmed write across reset`, async ({ page }) => {
    const { bridge, calls, control } = await open(page, thread);
    bridge.resetOnProbe = true;
    await control.press("Enter");
    await page.getByRole("button", { name: "Enable YOLO" }).evaluate(button => {
      button.addEventListener("click", () => window.dispatchEvent(new Event("online")), { once: true });
      button.click();
    });
    await expect(page.getByText("Started a fresh conversation.")).toBeVisible();
    await expect.poll(() => calls.length).toBeGreaterThan(0);
    expect(calls).toEqual([undefined]);
    await expect(control).toHaveAttribute("aria-pressed", "false");
  });

  for (const change of ["reset", "connection", "gateway"]) {
    test(`${where}: ${change} during confirmation invalidates the click before dispatch`, async ({ page }) => {
      const { bridge, calls, control } = await open(page, thread);
      // Deliver the entire transition synchronously: React cannot unmount the old button mid-click.
      await control.press("Enter");
      await page.getByRole("button", { name: "Enable YOLO" }).evaluate(async (button, { change, thread, session }) => {
        const { getStore, folderKey } = await import("/src/state/store.ts" as string);
        const { dispatch } = getStore();
        button.addEventListener("click", () => {
          const now = Date.now();
          if (change === "reset") {
            dispatch({ type: "event", now, ev: { event: "chat.reset", bot: "kami", ...(thread && { session }) } });
          } else {
            if (change === "gateway") {
              dispatch({ type: "event", now, ev: { event: "bot.restarted", bot: "kami", ok: true } });
            } else {
              dispatch({ type: "conn", status: "closed", now });
              dispatch({ type: "conn", status: "open", now });
            }
            dispatch({ type: "chat.opened", bot: thread ? folderKey("kami", session) : "kami", thread, now,
              res: { session_id: session, messages: [], running: false, model: "", provider: "", reasoning: "" } });
          }
        }, { once: true });
        button.click();
      }, { change, thread, session: bridge.session });
      await expect.poll(() => calls.length).toBeGreaterThan(0);
      expect(calls).toEqual([undefined]);
      await expect(control).toHaveAttribute("aria-pressed", "false");
    });
  }
}