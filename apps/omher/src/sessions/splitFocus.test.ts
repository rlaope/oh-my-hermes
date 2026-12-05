import { beforeEach, describe, expect, it, vi } from "vitest";
import { initialState, reduce, type AppState } from "../state/store";

let state: AppState = initialState();
const openSession = vi.fn((id: string) => {
  state = reduce(state, { type: "ui.session", id });
});

vi.mock("../state/store", async (orig) => ({
  ...(await orig<typeof import("../state/store")>()),
  getStore: () => ({
    getState: () => state,
    getSnapshot: () => state,
    actions: { openSession },
  }),
}));

const { dropPane, focusSplitPane, leaveSplit, resetSplit, setSplit } = await import("./SplitView").then(async (sv) => {
  const st = await import("./splitState");
  return { ...sv, setSplit: st.setSplit };
});

describe("focusSplitPane / split actions when a thread is focused", () => {
  beforeEach(() => {
    state = initialState();
    openSession.mockClear();
    resetSplit();
    vi.stubGlobal("requestAnimationFrame", () => 0);
  });

  it("switches immediately back to the terminal when clicking the previously open split pane from a focused thread", () => {
    // 1. User was viewing split terminal `t-1`
    state = reduce(state, { type: "ui.session", id: "t-1" });
    expect(state.ui.view).toBe("session");
    expect(state.ui.session).toBe("t-1");

    // 2. User clicks a bot thread: view becomes "chat", ui.session intentionally stays "t-1"
    state = reduce(state, { type: "ui.thread", bot: "kami", thread: "th-1" });
    expect(state.ui.view).toBe("chat");
    expect(state.ui.thread).toBe("th-1");
    expect(state.ui.session).toBe("t-1");

    // 3. User clicks split terminal `t-1`: must switch immediately back to view === "session"
    focusSplitPane("t-1");
    expect(openSession).toHaveBeenCalledTimes(1);
    expect(openSession).toHaveBeenCalledWith("t-1");
    expect(state.ui.view).toBe("session");
    expect(state.ui.session).toBe("t-1");
  });

  it("does not yank the user out of a focused thread when rearranging or leaving a split card", () => {
    state = reduce(state, { type: "ui.session", id: "s1" });
    state = reduce(state, { type: "ui.thread", bot: "kami", thread: "th-1" });
    setSplit({
      groups: [
        {
          layout: { dir: "row", ratio: 0.5, a: { pane: 1 }, b: { pane: 2 } },
        },
      ],
    });

    const box = { left: 0, top: 0, width: 100, height: 60 };
    dropPane("s2", { at: "s1", side: "left", box: box as DOMRect, card: { shade: box, view: null }, edge: false });
    expect(openSession).not.toHaveBeenCalled();
    expect(state.ui.view).toBe("chat");

    leaveSplit("s1");
    expect(openSession).not.toHaveBeenCalled();
    expect(state.ui.view).toBe("chat");
  });
});
