import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { agentLabel, registerAcp, termDisplayTitle, termOfficialName } from "../sessions/agents";
import { MockHost } from "../sessions/host";
import { RTERM } from "../sessions/rterm";
import { AgentsCatalog } from "../settings/AgentsCatalog";
import { AgentChatTimeline } from "./AgentChat";

vi.mock("../app/narrow", async (original) => ({
  ...await original<typeof import("../app/narrow")>(),
  useNarrow: () => true,
}));

afterEach(() => registerAcp([]));

describe("phone agent names", () => {
  it.each([
    ["claude", "Claude Code", "Claude Code"],
    ["codex", "Codex CLI", "Codex"],
    ["agy", "Antigravity CLI", "Antigravity"],
    ["omh", "Oh My Hermes", "oh-my-hermes"],
    ["omo", "OmO", "OmO"],
    ["pi", "Pi", "pi"],
    ["omp", "omp", "oh-my-pi"],
  ])("labels %s consistently without changing its desktop name", async (id, phone, desktop) => {
    const agents = await new MockHost({}).agents();
    registerAcp(agents);
    expect(agentLabel(id, agents, true)).toBe(phone);
    expect(termOfficialName({ agent: id }, agents)).toBe(phone);
    expect(agentLabel(id, agents)).toBe(desktop);
  });

  it("distinguishes local Hermes alone from a remote omh launch", async () => {
    const agents = await new MockHost({ __omherMockNoOmh: true }).agents();
    expect(agentLabel("omh", agents, true)).toBe("Hermes Agent");
    expect(termOfficialName({ agent: "omh" }, agents)).toBe("Hermes Agent");
    expect(termOfficialName({ agent: RTERM, on: "work", remoteAgent: "omh" }, agents)).toBe("Oh My Hermes");
  });

  it("keeps a custom name even when its ID is a known alias", async () => {
    const agents = await new MockHost({
      __omherCustomFile: [{ id: "codex-cli", label: "My tools", program: "my-tools", args: ["acp"], install: "" }],
    }).agents();
    registerAcp(agents);
    expect(agentLabel("codex-cli", agents, true)).toBe("My tools");
    expect(termOfficialName({ agent: "codex-cli" }, agents)).toBe("My tools");
  });

  it("only replaces the fallback, not a saved title that looks like an old name", () => {
    const rec = { agent: "shell", fgAgent: "/bin/agy", cwd: "/work" };
    expect(termDisplayTitle(rec, null, "", true).title).toBe("Antigravity CLI");
    expect(termDisplayTitle({ ...rec, title: "oh-my-pi" }, null, "", true)).toMatchObject({ title: "oh-my-pi", source: "person" });
    expect(termOfficialName({ agent: "shell" }, null)).toBeNull();
    expect(termOfficialName({ agent: "shell", fgAgent: "my-tool" }, null)).toBe("my-tool");
  });

  it("keeps the catalog program separate from its phone label", () => {
    const html = renderToStaticMarkup(<AgentsCatalog hostAgents={null} />);
    expect(html).toContain('<b>Codex CLI</b><span class="agc-prog">codex</span>');
  });

  it.each([
    ["hermes", "omh", undefined, "Oh My Hermes"],
    ["hermes", "", undefined, "Hermes Agent"],
    ["oh-my-pi", "omp", undefined, "omp"],
    ["agy", "agy", undefined, "Antigravity CLI"],
    ["omh", "omh", "Hermes Agent", "Hermes Agent"],
    ["codex", "codex-cli", "My tools", "My tools"],
  ] as const)("renders the assistant byline for kind %s and executor %s", (kind, executor, agentName, expected) => {
    const html = renderToStaticMarkup(
      <AgentChatTimeline
        s={{ kind, prompt: "", answer: "", items: [{ type: "assistant", text: "Done" }], steps: [], children: [] }}
        bot="session"
        parentName="My project"
        parentFacts={null}
        childFacts={{ kind, executor }}
        agentName={agentName}
        plainUser
        busy={false}
        pendingUser={null}
        onChild={() => {}}
      />,
    );
    expect(html).toContain(`data-testid="msg-author">${expected}</span>`);
  });
});
