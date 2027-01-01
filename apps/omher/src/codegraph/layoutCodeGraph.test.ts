import { describe, expect, it } from "vitest";
import type { CodeGraphEdge, CodeGraphNode, CodeGraphResult } from "../lib/protocol";
import {
  computeImpactCone,
  filterCodeGraphNodes,
  formatAddToChatSnippet,
  formatAskAboutSnippet,
  languageLabel,
  layoutCodeGraph,
  pickInitialNode,
  placeNonOverlappingLabels,
} from "./layoutCodeGraph";

function makeNode(path: string, extra: Partial<CodeGraphNode> = {}): CodeGraphNode {
  return {
    path,
    name: path.split("/").pop() ?? path,
    group: path.includes("/") ? path.split("/").slice(0, 2).join("/") : "/",
    kind: path.endsWith(".ts") ? "typescript" : "python",
    lines: 120,
    imports_count: 0,
    imported_by_count: 0,
    symbol_count: 3,
    symbols: ["alpha", "beta"],
    entrypoint_tags: [],
    is_test: path.startsWith("tests/"),
    changed: false,
    rank: 0.5,
    imports: [],
    imported_by: [],
    affected_tests: [],
    cochange: [],
    ...extra,
  };
}

describe("layoutCodeGraph", () => {
  it("produces deterministic non-NaN coordinates and clusters", () => {
    const nodes = [
      makeNode("src/core/engine.py", { imported_by_count: 10, rank: 1.0 }),
      makeNode("src/core/cache.py", { imports_count: 1, imported_by_count: 2 }),
      makeNode("src/cli/main.py", { imports_count: 2 }),
      makeNode("tests/test_engine.py", { imports_count: 1, is_test: true }),
    ];
    const edges: CodeGraphEdge[] = [
      { source: "src/core/cache.py", target: "src/core/engine.py" },
      { source: "src/cli/main.py", target: "src/core/engine.py" },
      { source: "tests/test_engine.py", target: "src/core/engine.py" },
    ];
    const a = layoutCodeGraph(nodes, edges);
    const b = layoutCodeGraph(nodes, edges);
    expect(a.nodes).toHaveLength(4);
    expect(a.clusters.length).toBe(3);
    expect(a.nodes.map((p) => [p.node.path, p.x, p.y])).toEqual(b.nodes.map((p) => [p.node.path, p.x, p.y]));
    for (const p of a.nodes) {
      expect(Number.isFinite(p.x)).toBe(true);
      expect(Number.isFinite(p.y)).toBe(true);
    }
  });

  it("handles empty graph cleanly", () => {
    const res = layoutCodeGraph([], []);
    expect(res.nodes).toEqual([]);
    expect(res.clusters).toEqual([]);
  });

  it("computes transitive impact cone including tests and co-change partners", () => {
    const nodes = [
      makeNode("src/a.py", {
        changed: true,
        affected_tests: [{ path: "tests/test_a.py", distance: 1 }],
        cochange: [{ path: "src/config.py", count: 4, ratio: 0.8, changed: false }],
      }),
      makeNode("src/b.py"),
      makeNode("src/c.py"),
      makeNode("src/config.py"),
      makeNode("tests/test_a.py", { is_test: true }),
    ];
    const edges: CodeGraphEdge[] = [
      { source: "src/b.py", target: "src/a.py" },
      { source: "src/c.py", target: "src/b.py" },
      { source: "tests/test_a.py", target: "src/a.py" },
    ];
    const cone = computeImpactCone("src/a.py", nodes, edges);
    expect(cone.upstream.has("src/b.py")).toBe(true);
    expect(cone.upstream.has("src/c.py")).toBe(true);
    expect(cone.tests.has("tests/test_a.py")).toBe(true);
    expect(cone.cochange.has("src/config.py")).toBe(true);
  });

  it("filters by changed, tests, search symbol, and formats static-hint draft snippets", () => {
    const core = makeNode("src/core/engine.py", {
      changed: true,
      imports_count: 1,
      imported_by_count: 5,
      imports: ["src/core/cache.py"],
      imported_by: ["src/cli/main.py"],
      symbols: ["build_engine"],
      affected_tests: [{ path: "tests/test_engine.py", distance: 1 }],
      cochange: [{ path: "tests/test_engine.py", count: 3, ratio: 0.75, changed: false }],
    });
    const data: CodeGraphResult = {
      schema_version: "omh_codegraph_view/v1",
      truth_level: "static_analysis_hint",
      repo_root: "/repo",
      generated_at: "2026-12-30T00:00:00Z",
      stats: {
        total_files: 2,
        shown_files: 2,
        python_files: 2,
        typescript_files: 0,
        symbol_count: 5,
        total_edges: 1,
        shown_edges: 1,
        changed_count: 1,
        group_count: 2,
      },
      groups: [],
      nodes: [core, makeNode("tests/test_engine.py", { is_test: true })],
      edges: [{ source: "tests/test_engine.py", target: "src/core/engine.py" }],
      changed_files: ["src/core/engine.py"],
      warnings: [],
      claim_boundary: "Static local analysis is prepared context only.",
    };
    expect(filterCodeGraphNodes(data, { filter: "changed", group: null, query: "", traceCone: null })).toEqual(
      new Set(["src/core/engine.py"]),
    );
    expect(filterCodeGraphNodes(data, { filter: "all", group: null, query: "build_engine", traceCone: null })).toEqual(
      new Set(["src/core/engine.py"]),
    );
    const snippet = formatAddToChatSnippet(core);
    expect(snippet).toContain("static analysis hint");
    expect(snippet).toContain("untouched");
    const ask = formatAskAboutSnippet(core);
    expect(ask).toContain("src/core/engine.py");
    expect(ask).toContain("untouched co-change partner");
  });
});

it("names the language of a file, and never calls an unknown one Python", () => {
  expect(["python", "typescript", "rust", "dart", "csharp", "cpp", "zig"].map(languageLabel)).toEqual(["Python", "TypeScript", "Rust", "Dart", "C#", "C/C++", "zig"]);
});

it("picks the strongest architectural hub on initial load instead of a 1-dependent leaf", () => {
  const leaf = makeNode("src/ui/leaf.ts", { changed: true, imported_by_count: 1, rank: 0.05 });
  const hub = makeNode("src/core/protocol.ts", {
    changed: true,
    imported_by_count: 95,
    rank: 0.92,
    cochange: [{ path: "bridge.py", count: 10, ratio: 0.7, changed: false }],
  });
  expect(pickInitialNode([leaf, hub])).toBe("src/core/protocol.ts");
  expect(pickInitialNode([])).toBeNull();
});

it("culls colliding screen-space labels while keeping the highest-priority anchor", () => {
  const placed = placeNonOverlappingLabels(
    [
      { id: "a", text: "protocol.ts", x: 100, y: 100, width: 80, height: 16, priority: 1000, kind: "selected" },
      { id: "b", text: "overlap.ts", x: 112, y: 102, width: 80, height: 16, priority: 500, kind: "neighbor" },
      { id: "c", text: "clear.ts", x: 260, y: 100, width: 64, height: 16, priority: 400, kind: "hub" },
    ],
    10,
  );
  expect(placed.map((p) => p.id)).toEqual(["a", "c"]);
});
