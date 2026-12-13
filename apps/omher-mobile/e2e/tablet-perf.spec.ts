import { test, expect } from "./fixtures";

test("tablet typing and background requests do not reprocess every prior reply", async ({ page, bridges }) => {
  const { north } = bridges;
  await north.call("mock.clearHistory", { bot: "kami" });
  for (let n = 0; n < 80; n++) {
    await north.call("mock.watchRun", { bot: "kami", name: "history", text: "### Release " + n + "\n\n**Build** report for `project/main`.\n\n- Confirm\n- Check\n- Done" });
  }
  await page.setViewportSize({ width: 1180, height: 820 });
  await page.addInitScript(() => {
    const original = Date.prototype.toLocaleString;
    let calls = 0;
    const parse = JSON.parse;
    let routeParses = 0;
    JSON.parse = (text, reviver) => {
      const result = parse(text, reviver);
      if (Array.isArray(result) && result.length >= 3 && typeof result[1] === "number" && result[2] === "kami") routeParses++;
      return result;
    };
    Object.assign(window, { dateCalls: () => calls, routeParses: () => routeParses });
    Date.prototype.toLocaleString = function (...args) {
      calls++;
      return Reflect.apply(original, this, args);
    };
  });
  await page.goto("/");
  await page.getByTestId("add-server").click();
  await page.getByTestId("server-host").fill("north.example.test");
  await page.getByTestId("server-port").fill(String(north.port));
  await page.getByTestId("server-token").fill(north.token);
  await page.getByTestId("server-connect").click();
  await page.locator('[data-bot="kami"]').click();
  await expect(page.getByTestId("chat-message")).toHaveCount(80);
  const input = page.getByTestId("chat-input");
  await input.fill("Draft");
  const dateCalls = () => page.evaluate(() => Reflect.get(window, "dateCalls")());
  const start = await dateCalls();
  const before = performance.now();
  await input.pressSequentially("1234567890");
  const elapsed = performance.now() - before;
  await expect(input).toHaveValue("Draft1234567890");
  const formats = await dateCalls() - start;
  console.log({ formats, elapsed });
  expect(formats).toBeLessThan(80);
  const readParses = () => page.evaluate(() => Reflect.get(window, "routeParses")());
  const prior = await readParses();
  await north.call("mock.ask", { bot: "friren", kind: "approval" });
  await expect(page.getByTestId("tab-needs")).toContainText("1");
  const routeParses = await readParses() - prior;
  console.log({ routeParses });
  expect(routeParses).toBeLessThan(80);
  const opens = await north.calls("chat.open");
  const beforeRename = await dateCalls();
  await north.call("bots.rename", { bot: "friren", name: "Another name" });
  await expect(page.locator('[data-bot="friren"]')).toContainText("Another name");
  const renameFormats = await dateCalls() - beforeRename;
  const status = page.getByTestId("chat-pane").locator(".chat-header [data-status]");
  await north.call("mock.botStatus", { bot: "kami", status: "offline" });
  await expect(status).toHaveAttribute("data-status", "offline");
  await north.call("mock.botStatus", { bot: "kami", status: "online" });
  await expect(status).toHaveAttribute("data-status", "available");
  const statusFormats = await dateCalls() - beforeRename - renameFormats;
  console.log({ renameFormats, statusFormats });
  expect({ renameFormats, statusFormats }).toEqual({ renameFormats: 0, statusFormats: 0 });
  expect(await north.calls("chat.open")).toEqual(opens);

  // New deltas may share one Markdown render. Keep completed replies untouched,
  // and replace a partial stream with the final message even during a burst.
  const emit = (...events: Record<string, unknown>[]) =>
    north.call("mock.emit", { events: events.map((event) => ({ ...event, bot: "kami" })) });
  const beforeStream = await dateCalls();
  await emit({ event: "turn.start" }, { event: "delta", text: "Starting" });
  const stream = page.getByTestId("chat-stream");
  await expect(stream).toContainText("Starting");
  await emit(...Array.from({ length: 24 }, (_, n) => ({ event: "delta", text: " step-" + n })));
  await expect(stream).toContainText("step-23");
  expect(await dateCalls() - beforeStream).toBe(0);
  await emit(
    { event: "delta", text: " unfinished" },
    { event: "message", id: "done-stream", text: "**Complete reply**" },
    { event: "turn.end", outcome: "done" },
  );
  await expect(stream).toHaveCount(0);
  await expect(page.getByTestId("chat-message").last().locator(".bubble strong")).toHaveText("Complete reply");
  await expect(input).toHaveValue("Draft1234567890");
});
