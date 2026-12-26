// The page a phone gets (vite.phone.config.ts), built here and read back: which modules are in it, and that nothing of a
// terminal is (docs/OMHER-BOUNDARY.md rule 113).
import path from "node:path";
import { fileURLToPath } from "node:url";
import { build } from "vite";
import { beforeAll, describe, expect, it } from "vitest";

const APP = path.join(path.dirname(fileURLToPath(import.meta.url)), "..");
let chunks = [];
beforeAll(async () => {
  const out = await build({ root: APP, configFile: path.join(APP, "vite.phone.config.ts"), logLevel: "silent", build: { write: false } });
  chunks = (Array.isArray(out) ? out[0] : out).output.filter((x) => x.type === "chunk");
}, 120_000);
const modules = () => chunks.flatMap((c) => Object.entries(c.modules)).filter(([, m]) => m.renderedLength > 0)
  .map(([id]) => path.relative(APP, id.replace(/^\0/, "").split("?")[0]).split(path.sep).join("/"));

describe("the phone page's build", () => {
  it("has the bot chat and no terminal, coding-agent or side-panel module in any chunk", () => {
    const all = modules();
    expect(all).toContain("src/phone/PhoneApp.tsx");
    expect(all).toContain("src/chat/parts/Timeline.tsx");
    expect(all.filter((m) => /@xterm|^src\/(?:main|terminal\/|app\/App|preview\/PreviewPane|settings\/(?:agents|providers|terminal)|layout\/|sidebar\/Sidebar\.|spaces\/MoveTo|files\/)/.test(m))).toEqual([]);
    // what is left of src/sessions are the few plain helpers the store and the message text use
    expect(all.filter((m) => m.startsWith("src/sessions/")).sort()).toEqual([
      "AgentMark.tsx", "agents.ts", "convMove.ts", "custom.ts", "editOverlap.ts", "entry.ts", "fgResume.ts", "mockAcpAgents.json",
      "rterm.ts", "term/settings.ts", "termAsks.ts", "termConv.ts", "termLink.ts",
    ].map((m) => `src/sessions/${m}`));
  });

  it("names no command that starts, reads or types into a terminal", () => {
    const code = chunks.map((c) => c.code).join("\n");
    for (const cmd of ["shell_start", "session_start", "session_write", "session_attach", "chat_start", "rterm_start", "account_login_start", "worktree_create", "set_agent_cli_enabled", "peers_list", "peers_watch"])
      expect(code.includes(`"${cmd}"`) || code.includes(`\`${cmd}\``), cmd).toBe(false);
  });
});
