import { afterEach, expect, it, vi } from "vitest";
import { mountNativeWeb } from "./nativeWeb";

const invoke = vi.hoisted(() => vi.fn());
const listen = vi.hoisted(() => vi.fn());
vi.mock("@tauri-apps/api/event", () => ({ listen }));
vi.mock("@tauri-apps/api/core", () => ({ invoke }));

afterEach(() => {
  vi.unstubAllGlobals();
  invoke.mockReset();
  listen.mockReset();
});

function setup() {
  const doc = Object.assign(new EventTarget(), { hidden: false, body: {}, elementFromPoint: () => host, querySelector: () => null, querySelectorAll: () => [] as HTMLElement[] });
  const host = {
    closest: () => null, contains: () => true, isConnected: true,
    getBoundingClientRect: () => ({ left: 400, top: 40, right: 910, bottom: 620 }),
  } as unknown as HTMLElement;
  class Observer { observe() {} disconnect() {} }
  vi.stubGlobal("document", doc);
  vi.stubGlobal("window", Object.assign(new EventTarget(), { innerWidth: 900, innerHeight: 600, devicePixelRatio: 2 }));
  vi.stubGlobal("ResizeObserver", Observer);
  vi.stubGlobal("MutationObserver", Observer);
  vi.stubGlobal("requestAnimationFrame", (fn: () => void) => setTimeout(fn, 0));
  vi.stubGlobal("cancelAnimationFrame", clearTimeout);
  return { host, doc };
}

it("sizes in physical pixels and hides without reloading when the window returns", async () => {
  const { host, doc } = setup();
  const error = vi.fn();
  const close = mountNativeWeb(host, "https://example.org/", error);
  await vi.waitFor(() => expect(invoke).toHaveBeenCalledTimes(1));
  expect(invoke.mock.calls[0][1]).toMatchObject({
    url: "https://example.org/", visible: true, bounds: { x: 800, y: 80, width: 1000, height: 1120, viewportHeight: 1200 },
  });
  for (const hidden of [true, false]) {
    doc.hidden = hidden;
    doc.dispatchEvent(new Event("visibilitychange"));
    await vi.waitFor(() => expect(invoke).toHaveBeenCalledTimes(hidden ? 2 : 3));
    expect(invoke.mock.lastCall?.[1]).toMatchObject({ url: null, visible: !hidden });
  }
  close();
  await vi.waitFor(() => expect(invoke.mock.lastCall?.[1].bounds).toBeNull());
  expect(error).not.toHaveBeenCalled();
});

it("closes a pending guest before creating its replacement", async () => {
  const { host } = setup();
  let release!: () => void;
  invoke.mockReturnValueOnce(new Promise<void>((resolve) => { release = resolve; }));
  const close = mountNativeWeb(host, "https://example.org/first", vi.fn());
  await vi.waitFor(() => expect(invoke).toHaveBeenCalledTimes(1));
  close();
  const stop = mountNativeWeb(host, "https://example.org/second", vi.fn());
  release();
  await vi.waitFor(() => expect(invoke).toHaveBeenCalledTimes(3));
  const [a, b, c] = invoke.mock.calls.map((call) => call[1]);
  expect(b).toMatchObject({ id: a.id, bounds: null });
  expect(c.id).not.toBe(a.id);
  expect(c.url).toBe("https://example.org/second");
  stop();
  await vi.waitFor(() => expect(invoke).toHaveBeenCalledTimes(4));
});

it("reports a failed mount once and disconnects the preview observers", async () => {
  const { host, doc } = setup();
  invoke.mockRejectedValueOnce(new Error("Unsupported site"));
  const error = vi.fn();
  const stop = mountNativeWeb(host, "https://blocked.local/", error);
  await vi.waitFor(() => expect(error).toHaveBeenCalledTimes(1));
  doc.hidden = true;
  doc.dispatchEvent(new Event("visibilitychange"));
  stop();
  expect(invoke).toHaveBeenCalledTimes(1);
});

it("routes only valid navigation for the active guest to the main panel and unsubscribes on close", async () => {
  const { host } = setup();
  const navigate = vi.fn();
  const unlisten = vi.fn();
  listen.mockResolvedValue(unlisten);
  const close = mountNativeWeb(host, "https://example.org/", vi.fn(), navigate);
  await vi.waitFor(() => expect(invoke).toHaveBeenCalledTimes(1));
  expect(listen).toHaveBeenCalledWith("site-preview-navigation", expect.any(Function), { target: { kind: "Webview", label: "main" } });
  expect(listen.mock.invocationCallOrder[0]).toBeLessThan(invoke.mock.invocationCallOrder[0]);
  const id = invoke.mock.calls[0][1].id;
  const send = (url: string, guest = id) => listen.mock.calls[0][1]({ payload: { id: guest, url } });
  send("https://stale.example.org/", "old");
  send("file:///tmp/ignored");
  send("tauri://localhost/");
  send("https://user@blocked.example.org");
  send("malformed");
  send("https://redirect.example.org/page?one=2#here");
  expect(navigate).toHaveBeenCalledWith("https://redirect.example.org/page?one=2#here");
  close();
  send("https://example.org/late");
  expect(navigate).toHaveBeenCalledTimes(1);
  // Removing the listener precedes the async close. Finish this guest before the next test resets the spy.
  await vi.waitFor(() => expect(invoke).toHaveBeenCalledWith("web_preview", { id, url: null, visible: false, bounds: null }));
  expect(unlisten).toHaveBeenCalledTimes(1);
});

it("unsubscribes if disposed while the listener is registering", async () => {
  const { host } = setup();
  const unlisten = vi.fn();
  let finish!: () => void;
  listen.mockReturnValueOnce(new Promise((resolve) => { finish = () => resolve(unlisten); }));
  const close = mountNativeWeb(host, "https://example.org/", vi.fn(), vi.fn());
  await vi.waitFor(() => expect(listen).toHaveBeenCalledTimes(1));
  close();
  finish();
  await vi.waitFor(() => expect(unlisten).toHaveBeenCalledTimes(1));
  expect(invoke).not.toHaveBeenCalled();
});

it("hides for a small overlapping menu and resumes the same page when it leaves", async () => {
  const { host, doc } = setup();
  let x = 350;
  doc.querySelectorAll = () => [{
    contains: () => false,
    getBoundingClientRect: () => ({ left: x, right: x + 40, width: 40, top: 97, bottom: 121, height: 24 }),
  } as unknown as HTMLElement];
  host.contains = (node) => node === host;
  const close = mountNativeWeb(host, "https://example.org/", vi.fn());
  await vi.waitFor(() => expect(invoke).toHaveBeenCalledTimes(1));
  const { id } = invoke.mock.calls[0][1];
  for (const next of [477, 350]) {
    x = next;
    doc.dispatchEvent(new Event("transitionend"));
    await vi.waitFor(() => expect(invoke.mock.lastCall?.[1]).toMatchObject({ id, visible: x === 350, url: null }));
  }
  close();
  await vi.waitFor(() => expect(invoke.mock.lastCall?.[1].bounds).toBeNull());
});
