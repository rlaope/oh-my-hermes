// ⌘T in a bot's thread: the new Shell starts in the thread's folder, and only when that folder is on this computer. A
// thread of a bot on another computer runs in a folder over there (BOUNDARY rule 31), so its path starts no shell here.
import { beforeEach, expect, it, vi } from "vitest";
import { initialState, reduce, type AppState } from "../state/store";
import type { Bot } from "../lib/protocol";
import type { ThreadRow } from "../threads/types";
import { spawnNewShell } from "./shortcuts";

const held = vi.hoisted(() => ({ state: null as unknown, startTerminal: vi.fn() }));
vi.mock("../state/store", async (load) => ({ ...(await load<typeof import("../state/store")>()), getStore: () => ({ getState: () => held.state }) }));
vi.mock("../sessions/sessions", async (load) => ({
  ...(await load<typeof import("../sessions/sessions")>()),
  getSessions: () => ({ getState: () => ({ list: [], agents: [] }), startTerminal: held.startTerminal }),
}));

const KAMI: Bot = { name: "kami", display_name: "Kami", is_default: true, model: "m", provider: "p", description: "", status: "online", running: false };
const MINI: Bot = { ...KAMI, name: "mac:mini", is_default: false, host: { kind: "ssh", peer: "mac", label: "Mac mini", host: "demo@host.example" } };
const row: ThreadRow = { thread: "t1", title: "x", cwd: "/work/app", started_at: 1, running: false, needs: false, message_count: 0 };

beforeEach(() => held.startTerminal.mockClear());

it("starts in the open thread's folder of a bot here, never in one on another computer", () => {
  const listed: AppState = { ...reduce(initialState(), { type: "bots", bots: [KAMI, MINI] }), threads: { kami: [row], "mac:mini": [row] } };
  for (const [bot, folder] of [["kami", "/work/app"], ["mac:mini", undefined]] as const) {
    held.state = reduce(listed, { type: "ui.thread", bot, thread: "t1" });
    spawnNewShell();
    expect(held.startTerminal).toHaveBeenLastCalledWith("shell", folder);
  }
  expect(held.startTerminal).toHaveBeenCalledTimes(2);
});
