import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { setLang } from "../i18n";
import type { SessionRec } from "./agents";

const RAW_TUI_NOISE = [
  "♆ OH-MY-HERMES v5.0.2",
  "│ ● terminal(hostname) │",
  '└ {"output": "raw-pty-secret-dump"}',
  "✳ Deliberating... (55s · esc to interrupt)",
  "❯ Ask Hermes anything ●",
];

const mockState = vi.hoisted(() => ({
  readScreenLines: vi.fn(() => RAW_TUI_NOISE),
  canType: vi.fn(() => true),
  pressKey: vi.fn(() => true),
  send: vi.fn(async () => ({ phase: "done" as const, outcome: "typed" as const })),
  agentState: { state: "working" as const },
  lastOut: 1_800_000_000_000,
}));

vi.mock("./sessions", async (orig) => {
  const real = await orig<typeof import("./sessions")>();
  const state = () => ({
    list: [],
    agents: [
      { id: "omh", label: "Oh My Hermes", path: "/usr/local/bin/omh", mode: "hermes" as const },
      { id: "claude", label: "Claude Code", path: "/usr/local/bin/claude", mode: "chat" as const },
    ],
    unseen: {},
    home: "/home/you",
    recent: [],
  });
  return {
    ...real,
    useSessions: state,
    getSessions: () => ({
      ...real.getSessions(),
      getState: state,
      readScreenLines: mockState.readScreenLines,
      canType: mockState.canType,
      pressKey: mockState.pressKey,
    }),
  };
});

vi.mock("./termShare", () => ({
  getTermShare: () => ({ send: mockState.send }),
  usePendingRequests: () => [],
}));

vi.mock("./TermShareCard", () => ({
  TermShareCards: () => null,
}));

vi.mock("./termAsks", () => ({
  useTermAsks: () => [],
}));

vi.mock("./agentState", () => ({
  useAgentState: () => mockState.agentState,
}));

vi.mock("./termActivity", async (orig) => {
  const real = await orig<typeof import("./termActivity")>();
  return {
    ...real,
    useTermFace: () => ({ act: { lastOut: mockState.lastOut }, now: mockState.lastOut + 100 }),
    flowing: () => true,
  };
});

const { TermChat } = await import("./TermChat");

const REC: SessionRec = {
  id: "s1",
  linkId: "abcdefgh23",
  agent: "omh",
  open: "terminal",
  cwd: "/home/you/work/app",
  startedAt: 1_800_000_000_000,
  status: "running",
  view: "terminal",
  termChat: true,
};

afterEach(() => {
  setLang("en");
  mockState.readScreenLines.mockClear();
});

describe("TermChat 원시 PTY 덤프 폐기 및 정제된 한국어 진행 상태", () => {
  it("xterm에 원시 TUI 기호·JSON·프롬프트가 있어도 채팅 영역에 한 글자도 출력하지 않고 정제된 한국어 진행 상태를 렌더링한다", () => {
    setLang("ko");
    const html = renderToStaticMarkup(<TermChat rec={REC} conv={{ agent: "omh", ref: "omh:abcdefgh23" }} />);

    expect(mockState.readScreenLines).not.toHaveBeenCalled();
    expect(html).not.toContain("OH-MY-HERMES");
    expect(html).not.toContain("♆");
    expect(html).not.toContain("terminal(hostname)");
    expect(html).not.toContain("raw-pty-secret-dump");
    expect(html).not.toContain("Deliberating");
    expect(html).not.toContain("esc to interrupt");
    expect(html).not.toContain("Ask Hermes anything");
    expect(html).not.toContain('data-testid="thinking"');
    expect(html).not.toContain('data-testid="bubble-streaming"');

    expect(html).toContain('data-testid="term-live-activity"');
    expect(html).toContain("답변 생각 중…");
    // one sign of the wait (the live line) and one Stop (the message box's), as a bot's chat has
    expect(html).not.toContain('data-testid="typing"');
    expect(html).toContain('data-testid="stop"');
    expect(html).not.toContain('data-testid="agent-chat-stop"');
  });
});
