import { afterEach, expect, it, vi } from "vitest";
import type { OpMap } from "../../lib/protocol";
import type { Chat } from "../../state/store";
import { usePersistentChat } from "./PersistentLine";

type Request = OpMap["chat.persistent"]["params"];
type View = OpMap["chat.persistent"]["result"];
const cleanups = vi.hoisted(() => [] as (() => void)[]);
vi.mock("react", async (original) => ({
  ...(await original<typeof import("react")>()),
  useRef: (current: unknown) => ({ current }),
  useState: (initial: unknown) => [initial, vi.fn()],
  useCallback: (fn: unknown) => fn,
  useEffect: (fn: () => void | (() => void)) => {
    const cleanup = fn();
    if (cleanup) cleanups.push(cleanup);
  },
}));

function mount(request: (p: Request) => Promise<View>, persistent = false) {
  const page = Object.assign(new EventTarget(), { hidden: false });
  vi.stubGlobal("document", page);
  const chat = { sessionId: "s1", persistent } as Chat;
  const { input } = usePersistentChat("kami", chat, false, request);
  const hide = (hidden: boolean) => {
    page.hidden = hidden;
    page.dispatchEvent(new Event("visibilitychange"));
  };
  return { input: input!, hide };
}
function unmount() {
  for (const cleanup of cleanups.splice(0)) cleanup();
}
afterEach(() => {
  unmount();
  vi.unstubAllGlobals();
});

it("idle Bot Chat mounts, sends ordinary text synchronously and leaves without any control op", () => {
  const request = vi.fn(async () => ({ handled: false }));
  const { input, hide } = mount(request);
  expect(input("first question")).toBeUndefined();
  expect(input("Keep going until done")).toBeUndefined();
  expect(input("persistent fix the build")).toBeUndefined();
  expect(input("sent mid-answer")).toBeUndefined();
  hide(true);
  hide(false);
  unmount();
  expect(request).not.toHaveBeenCalled();
});

it("leaving before a start replies cancels the same session without a second send", async () => {
  let reply!: (view: View) => void;
  const pending = new Promise<View>((resolve) => { reply = resolve; });
  const request = vi.fn(async (p: Request) => p.action === "input" ? pending : { handled: false });
  const { input } = mount(request);
  const started = input("/persistent start Verify the build");
  unmount();
  expect(request.mock.calls.map(([p]) => [p.session, p.action])).toEqual([["s1", "input"], ["s1", "leave"]]);
  reply({ handled: false });
  await expect(started).resolves.toBe(true);
});

it("only a chat with an existing record asks for status when opened", () => {
  const request = vi.fn(async (p: Request) => ({ handled: p.action === "status", state: "paused" as const }));
  mount(request, true);
  expect(request).toHaveBeenCalledWith({ bot: "kami", session: "s1", action: "status" });
});

it("a declined legacy control never falls through to a normal skill prompt", async () => {
  const request = vi.fn(async () => ({ handled: false }));
  const { input } = mount(request);
  await expect(input("/ulw-loop Verify the build")).rejects.toThrow();
  unmount();
  expect(request).toHaveBeenCalledTimes(1);
});

it("an older bridge passes through plain language but never forwards an explicit control", async () => {
  const request = vi.fn(async () => { throw { code: "unknown_op", message: "older bridge" }; });
  const { input } = mount(request);
  expect(input("Keep going until done")).toBeUndefined();
  await expect(input("/persistent start Verify the build")).rejects.toThrow("older bridge");
  await expect(input("/ulw-loop Verify the build")).rejects.toThrow("older bridge");
  unmount();
  expect(request).toHaveBeenCalledTimes(2);
});
