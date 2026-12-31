// Pure deterministic layout, filtering, impact-cone traversal, and draft formatting for the omher Code Graph.
// Zero external dependencies; every coordinate and ordering is reproducible from the static graph payload.
import type { CodeGraphEdge, CodeGraphNode, CodeGraphResult } from "../lib/protocol";

const LANGUAGE_LABELS: Record<string, string> = {
  python: "Python", typescript: "TypeScript", javascript: "JavaScript", rust: "Rust", go: "Go", dart: "Dart",
  csharp: "C#", cpp: "C/C++",
};

/** A language this omher does not know yet keeps the name the scanner gave it. */
export function languageLabel(kind: string): string {
  return LANGUAGE_LABELS[kind] ?? kind;
}

export type CodeGraphFilter = "all" | "changed" | "tests";

export interface PositionedNode {
  node: CodeGraphNode;
  x: number;
  y: number;
  r: number;
  groupIndex: number;
}

export interface ClusterRegion {
  name: string;
  groupIndex: number;
  x: number;
  y: number;
  r: number;
  count: number;
}

export interface CodeGraphLayout {
  nodes: PositionedNode[];
  byPath: Map<string, PositionedNode>;
  clusters: ClusterRegion[];
  bounds: { minX: number; minY: number; maxX: number; maxY: number; width: number; height: number };
}

export interface ImpactCone {
  target: string;
  upstream: Set<string>;
  downstream: Set<string>;
  tests: Set<string>;
  cochange: Set<string>;
  all: Set<string>;
}

const GOLDEN_ANGLE = Math.PI * (3 - Math.sqrt(5));

/** Deterministic radius in canvas coordinates based on incoming dependents and PageRank. */
export function nodeRadius(node: CodeGraphNode): number {
  const deg = Math.log2(1 + node.imported_by_count * 1.6 + node.imports_count * 0.4);
  const base = 5.5 + Math.min(11, deg * 2.15 + node.rank * 3.5);
  return Number((node.changed ? base + 1.4 : base).toFixed(2));
}

/** Deterministic clustered layout: package clusters arranged on a compact golden spiral,
 *  highest-importance hubs placed near each cluster center, followed by bounded overlap-safe relaxation. */
export function layoutCodeGraph(nodes: readonly CodeGraphNode[], edges: readonly CodeGraphEdge[]): CodeGraphLayout {
  if (nodes.length === 0) {
    return {
      nodes: [],
      byPath: new Map(),
      clusters: [],
      bounds: { minX: -200, minY: -150, maxX: 200, maxY: 150, width: 400, height: 300 },
    };
  }

  // Group nodes deterministically
  const grouped = new Map<string, CodeGraphNode[]>();
  for (const node of nodes) {
    const list = grouped.get(node.group);
    if (list) list.push(node);
    else grouped.set(node.group, [node]);
  }
  const groupNames = [...grouped.keys()].sort((a, b) => {
    const diff = (grouped.get(b)?.length ?? 0) - (grouped.get(a)?.length ?? 0);
    return diff !== 0 ? diff : a.localeCompare(b);
  });

  // Compute cluster radii
  const clusterMeta = groupNames.map((name, idx) => {
    const list = grouped.get(name)!;
    list.sort((a, b) => {
      if (b.imported_by_count !== a.imported_by_count) return b.imported_by_count - a.imported_by_count;
      if (b.rank !== a.rank) return b.rank - a.rank;
      return a.path.localeCompare(b.path);
    });
    const r = Math.max(46, Math.sqrt(list.length) * 32 + 28);
    return { name, idx, list, r, x: 0, y: 0 };
  });

  // Place clusters on a non-overlapping golden spiral (largest cluster at center)
  for (let i = 1; i < clusterMeta.length; i++) {
    const cur = clusterMeta[i];
    const angle = i * GOLDEN_ANGLE;
    let dist = clusterMeta[0].r + cur.r + 36;
    for (let attempt = 0; attempt < 120; attempt++) {
      const cx = Math.cos(angle) * dist;
      const cy = Math.sin(angle) * dist * 0.84;
      let collides = false;
      for (let j = 0; j < i; j++) {
        const other = clusterMeta[j];
        const minDist = cur.r + other.r + 30;
        const dx = cx - other.x;
        const dy = cy - other.y;
        if (dx * dx + dy * dy < minDist * minDist) {
          collides = true;
          break;
        }
      }
      if (!collides) {
        cur.x = cx;
        cur.y = cy;
        break;
      }
      dist += 18;
    }
  }

  // Place nodes inside each cluster on concentric golden-angle rings
  const positioned: PositionedNode[] = [];
  const byPath = new Map<string, PositionedNode>();
  const clusterCenter = new Map<string, { x: number; y: number; r: number }>();

  for (const cm of clusterMeta) {
    clusterCenter.set(cm.name, { x: cm.x, y: cm.y, r: cm.r });
    const count = cm.list.length;
    for (let i = 0; i < count; i++) {
      const node = cm.list[i];
      const r = nodeRadius(node);
      let x = cm.x;
      let y = cm.y;
      if (i > 0) {
        const frac = Math.sqrt(i / Math.max(1, count));
        const ring = frac * Math.max(24, cm.r - 18);
        const theta = i * GOLDEN_ANGLE + cm.idx * 0.7;
        x = cm.x + Math.cos(theta) * ring;
        y = cm.y + Math.sin(theta) * ring;
      }
      const p: PositionedNode = { node, x, y, r, groupIndex: cm.idx };
      positioned.push(p);
      byPath.set(node.path, p);
    }
  }

  // Bounded deterministic relaxation: gentle edge attraction + local repulsion + cluster gravity
  const activeEdges: Array<[PositionedNode, PositionedNode]> = [];
  for (const e of edges) {
    const a = byPath.get(e.source);
    const b = byPath.get(e.target);
    if (a && b && a !== b) activeEdges.push([a, b]);
  }

  const ITERS = positioned.length <= 220 ? 18 : 10;
  for (let step = 0; step < ITERS; step++) {
    const cool = 1 - step / (ITERS + 2);
    // Gentle attraction along edges
    for (const [a, b] of activeEdges) {
      const dx = b.x - a.x;
      const dy = b.y - a.y;
      const d = Math.hypot(dx, dy) || 1;
      const sameGroup = a.node.group === b.node.group;
      const ideal = sameGroup ? 42 : 120;
      const pull = (d - ideal) * (sameGroup ? 0.015 : 0.004) * cool;
      const ux = (dx / d) * pull;
      const uy = (dy / d) * pull;
      a.x += ux;
      a.y += uy;
      b.x -= ux;
      b.y -= uy;
    }
    // Keep nodes cleanly separated (within same group + nearby pairs)
    for (let i = 0; i < positioned.length; i++) {
      const a = positioned[i];
      for (let j = i + 1; j < positioned.length; j++) {
        const b = positioned[j];
        const dx = b.x - a.x;
        const dy = b.y - a.y;
        const minD = a.r + b.r + 16;
        if (Math.abs(dx) >= minD || Math.abs(dy) >= minD) continue;
        const d = Math.hypot(dx, dy) || 0.5;
        if (d < minD) {
          const push = ((minD - d) * 0.45) * cool;
          const ux = (dx / d) * push;
          const uy = (dy / d) * push;
          a.x -= ux;
          a.y -= uy;
          b.x += ux;
          b.y += uy;
        }
      }
      // Pull back inside own cluster boundary
      const home = clusterCenter.get(a.node.group);
      if (home) {
        const dx = a.x - home.x;
        const dy = a.y - home.y;
        const d = Math.hypot(dx, dy);
        const limit = Math.max(18, home.r - a.r - 6);
        if (d > limit && d > 0) {
          const pull = (d - limit) * 0.45;
          a.x -= (dx / d) * pull;
          a.y -= (dy / d) * pull;
        }
      }
    }
  }

  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  const clusters: ClusterRegion[] = clusterMeta.map((cm) => {
    let maxDist = 34;
    for (const n of cm.list) {
      const p = byPath.get(n.path);
      if (!p) continue;
      const d = Math.hypot(p.x - cm.x, p.y - cm.y) + p.r + 14;
      if (d > maxDist) maxDist = d;
    }
    minX = Math.min(minX, cm.x - maxDist);
    minY = Math.min(minY, cm.y - maxDist - 22);
    maxX = Math.max(maxX, cm.x + maxDist);
    maxY = Math.max(maxY, cm.y + maxDist);
    return { name: cm.name, groupIndex: cm.idx, x: cm.x, y: cm.y, r: maxDist, count: cm.list.length };
  });

  if (!Number.isFinite(minX)) {
    minX = -200;
    minY = -150;
    maxX = 200;
    maxY = 150;
  }
  const pad = 48;
  minX -= pad;
  minY -= pad;
  maxX += pad;
  maxY += pad;

  return {
    nodes: positioned,
    byPath,
    clusters,
    bounds: { minX, minY, maxX, maxY, width: Math.max(100, maxX - minX), height: Math.max(100, maxY - minY) },
  };
}

/** Transitive reverse-import closure + direct imports + affected tests + git co-change partners for one node. */
export function computeImpactCone(
  targetPath: string,
  nodes: readonly CodeGraphNode[],
  edges: readonly CodeGraphEdge[],
): ImpactCone {
  const byPath = new Map(nodes.map((n) => [n.path, n]));
  const reverse = new Map<string, string[]>();
  const forward = new Map<string, string[]>();
  for (const e of edges) {
    const rev = reverse.get(e.target);
    if (rev) rev.push(e.source);
    else reverse.set(e.target, [e.source]);
    const fwd = forward.get(e.source);
    if (fwd) fwd.push(e.target);
    else forward.set(e.source, [e.target]);
  }

  const upstream = new Set<string>();
  const queue: Array<[string, number]> = [[targetPath, 0]];
  const seen = new Set<string>([targetPath]);
  while (queue.length > 0) {
    const [cur, depth] = queue.shift()!;
    if (depth >= 4) continue;
    for (const parent of reverse.get(cur) ?? []) {
      if (seen.has(parent)) continue;
      seen.add(parent);
      upstream.add(parent);
      queue.push([parent, depth + 1]);
    }
  }

  const downstream = new Set<string>(forward.get(targetPath) ?? []);
  const targetNode = byPath.get(targetPath);
  const tests = new Set<string>((targetNode?.affected_tests ?? []).map((item) => item.path));
  const cochange = new Set<string>((targetNode?.cochange ?? []).map((item) => item.path));
  const all = new Set<string>([targetPath, ...upstream, ...downstream, ...tests, ...cochange]);

  return { target: targetPath, upstream, downstream, tests, cochange, all };
}

export function filterCodeGraphNodes(
  data: CodeGraphResult,
  opts: { filter: CodeGraphFilter; group: string | null; query: string; traceCone: ImpactCone | null },
): Set<string> {
  const q = opts.query.trim().toLowerCase();
  const matched = new Set<string>();
  for (const node of data.nodes) {
    if (opts.traceCone && !opts.traceCone.all.has(node.path)) continue;
    if (opts.group && node.group !== opts.group) continue;
    if (opts.filter === "changed" && !node.changed) continue;
    if (opts.filter === "tests" && !node.is_test) continue;
    if (q) {
      const inPath = node.path.toLowerCase().includes(q);
      const inSym = node.symbols.some((s) => s.toLowerCase().includes(q));
      const inGroup = node.group.toLowerCase().includes(q);
      if (!inPath && !inSym && !inGroup) continue;
    }
    matched.add(node.path);
  }
  return matched;
}

/** Concise prepared-context snippet appended to composer draft when clicking "Add to chat" (rule 96 & 131). */
export function formatAddToChatSnippet(node: CodeGraphNode): string {
  const lines = [
    `\`${node.path}\` (${node.kind}${node.lines > 0 ? `, ${node.lines} lines` : ""} · static analysis hint)`,
    `- Imports (${node.imports_count}): ${node.imports.slice(0, 6).join(", ") || "none"}`,
    `- Imported by (${node.imported_by_count}): ${node.imported_by.slice(0, 6).join(", ") || "none"}`,
  ];
  if (node.affected_tests.length > 0) {
    lines.push(
      `- Affected tests: ${node.affected_tests
        .slice(0, 4)
        .map((t) => `${t.path} (d=${t.distance})`)
        .join(", ")}`,
    );
  }
  if (node.cochange.length > 0) {
    lines.push(
      `- Often changes with (git): ${node.cochange
        .slice(0, 3)
        .map((c) => `${c.path} (${c.count}x${node.changed && !c.changed ? ", untouched" : ""})`)
        .join(", ")}`,
    );
  }
  return lines.join("\n");
}

/** Editable question draft placed into composer when clicking "Ask about it" (never auto-sent, rule 96 & 131). */
export function formatAskAboutSnippet(node: CodeGraphNode): string {
  const extras: string[] = [];
  if (node.imported_by_count > 0) extras.push(`${node.imported_by_count} dependents`);
  if (node.affected_tests.length > 0) extras.push(`${node.affected_tests.length} affected tests`);
  const untouchedCo = node.changed ? node.cochange.filter((c) => !c.changed) : [];
  if (untouchedCo.length > 0) extras.push(`untouched co-change partner \`${untouchedCo[0].path}\``);
  const scope = extras.length > 0 ? ` (${extras.join(", ")})` : "";
  return `Inspect \`${node.path}\`${scope}: explain its dependency role and what we need to verify before changing it.`;
}
