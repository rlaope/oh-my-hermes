// A subagent row's "Open as chat" reads that subagent's session from the bot the chat is of. The card is told the
// chat's key, and a thread's or a folder chat's key is `fold:<bot>:<session>`: sent to the bridge as the bot it read
// "no bot named fold:default:local-…" where the session should be.
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { initialState, reduce, type Action, type AppState, type SubagentRow } from "../../state/store";
import type { Bot } from "../../lib/protocol";

let current: AppState = initialState();
vi.mock("../../state/store", async (orig) => ({ ...(await orig<typeof import("../../state/store")>()), useStore: () => current }));
const seen: Record<string, unknown>[] = [];
vi.mock("../../harness/AgentChat", () => ({
  AgentChat: (props: Record<string, unknown>) => {
    seen.push(props);
    return null;
  },
}));
const { SubagentChat } = await import("./Subagents");

const T0 = 1_800_000_000_000;
const bot = (name: string, display_name: string): Bot => ({ name, display_name, is_default: name === "default", model: "m", provider: "p", description: "", status: "online", running: false });
const sub = (over: Partial<SubagentRow> = {}): SubagentRow => ({ id: "s1", index: 0, goal: "Create sprites_items.js", state: "running", startedAt: T0, ...over });
const withBots = (...bots: Bot[]): AppState => reduce(initialState(), { type: "bots", bots } as Action);
const open = (chat: string, row = sub()) => {
  seen.length = 0;
  renderToStaticMarkup(<SubagentChat chat={chat} sub={row} />);
  return seen[0];
};

beforeEach(() => {
  current = withBots(bot("default", "Hermes"), bot("kami", "Kami"));
});

describe("a subagent's chat is read from the bot its chat is of", () => {
  it("in a thread or a folder chat, the bot of the `fold:` key, never the key", () => {
    const got = open("fold:default:local-0f0c8d5356df5fc36a010a0c15ac8dc2fe5da874190f1f0b8b83c85b3cd84716");
    expect(got.bot).toBe("default");
    expect(got.botName).toBe("Hermes");
    expect(open("fold:kami:th-1").bot).toBe("kami");
  });

  it("in the bot's main chat, that bot", () => {
    const got = open("kami");
    expect(got.bot).toBe("kami");
    expect(got.botName).toBe("Kami");
  });

  it("an SSH bot's thread is that bot's (its name holds a colon), not a local bot named like its computer", () => {
    current = withBots(bot("mini", "Local Mini"), bot("mini:kami", "Kami on mini"));
    const got = open("fold:mini:kami:th-1");
    expect(got.bot).toBe("mini:kami");
    expect(got.botName).toBe("Kami on mini");
  });

  it("finds the session by the row's dag mark, else by its goal and when it started", () => {
    expect(open("fold:kami:th-1", sub({ dag: { run: "feat", node: "api" } })).target).toEqual({ goal: "[dag:feat/api]" });
    expect(open("fold:kami:th-1", sub({ seconds: 30 })).target).toEqual({ goal: "Create sprites_items.js", since: T0 / 1000 - 30 - 120 });
  });
});
