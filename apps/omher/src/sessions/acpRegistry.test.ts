// The ACP registry browser's model (BOUNDARY rule 94): row state, search, the install line and the Add agent form a
// registry agent fills. The fixture is the bridge's own projection of the real registry (e2e/fixtures).
import { describe, expect, it } from "vitest";
import agents from "../../e2e/fixtures/acp-registry.json";
import type { AcpRegistryAgent } from "../lib/protocol";
import { formOf, handRegistry, launchOf, packageProgram, platformOf, REGISTRY_BUILTIN, registryRows, searchRegistry, takeRegistry } from "./acpRegistry";
import { mockCheck } from "./custom";

const REG = agents as AcpRegistryAgent[];
const byId = (id: string) => REG.find((a) => a.id === id)!;

describe("acp registry rows", () => {
  it("marks agents omher offers as built-in, never drawing their registry icon", () => {
    const rows = registryRows(REG, [], {}, "darwin");
    const builtin = rows.filter((r) => r.state === "builtin").map((r) => [r.agent.id, r.builtin]);
    expect(builtin).toEqual([
      ["claude-acp", "claude"],
      ["cline", "cline"],
      ["codex-acp", "codex"],
      ["gemini", "gemini"],
      ["github-copilot-cli", "copilot"],
      ["kimi-code", "kimi"],
      ["opencode", "opencode"],
      ["qwen-code", "qwen"],
    ]);
    for (const r of rows) if (r.state !== "builtin") expect(r.builtin).toBeNull();
    // every built-in target is an agent omher offers today
    expect(new Set(Object.values(REGISTRY_BUILTIN))).toEqual(new Set(["claude", "codex", "gemini", "qwen", "kimi", "copilot", "cline", "agy", "opencode", "pi"]));
  });

  it("says installed when the program is on the search path, added when the person already added it", () => {
    const rows = registryRows(REG, ["vtcode"], { goose: true, auggie: false }, "darwin");
    const state = (id: string) => rows.find((r) => r.agent.id === id)!.state;
    expect(state("goose")).toBe("installed");
    expect(state("vtcode")).toBe("added");
    expect(state("auggie")).toBe("available");
    expect(state("gemini")).toBe("builtin");
    // the shell refuses Kilo Code as a person's own agent: no Add, whatever is installed
    expect(registryRows(REG, [], { kilo: true }, "darwin").find((r) => r.agent.id === "kilo")!.state).toBe("refused");
  });

  it("takes the platform's binary program, else the package's command, with the registry's ACP arguments", () => {
    expect(launchOf(byId("goose"), "darwin")).toMatchObject({ program: "goose", args: ["acp"], install: "" });
    expect(launchOf(byId("goose"), "darwin")!.archive).toMatch(/^https:\/\//);
    expect(launchOf(byId("auggie"), "linux")).toEqual({ program: "auggie", args: ["--acp"], install: `npm install -g ${byId("auggie").distribution.npx!.package}`, archive: "" });
    expect(launchOf(byId("fast-agent"), "darwin")).toMatchObject({ program: "fast-agent-acp", install: `uv tool install ${byId("fast-agent").distribution.uvx!.package}` });
    expect(packageProgram("@scope/name@1.2.3")).toBe("name");
    expect(packageProgram("name==0.1")).toBe("name");
    expect(launchOf({ ...byId("goose"), distribution: {} })).toBeNull();
    expect(platformOf("Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0)")).toBe("darwin");
    expect(platformOf("Mozilla/5.0 (Windows NT 10.0; Win64; x64)")).toBe("windows");
    expect(platformOf("Mozilla/5.0 (X11; Linux x86_64)")).toBe("linux");
  });
});

describe("acp registry search", () => {
  const rows = registryRows(REG, [], {}, "darwin");
  it("matches name, id and description, every word, case-insensitive", () => {
    expect(searchRegistry(rows, "GOOSE").map((r) => r.agent.id)).toEqual(["goose"]);
    expect(searchRegistry(rows, "factory").map((r) => r.agent.id)).toContain("factory-droid");
    expect(searchRegistry(rows, "zzz-nothing")).toEqual([]);
    expect(searchRegistry(rows, "  ")).toHaveLength(REG.length);
    const two = searchRegistry(rows, "code agent");
    for (const r of two) expect(`${r.agent.name} ${r.agent.id} ${r.agent.description}`.toLowerCase()).toMatch(/code[\s\S]*|agent/);
  });
  it("puts names that start with the query first, else keeps the registry's order", () => {
    const got = searchRegistry(rows, "co").map((r) => r.agent.id);
    const heads = got.filter((id) => { const a = byId(id); return a.name.toLowerCase().startsWith("co") || id.startsWith("co"); });
    expect(got.slice(0, heads.length)).toEqual(heads);
  });
});

describe("adding a registry agent", () => {
  it("fills the Add agent form with a name, program, args and install line the shell's check accepts", () => {
    const rows = registryRows(REG, [], {}, "darwin");
    for (const r of rows) {
      const f = formOf(r);
      if (r.state === "builtin" || r.state === "refused") {
        expect(f, r.agent.id).toBeNull();
        continue;
      }
      expect(f, r.agent.id).not.toBeNull();
      const entry = { id: "x-agent", label: f!.label, program: f!.program, args: f!.args.split(" ").filter(Boolean), install: f!.install };
      expect(mockCheck(entry, () => false), r.agent.id).toBeNull();
    }
  });

  it("hands a launcher pick to Settings › Agents once", () => {
    handRegistry({ query: "goose" });
    expect(takeRegistry()).toEqual({ query: "goose" });
    expect(takeRegistry()).toBeNull();
  });
});
