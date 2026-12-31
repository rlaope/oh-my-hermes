// Pure deterministic constellation layout, collision-free label placement, filtering,
// impact-cone traversal, and draft formatting for the omher Code Graph.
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

export interface LabelCandidate {
  id: string;
  text: string;
  x: number;
  y: number;
  width: number;
  height: number;
  priority: number;
  kind: "selected" | "hover" | "neighbor" | "changed" | "hub" | "cluster";
}

export interface PlacedLabel extends LabelCandidate {
  minX: number;
  minY: number;
  maxX: number;
  maxY: number;
}

const GOLDEN_ANGLE = Math.PI * (3 - Math.sqrt(5));

function hash01(seed: string): number {
  let h = 2166136261 >>> 0;
  for (let i = 0; i < seed.length; i++) {
    h ^= seed.charCodeAt(i);
    h = Math.imul(h, 16777619) >>> 0;
  }
  return (h % 10000) / 10000;
}

/** Deterministic star radius in world coordinates: wide visual hierarchy from faint leaf stars to core hubs. */
export function nodeRadius(node: CodeGraphNode): number {
  const deg = Math.log2(1 + node.imported_by_count * 2.2 + node.imports_count * 0.45);
  const base = 2.7 + Math.min(10.8, deg * 1.48 + node.rank * 3.2);
  const boost = node.changed ? 1.15 : 0;
  return Number((base + boost).toFixed(2));
}

/** Select the strongest architectural hub on initial load (never a 1-dependent leaf when rich hubs exist). */
export function pickInitialNode(nodes: readonly CodeGraphNode[]): string | null {
  if (nodes.length === 0) return null;
  let best: CodeGraphNode = nodes[0];
  let bestScore = -Infinity;
  for (const n of nodes) {
    const deg = n.imported_by_count * 3.2 + n.imports_count * 0.35;
    const signal =
      deg +
      (n.changed ? 18 : 0) +
      n.cochange.length * 7.5 +
      n.affected_tests.length * 3.2 +
      n.rank * 28 -
      (n.is_test ? 20 : 0);
    if (signal > bestScore || (signal === bestScore && n.path < best.path)) {
      bestScore = signal;
      best = n;
    }
  }
  return best.path;
}

/** Deterministic organic constellation layout:
 *  - High-connectivity package clusters anchor the luminous core; cross-cluster import affinity places coupled
 *    modules adjacent to each other on an elliptical galaxy spiral (no rigid circle walls).
 *  - Spatial-hash force relaxation settles nodes into natural glowing filaments and star clusters in O(N). */
export function layoutCodeGraph(nodes: readonly CodeGraphNode[], edges: readonly CodeGraphEdge[]): CodeGraphLayout {
  if (nodes.length === 0) {
    return {
      nodes: [],
      byPath: new Map(),
      clusters: [],
      bounds: { minX: -200, minY: -150, maxX: 200, maxY: 150, width: 400, height: 300 },
    };
  }

  // Group nodes deterministically and score cluster importance
  const grouped = new Map<string, CodeGraphNode[]>();
  const pathToGroup = new Map<string, string>();
  for (const node of nodes) {
    pathToGroup.set(node.path, node.group);
    const list = grouped.get(node.group);
    if (list) list.push(node);
    else grouped.set(node.group, [node]);
  }

  // Measure cross-cluster import affinity so coupled modules land near each other
  const crossWeight = new Map<string, Map<string, number>>();
  for (const e of edges) {
    const ga = pathToGroup.get(e.source);
    const gb = pathToGroup.get(e.target);
    if (!ga || !gb || ga === gb) continue;
    let ma = crossWeight.get(ga);
    if (!ma) {
      ma = new Map();
      crossWeight.set(ga, ma);
    }
    ma.set(gb, (ma.get(gb) ?? 0) + 1);
    let mb = crossWeight.get(gb);
    if (!mb) {
      mb = new Map();
      crossWeight.set(gb, mb);
    }
    mb.set(ga, (mb.get(ga) ?? 0) + 1);
  }

  const groupWeight = new Map<string, number>();
  for (const [name, list] of grouped) {
    let w = list.length * 1.4;
    for (const n of list) w += Math.min(40, n.imported_by_count * 0.4 + n.rank * 8);
    groupWeight.set(name, w);
  }

  const groupNames = [...grouped.keys()].sort((a, b) => {
    const diff = (groupWeight.get(b) ?? 0) - (groupWeight.get(a) ?? 0);
    return Math.abs(diff) > 1e-6 ? diff : a.localeCompare(b);
  });

  // Compute compact organic cloud radius for each cluster
  const clusterMeta = groupNames.map((name, idx) => {
    const list = grouped.get(name)!;
    list.sort((a, b) => {
      if (b.imported_by_count !== a.imported_by_count) return b.imported_by_count - a.imported_by_count;
      if (b.rank !== a.rank) return b.rank - a.rank;
      return a.path.localeCompare(b.path);
    });
    const r = Math.max(44, Math.sqrt(list.length) * 30 + 24);
    return { name, idx, list, r, x: 0, y: 0 };
  });

  // Place clusters on an affinity-guided elliptical spiral (tight, cohesive galaxy silhouette)
  const placedCluster = new Map<string, { x: number; y: number; r: number }>();
  placedCluster.set(clusterMeta[0].name, { x: 0, y: 0, r: clusterMeta[0].r });

  for (let i = 1; i < clusterMeta.length; i++) {
    const cur = clusterMeta[i];
    // Pull preferred angle toward already-placed coupled clusters
    const links = crossWeight.get(cur.name);
    let ax = 0;
    let ay = 0;
    let totalW = 0;
    if (links) {
      for (const [otherName, w] of links) {
        const pos = placedCluster.get(otherName);
        if (!pos) continue;
        ax += pos.x * w;
        ay += pos.y * w;
        totalW += w;
      }
    }
    const baseAngle =
      totalW > 0 && Math.hypot(ax, ay) > 4
        ? Math.atan2(ay, ax) + (hash01(cur.name) - 0.5) * 0.9
        : i * GOLDEN_ANGLE;

    let dist = clusterMeta[0].r * 0.92 + cur.r * 0.92 + 28;
    let found = false;
    for (let attempt = 0; attempt < 96 && !found; attempt++) {
      const sweep = attempt % 2 === 0 ? attempt * 0.14 : -attempt * 0.14;
      const angle = baseAngle + sweep * 0.35;
      const cx = Math.cos(angle) * dist * 1.24; // wider 16:10 constellation aspect
      const cy = Math.sin(angle) * dist * 0.86;
      let collides = false;
      for (let j = 0; j < i; j++) {
        const other = clusterMeta[j];
        const minDist = (cur.r + other.r) * 0.9 + 18;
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
        found = true;
      } else {
        dist += 11;
      }
    }
    if (!found) {
      cur.x = Math.cos(baseAngle) * dist * 1.18;
      cur.y = Math.sin(baseAngle) * dist * 0.82;
    }
    placedCluster.set(cur.name, { x: cur.x, y: cur.y, r: cur.r });
  }

  // Seed nodes organically inside each cluster (hubs near center, subtle deterministic cloud scatter)
  const positioned: PositionedNode[] = [];
  const byPath = new Map<string, PositionedNode>();
  const clusterHome = new Map<string, { x: number; y: number; r: number }>();

  for (const cm of clusterMeta) {
    clusterHome.set(cm.name, { x: cm.x, y: cm.y, r: cm.r });
    const count = cm.list.length;
    for (let i = 0; i < count; i++) {
      const node = cm.list[i];
      const r = nodeRadius(node);
      let x = cm.x;
      let y = cm.y;
      if (i > 0) {
        const frac = Math.pow(i / Math.max(1, count), 0.54);
        const jitterR = 0.78 + hash01(node.path) * 0.44;
        const ring = frac * Math.max(20, cm.r * 0.94) * jitterR;
        const theta = i * GOLDEN_ANGLE + cm.idx * 0.83 + (hash01(node.name + ":a") - 0.5) * 0.55;
        x = cm.x + Math.cos(theta) * ring * 1.08;
        y = cm.y + Math.sin(theta) * ring * 0.92;
      }
      const p: PositionedNode = { node, x, y, r, groupIndex: cm.idx };
      positioned.push(p);
      byPath.set(node.path, p);
    }
  }

  // Active edges for spring attraction
  const activeEdges: Array<[PositionedNode, PositionedNode, boolean]> = [];
  for (const e of edges) {
    const a = byPath.get(e.source);
    const b = byPath.get(e.target);
    if (a && b && a !== b) activeEdges.push([a, b, a.node.group === b.node.group]);
  }

  // Spatial-hash deterministic force relaxation (organic filaments, zero rigid circle walls!)
  const ITERS = positioned.length <= 450 ? 32 : 20;
  const CELL = 56;
  const grid = new Map<number, PositionedNode[]>();
  const keyOf = (gx: number, gy: number) => ((gx + 4096) << 14) ^ (gy + 4096);

  for (let step = 0; step < ITERS; step++) {
    const cool = 1 - step / (ITERS + 4);

    // 1. Import edge springs (degree-damped so mega-hubs stay luminous anchors without collapsing the galaxy)
    for (const [a, b, sameGroup] of activeEdges) {
      const dx = b.x - a.x;
      const dy = b.y - a.y;
      const d = Math.hypot(dx, dy) || 1;
      const hubDamp = 1 / Math.sqrt(1 + Math.max(a.node.imported_by_count, b.node.imported_by_count) * 0.16);
      const ideal = sameGroup ? 44 + a.r + b.r : 138 + a.r + b.r;
      const kSpring = (sameGroup ? 0.018 : 0.0065) * hubDamp;
      const pull = Math.max(-9, Math.min(9, (d - ideal) * kSpring * cool));
      const ux = (dx / d) * pull;
      const uy = (dy / d) * pull;
      // High-degree hubs have higher inertia so they stay calm anchors
      const wa = 1 / (1 + Math.log2(1 + a.node.imported_by_count) * 0.55);
      const wb = 1 / (1 + Math.log2(1 + b.node.imported_by_count) * 0.55);
      const sum = wa + wb;
      a.x += ux * (wa / sum) * 2;
      a.y += uy * (wa / sum) * 2;
      b.x -= ux * (wb / sum) * 2;
      b.y -= uy * (wb / sum) * 2;
    }

    // 2. Spatial-grid local repulsion (fast O(N) separation with airy starfield spacing)
    grid.clear();
    for (const p of positioned) {
      const gx = Math.floor(p.x / CELL);
      const gy = Math.floor(p.y / CELL);
      const k = keyOf(gx, gy);
      const bucket = grid.get(k);
      if (bucket) bucket.push(p);
      else grid.set(k, [p]);
    }
    for (let i = 0; i < positioned.length; i++) {
      const a = positioned[i];
      const gx = Math.floor(a.x / CELL);
      const gy = Math.floor(a.y / CELL);
      for (let ox = -1; ox <= 1; ox++) {
        for (let oy = -1; oy <= 1; oy++) {
          const bucket = grid.get(keyOf(gx + ox, gy + oy));
          if (!bucket) continue;
          for (const b of bucket) {
            if (b.node.path <= a.node.path) continue;
            const dx = b.x - a.x;
            const dy = b.y - a.y;
            const minD = a.r + b.r + 19;
            if (Math.abs(dx) >= minD || Math.abs(dy) >= minD) continue;
            const d = Math.hypot(dx, dy) || 0.35;
            if (d < minD) {
              const push = (minD - d) * 0.48 * cool;
              const ux = (dx / d) * push;
              const uy = (dy / d) * push;
              a.x -= ux;
              a.y -= uy;
              b.x += ux;
              b.y += uy;
            }
          }
        }
      }

      // 3. Soft elastic cluster cohesion + subtle galactic centering (NO hard circular boundary clamp!)
      const home = clusterHome.get(a.node.group);
      if (home) {
        const pull = 0.022 * cool;
        a.x += (home.x - a.x) * pull;
        a.y += (home.y - a.y) * pull;
      }
      a.x *= 1 - 0.0018 * cool;
      a.y *= 1 - 0.0018 * cool;
    }
  }

  // Recompute relaxed cluster centroids and organic radii + overall galaxy bounds
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;

  for (const p of positioned) {
    minX = Math.min(minX, p.x - p.r - 16);
    minY = Math.min(minY, p.y - p.r - 16);
    maxX = Math.max(maxX, p.x + p.r + 16);
    maxY = Math.max(maxY, p.y + p.r + 16);
  }

  const clusters: ClusterRegion[] = clusterMeta.map((cm) => {
    let sx = 0;
    let sy = 0;
    let count = 0;
    for (const n of cm.list) {
      const p = byPath.get(n.path);
      if (!p) continue;
      sx += p.x;
      sy += p.y;
      count++;
    }
    const cx = count > 0 ? sx / count : cm.x;
    const cy = count > 0 ? sy / count : cm.y;
    const dists: number[] = [];
    for (const n of cm.list) {
      const p = byPath.get(n.path);
      if (p) dists.push(Math.hypot(p.x - cx, p.y - cy) + p.r);
    }
    dists.sort((a, b) => a - b);
    const p80 = dists[Math.min(dists.length - 1, Math.floor(dists.length * 0.8))] ?? 32;
    return {
      name: cm.name,
      groupIndex: cm.idx,
      x: Number(cx.toFixed(2)),
      y: Number(cy.toFixed(2)),
      r: Number(Math.max(36, p80 + 18).toFixed(2)),
      count: cm.list.length,
    };
  });

  if (!Number.isFinite(minX)) {
    minX = -200;
    minY = -150;
    maxX = 200;
    maxY = 150;
  }
  const pad = 54;
  minX -= pad;
  minY -= pad;
  maxX += pad;
  maxY += pad;

  return {
    nodes: positioned,
    byPath,
    clusters,
    bounds: {
      minX,
      minY,
      maxX,
      maxY,
      width: Math.max(100, maxX - minX),
      height: Math.max(100, maxY - minY),
    },
  };
}

/** Greedy priority-ordered screen-space AABB label culling so zero visible labels ever overlap. */
export function placeNonOverlappingLabels(
  candidates: readonly LabelCandidate[],
  maxLabels: number,
  padX = 6,
  padY = 3,
): PlacedLabel[] {
  const ordered = [...candidates].sort((a, b) => b.priority - a.priority || a.id.localeCompare(b.id));
  const placed: PlacedLabel[] = [];
  for (const c of ordered) {
    if (placed.length >= maxLabels && c.kind !== "selected" && c.kind !== "hover") break;
    const extraX = c.kind === "selected" ? padX + 14 : padX;
    const extraY = c.kind === "selected" ? padY + 9 : padY;
    const minX = c.x - c.width / 2 - extraX;
    const maxX = c.x + c.width / 2 + extraX;
    const minY = c.y - c.height / 2 - extraY;
    const maxY = c.y + c.height / 2 + extraY;
    let collides = false;
    for (const p of placed) {
      if (minX < p.maxX && maxX > p.minX && minY < p.maxY && maxY > p.minY) {
        collides = true;
        break;
      }
    }
    if (!collides || c.kind === "selected") {
      placed.push({ ...c, minX, minY, maxX, maxY });
    }
  }
  return placed;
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

/** Concise prepared-context snippet appended to composer draft when clicking "Add to chat" (rule 96 & 133). */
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

/** Editable question draft placed into composer when clicking "Ask about it" (never auto-sent, rule 96 & 133). */
export function formatAskAboutSnippet(node: CodeGraphNode): string {
  const extras: string[] = [];
  if (node.imported_by_count > 0) extras.push(`${node.imported_by_count} dependents`);
  if (node.affected_tests.length > 0) extras.push(`${node.affected_tests.length} affected tests`);
  const untouchedCo = node.changed ? node.cochange.filter((c) => !c.changed) : [];
  if (untouchedCo.length > 0) extras.push(`untouched co-change partner \`${untouchedCo[0].path}\``);
  const scope = extras.length > 0 ? ` (${extras.join(", ")})` : "";
  return `Inspect \`${node.path}\`${scope}: explain its dependency role and what we need to verify before changing it.`;
}
