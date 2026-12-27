import { beforeEach, describe, expect, it, vi } from "vitest";

type Chan = { cb: (v: unknown) => void };
const calls: { cmd: string; args: Record<string, unknown> }[] = [];
let answer: (cmd: string, args: Record<string, unknown>) => unknown;
vi.mock("@tauri-apps/api/core", () => ({
  Channel: class {
    constructor(public cb: (v: unknown) => void) {}
  },
  invoke: async (cmd: string, args: Record<string, unknown> = {}) => {
    calls.push({ cmd, args });
    return answer(cmd, args);
  },
}));

const settle = () => new Promise((r) => setTimeout(r, 0));
const link = async () => import("./appLink");

/** A socket with its handlers set the way the bridge client sets them: after the constructor. */
async function dial() {
  const { AppSocket } = await link();
  const ws = new AppSocket("ws://x");
  const seen: string[] = [];
  ws.onopen = () => seen.push("open");
  ws.onmessage = (m) => seen.push(m.data);
  ws.onclose = () => seen.push("close");
  return { ws, seen };
}
const opened = () => calls.filter((c) => c.cmd === "chat_open");

beforeEach(() => {
  calls.length = 0;
  answer = () => 7;
  vi.resetModules();
  vi.useRealTimers();
});

describe("the app's way to the bridge", () => {
  it("opens, hands over frames in order, also those before the answer, and sends one at a time", async () => {
    let release = () => {};
    answer = (cmd, args) => {
      if (cmd === "chat_open") (args.onFrame as Chan).cb("first");
      if (cmd === "chat_send" && args.frame === "a") return new Promise<void>((r) => (release = r));
      return 7;
    };
    const { ws, seen } = await dial();
    await settle();
    (opened()[0]!.args.onFrame as Chan).cb("second");
    expect(seen).toEqual(["open", "first", "second"]);
    ws.send("a");
    ws.send("b");
    await settle();
    expect(calls.filter((c) => c.cmd === "chat_send").map((c) => c.args)).toEqual([{ id: 7, frame: "a" }]);
    release();
    await settle();
    expect(calls.filter((c) => c.cmd === "chat_send").map((c) => c.args.frame)).toEqual(["a", "b"]);
  });

  it("ends once, whether the computer or the page ends it, and then hands over nothing", async () => {
    const { ws, seen } = await dial();
    await settle();
    const { onClose, onFrame } = opened()[0]!.args as Record<string, Chan>;
    onClose!.cb(null);
    ws.close();
    onFrame!.cb("late");
    expect(seen).toEqual(["open", "close"]);
    expect(ws.readyState).toBe(3);
  });

  it("closes a chat that opens after the page gave up on it", async () => {
    let open = (_: number) => {};
    answer = (cmd) => (cmd === "chat_open" ? new Promise<number>((r) => (open = r)) : null);
    const { ws, seen } = await dial();
    await settle();
    ws.close();
    open(9);
    await settle();
    expect(seen).toEqual(["close"]);
    expect(calls.at(-1)).toEqual({ cmd: "chat_close", args: { id: 9 } });
  });

  it("asks a computer that is asleep again at once, and one that refused the phone only after a minute", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    answer = () => Promise.reject({ kind: "unreachable", message: "no route" });
    for (let i = 0; i < 2; i++) expect((await dial().then(async (d) => (await settle(), d))).seen).toEqual(["close"]);
    expect(opened()).toHaveLength(2);
    answer = () => Promise.reject({ kind: "auth_rejected", message: "refused" });
    for (let i = 0; i < 3; i++) expect((await dial().then(async (d) => (await settle(), d))).seen).toEqual(["close"]);
    expect(opened()).toHaveLength(3);
    vi.setSystemTime(Date.now() + 60_001);
    await dial();
    await settle();
    expect(opened()).toHaveLength(4);
  });

  it("names what to do, and the computer screen only where that is put right there", async () => {
    const { onComputerScreen, problemHelp } = await link();
    const p = (kind: string) => ({ kind, message: "x" });
    expect(problemHelp(p("omher_closed"))).toBe("phone.app.omherClosed");
    expect(problemHelp(p("command_failed"))).toBe("phone.app.failed");
    expect(["auth_rejected", "not_paired", "key_lost", "host_key_mismatch", "not_configured", "not_pinned"].every((k) => onComputerScreen(p(k)))).toBe(true);
    expect(["unreachable", "omher_closed", "omh_old", "app_old", "ssh"].some((k) => onComputerScreen(p(k)))).toBe(false);
  });
});
