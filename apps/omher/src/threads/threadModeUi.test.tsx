import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { initialState, reduce, type Action, type AppState, type ThreadLinkItem } from "../state/store";
import type { Bot, BridgeEvent } from "../lib/protocol";
import { setLang } from "../i18n";
import { threadKey } from "./types";

let current: AppState = initialState();
const setThreadMode = vi.fn();
const openThread = vi.fn();
const peekThread = vi.fn();
const threadSend = vi.fn();

vi.mock("../state/store", async (orig) => ({
  ...(await orig<typeof import("../state/store")>()),
  useStore: () => ({ ...current, setThreadMode, openThread, peekThread, threadSend }),
}));

const { ThreadLinkLine } = await import("../chat/cards/ThreadNotes");
const { BotSections } = await import("../settings/BotSections");

const BOT: Bot = {
  name: "kami",
  display_name: "Kami",
  is_default: false,
  model: "m",
  provider: "p",
  description: "",
  status: "online",
  running: false,
};

const T0 = 1_800_000_000_000;
const ev = (s: AppState, e: BridgeEvent) => reduce(s, { type: "event", ev: e, now: T0 } as Action);

beforeEach(() => {
  setLang("en");
  current = reduce(initialState(), { type: "select", bot: "kami" });
  setThreadMode.mockReset();
  openThread.mockReset();
  peekThread.mockReset();
  threadSend.mockReset();
});

describe("BotSections Thread mode toggle", () => {
  it("renders Thread mode ON by default and shows the off note when turned off", () => {
    const htmlOn = renderToStaticMarkup(<BotSections bot={BOT} />);
    expect(htmlOn).toContain('data-testid="bp-thread-mode"');
    expect(htmlOn).toContain('aria-checked="true"');
    expect(htmlOn).not.toContain('data-testid="bp-threads-off-note"');

    current = reduce(current, { type: "ui.threadMode", bot: "kami", on: false });
    const htmlOff = renderToStaticMarkup(<BotSections bot={BOT} />);
    expect(htmlOff).toContain('data-testid="bp-thread-mode"');
    expect(htmlOff).toContain('aria-checked="false"');
    expect(htmlOff).toContain('data-testid="bp-threads-off-note"');
  });
});

describe("ThreadLinkLine inline answer preview button", () => {
  const linkItem: ThreadLinkItem = { kind: "threadLink", id: "tl-1", bot: "kami", thread: "th-1", title: "Audit", ts: T0 / 1000 };

  it("hides the preview toggle while the thread is still running and shows it once finished", () => {
    let s = reduce(current, {
      type: "threads",
      bot: "kami",
      threads: [{ thread: "th-1", title: "Audit", cwd: "", started_at: 0, running: true, needs: false, message_count: 1, last: 0 }],
    } as Action);
    s = ev(s, { event: "turn.start", bot: "kami", session: "th-1" } as BridgeEvent);
    current = s;
    expect(renderToStaticMarkup(<ThreadLinkLine item={linkItem} />)).not.toContain('data-testid="thread-link-preview-btn"');

    s = ev(s, { event: "message", bot: "kami", session: "th-1", id: "a1", text: "All checks passed." } as BridgeEvent);
    s = ev(s, { event: "turn.end", bot: "kami", session: "th-1", outcome: "done" } as BridgeEvent);
    expect(s.chats[threadKey("kami", "th-1")]?.items.some((i) => i.kind === "assistant")).toBe(true);
    current = s;
    const htmlDone = renderToStaticMarkup(<ThreadLinkLine item={linkItem} />);
    expect(htmlDone).toContain('data-testid="thread-link"');
    expect(htmlDone).toContain('data-testid="thread-link-preview-btn"');
    expect(htmlDone).toContain("Preview answer");
  });

  it("offers Reply only while the thread is still listed", () => {
    current = initialState();
    expect(renderToStaticMarkup(<ThreadLinkLine item={linkItem} />)).not.toContain('data-testid="thread-link-reply-btn"');

    current = reduce(current, {
      type: "threads",
      bot: "kami",
      threads: [{ thread: "th-1", title: "Audit", cwd: "", started_at: 0, running: false, needs: false, message_count: 1, last: 0 }],
    } as Action);
    const html = renderToStaticMarkup(<ThreadLinkLine item={linkItem} />);
    expect(html).toContain('data-testid="thread-link-reply-btn"');
    expect(html).toContain('aria-expanded="false"');
    expect(html).toContain("Reply");
  });
});
