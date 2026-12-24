// The Room header and the New bot dialog on a phone (a 390px and a 320px touch window): every control is on the screen,
// takes a tap at its own centre and lies on no other control.
import { expect, test, type Browser, type Page } from "@playwright/test";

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
      if (msg.id === "pp1") res(msg);
    };
    ws.send(JSON.stringify({ id: "pp1", op, ...params }));
  });
  ws.close();
  expect(reply.ok, JSON.stringify(reply)).toBe(true);
  return reply.result;
}

async function phone(browser: Browser, page: Page, width: number, lang: string): Promise<Page> {
  await page.goto("/");
  const context = await browser.newContext({
    baseURL: new URL(page.url()).origin,
    storageState: await page.context().storageState(),
    viewport: { width, height: 844 },
    hasTouch: true,
    isMobile: true,
    reducedMotion: "reduce",
  });
  const p = await context.newPage();
  await p.addInitScript((l) => localStorage.setItem("omher.lang", l), lang);
  await p.goto("/");
  await expect(p.locator(".window.narrow")).toBeVisible();
  return p;
}

/** What is wrong with the controls `sel` finds: off the screen, covered at the centre, or lying on one another. */
const faults = (page: Page, sel: string) =>
  page.evaluate((s) => {
    const els = [...document.querySelectorAll<HTMLElement>(s)].filter((e) => e.checkVisibility() && e.getBoundingClientRect().width > 0);
    const name = (e: Element) => e.getAttribute("data-testid") ?? e.getAttribute("aria-label") ?? e.textContent ?? "";
    const boxes = els.map((e) => ({ n: name(e), e, r: e.getBoundingClientRect() }));
    const out: string[] = [];
    if (!boxes.length) out.push("no control found");
    for (const { n, e, r } of boxes) {
      if (r.left < 0 || r.right > window.innerWidth || r.top < 0 || r.bottom > window.innerHeight) out.push(`${n} off screen: ${r.left} to ${r.right}`);
      else if (!e.contains(document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2))) out.push(`${n} covered`);
    }
    boxes.forEach((a, i) => {
      for (const b of boxes.slice(i + 1)) {
        const x = Math.min(a.r.right, b.r.right) - Math.max(a.r.left, b.r.left);
        const y = Math.min(a.r.bottom, b.r.bottom) - Math.max(a.r.top, b.r.top);
        if (x > 0.5 && y > 0.5) out.push(`${a.n} lies on ${b.n}`);
      }
    });
    return out;
  }, sel);

test.beforeEach(async () => {
  await mock("mock.reset");
});

for (const [width, lang] of [[390, "en"], [390, "ko"], [320, "en"]] as const) {
  test(`the Room header fits a ${width}px phone (${lang}): every action is reachable`, async ({ page, browser }) => {
    await mock("mock.roomSeed", {
      room_id: "room-eng",
      name: "Engineering",
      members: ["kami", "friren", "default"],
      driver_status: "working",
      events: [{ seq: 1, event_id: "e1", sender: "user", actor_kind: "user", kind: "message", text: "hello", created_at: 1 }],
    });
    await mock("rooms.context", { bot: "kami", room_id: "room-eng", purpose: "CSV export sprint", notes: "", routing: "lead", lead_member_id: "kami" });
    const p = await phone(browser, page, width, lang);
    const openRoom = async () => {
      await p.locator(".menu-b").tap();
      await p.getByTestId("side-room-room-eng").tap();
      await expect(p.getByTestId("room-narrow-chat")).toBeVisible();
      await expect(p.locator(".rm-top .pg-btn.danger")).toBeVisible();
      await expect(p.locator(".window.narrow.drawer-open")).toHaveCount(0);
    };
    await openRoom();
    expect(await faults(p, ".menu-b, .rm-top button")).toEqual([]);
    expect(await p.locator(".rm-top").evaluate((e) => e.scrollWidth - e.clientWidth)).toBe(0);
    const meta = (await p.locator(".rm-top .rm-top-meta").boundingBox())!;
    const stop = (await p.locator(".rm-top .pg-btn.danger").boundingBox())!;
    expect(meta.x + meta.width).toBeLessThanOrEqual(stop.x);

    await p.getByTestId("room-narrow-board").tap();
    await expect(p.getByTestId("room-board")).toBeVisible();
    await p.getByTestId("room-narrow-chat").tap();
    await p.getByTestId("room-settings-btn").tap();
    await expect(p.getByTestId("room-settings-pop")).toBeInViewport({ ratio: 1 });
    await p.getByTestId("room-settings-btn").tap();

    // the keyboard goes through the header in the order it is drawn: row by row, left to right
    const order = await p.evaluate(() => {
      const top = document.querySelector(".rm-top")!;
      const drawn = (e: Element) => {
        const r = e.getBoundingClientRect();
        return (r.top + r.height / 2 - top.getBoundingClientRect().top > 52 ? 10_000 : 0) + r.left;
      };
      const els = [...top.querySelectorAll("button")].filter((e) => e.checkVisibility());
      const name = (e: Element) => e.getAttribute("data-testid") ?? e.textContent;
      return { tab: els.map(name), drawn: [...els].sort((a, b) => drawn(a) - drawn(b)).map(name) };
    });
    expect(order.tab.length).toBe(6);
    expect(order.tab).toEqual(order.drawn);

    const more = p.getByTestId("room-more");
    await more.focus();
    await p.keyboard.press("Enter");
    await expect(p.locator(".rm-more-pop")).toBeVisible();
    await p.keyboard.press("Tab");
    await expect(p.getByTestId("room-refresh")).toBeFocused();
    await p.keyboard.press("Escape");
    await expect(p.locator(".rm-more-pop")).toHaveCount(0);
    await expect(more).toBeFocused();
    await p.keyboard.press("Enter");
    await p.keyboard.press("Tab");
    await p.keyboard.press("Enter");
    await expect(p.locator(".rm-more-pop")).toHaveCount(0);
    await expect(more).toBeFocused();

    await more.tap();
    expect(await faults(p, ".rm-more-pop button")).toEqual([]);
    const reads = async () => ((await mock("mock.calls")).calls as { op: string }[]).filter((c) => c.op === "rooms.state").length;
    const before = await reads();
    await p.getByTestId("room-refresh").tap();
    await expect(p.locator(".rm-more-pop")).toHaveCount(0);
    await expect.poll(reads).toBeGreaterThan(before);
    await more.tap();
    await p.getByTestId("room-new-toggle").tap();
    await expect(p.getByTestId("room-create-card")).toBeVisible();
    expect(await faults(p, ".menu-b, .rm-top button")).toEqual([]);

    await openRoom();
    await p.getByTestId("page-back").tap();
    await expect(p.getByTestId("rooms-page")).toHaveCount(0);
    await p.context().close();
  });

  test(`the New bot dialog is one column on a ${width}px phone (${lang}) and its footer is whole`, async ({ page, browser }) => {
    const p = await phone(browser, page, width, lang);
    await p.locator(".menu-b").tap();
    await p.locator(".side-add-bot").tap();
    const name = p.getByTestId("addbot-name");
    await expect(name).toBeVisible();
    const body = (await p.locator(".nb-body").boundingBox())!;
    const field = (await name.boundingBox())!;
    expect(field.width).toBeGreaterThan(body.width - 48);
    const pic = (await p.locator(".nb-pic").boundingBox())!;
    const fields = (await p.locator(".nb-fields").boundingBox())!;
    expect(fields.y).toBeGreaterThanOrEqual(pic.y + pic.height);
    expect(await p.locator(".nb-dlg").evaluate((e) => [e, ...e.querySelectorAll(".nb-body, .nb-foot, .nb-fields, .nb-links")].map((x) => x.scrollWidth - x.clientWidth))).toEqual([0, 0, 0, 0, 0]);
    expect(await faults(p, ".nb-foot button, .nb-head button")).toEqual([]);
    await p.context().close();
  });

  test(`Settings › Usage on a ${width}px phone (${lang}): a quota source keeps its words on one line, clear of the edges`, async ({ page, browser }) => {
    const p = await phone(browser, page, width, lang);
    await p.locator(".menu-b").tap();
    await p.getByTestId("nav-settings").tap();
    await p.getByTestId("settings-nav-usage").tap();
    const buttons = p.locator("[data-testid^='usage-source-row-'] .mseg button");
    await expect(buttons.first()).toBeAttached();
    const words = await buttons.evaluateAll((els) =>
      els.map((e) => {
        const range = document.createRange();
        range.selectNodeContents(e);
        const box = e.getBoundingClientRect();
        const lines = [...range.getClientRects()];
        return { lines: new Set(lines.map((r) => Math.round(r.top))).size, clear: Math.min(...lines.map((r) => Math.min(r.left - box.left, box.right - r.right))) };
      }),
    );
    expect(words.length).toBeGreaterThan(0);
    for (const w of words) {
      expect(w.lines).toBe(1);
      expect(w.clear).toBeGreaterThanOrEqual(9.5);
    }
    await p.context().close();
  });
}

test("a room made elsewhere says so on a phone, however long its name", async ({ page, browser }) => {
  await mock("mock.roomSeed", { room_id: "room-long", name: "Quarterly planning and release coordination", members: ["kami", "friren"], origin: "elsewhere", driver_status: "blocked" });
  const p = await phone(browser, page, 320, "en");
  await p.locator(".menu-b").tap();
  await p.getByTestId("side-room-room-long").tap();
  await expect(p.locator(".rm-top .pg-btn.danger")).toBeVisible();
  expect(await faults(p, ".menu-b, .rm-top button, .rm-top .rm-status, .rm-top .rm-mode-tag")).toEqual([]);
  expect(await p.locator(".rm-ws-tab").evaluateAll((els) => els.map((e) => e.scrollWidth - e.clientWidth))).toEqual([0, 0]);
  const badge = p.getByTestId("room-elsewhere-badge");
  await expect(badge).toBeInViewport({ ratio: 1 });
  expect(await badge.evaluate((e) => e.scrollWidth - e.clientWidth)).toBe(0);
  await p.context().close();
});

test("a finger reaches Save in Room settings on a short phone", async ({ page, browser }) => {
  await mock("mock.roomSeed", { room_id: "room-eng", name: "Engineering", members: ["kami", "friren", "default"], can_edit_members: true });
  await mock("rooms.context", { bot: "kami", room_id: "room-eng", purpose: "", notes: "", routing: "lead", lead_member_id: "kami" });
  const p = await phone(browser, page, 375, "en");
  await p.locator(".menu-b").tap();
  await p.getByTestId("side-room-room-eng").tap();
  await p.setViewportSize({ width: 375, height: 667 });
  await p.getByTestId("room-settings-btn").tap();
  const pop = p.getByTestId("room-settings-pop");
  await expect(p.getByTestId("room-lead-kami")).toBeVisible();
  await expect(pop).toBeInViewport({ ratio: 1 });
  expect(await pop.evaluate((e) => e.scrollWidth - e.clientWidth)).toBe(0);

  const cdp = await p.context().newCDPSession(p);
  const touch = (type: string, y?: number) =>
    cdp.send("Input.dispatchTouchEvent", { type: type as "touchStart", touchPoints: y === undefined ? [] : [{ x: 187, y }] });
  for (let i = 0; i < 3; i++) {
    await touch("touchStart", 500);
    for (let y = 480; y >= 120; y -= 20) await touch("touchMove", y);
    await touch("touchEnd");
  }
  const save = p.getByTestId("room-settings-save");
  await expect(save).toBeInViewport({ ratio: 1 });
  expect(await faults(p, "[data-testid=room-settings-save], [data-testid=room-disband-btn]")).toEqual([]);
  await save.tap();
  await expect(pop).toHaveCount(0);
  await p.context().close();
});
