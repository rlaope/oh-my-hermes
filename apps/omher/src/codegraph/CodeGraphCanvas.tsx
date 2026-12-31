// High-DPI 60fps Canvas 2D constellation renderer for omher's Code Graph tab.
// Reads every colour live from omher's CSS custom properties (tokens.css; zero hardcoded hex,
// zero backdrop-filter) so dark/light mode and every colour palette stay coherent.
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type MouseEvent as RME,
  type PointerEvent as RPE,
  type WheelEvent as RWE,
} from "react";
import type { CodeGraphEdge, CodeGraphNode } from "../lib/protocol";
import { t } from "../i18n";
import {
  computeImpactCone,
  placeNonOverlappingLabels,
  type CodeGraphLayout,
  type LabelCandidate,
  type PositionedNode,
} from "./layoutCodeGraph";

export interface CodeGraphCanvasProps {
  layout: CodeGraphLayout;
  edges: readonly CodeGraphEdge[];
  visiblePaths: ReadonlySet<string>;
  selectedPath: string | null;
  activePaths: ReadonlySet<string>;
  traceMode: boolean;
  query: string;
  onSelect: (path: string) => void;
  focusRequest: { path: string; seq: number } | null;
}

type Rgb = [number, number, number];

interface CanvasPalette {
  light: boolean;
  bg: Rgb;
  side: Rgb;
  pop: Rgb;
  ink: Rgb;
  body: Rgb;
  muted: Rgb;
  quiet: Rgb;
  line: Rgb;
  lineStrong: Rgb;
  accent: Rgb;
  a1: Rgb;
  a2: Rgb;
  a3: Rgb;
  ok: Rgb;
  link: Rgb;
  warn: Rgb;
  fontSans: string;
  fontMono: string;
}

function parseRgb(raw: string, fallback: Rgb): Rgb {
  const s = raw.trim();
  const hex = /^#([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(s);
  if (hex) {
    const h = hex[1].length === 3 ? [...hex[1]].map((c) => c + c).join("") : hex[1];
    return [parseInt(h.slice(0, 2), 16), parseInt(h.slice(2, 4), 16), parseInt(h.slice(4, 6), 16)];
  }
  const rgb = /^rgba?\(\s*([\d.]+)[,\s]+([\d.]+)[,\s]+([\d.]+)/i.exec(s);
  if (rgb) return [Number(rgb[1]), Number(rgb[2]), Number(rgb[3])];
  return fallback;
}

function rgba(c: Rgb, a: number): string {
  return `rgba(${Math.round(c[0])}, ${Math.round(c[1])}, ${Math.round(c[2])}, ${Math.max(0, Math.min(1, a)).toFixed(3)})`;
}

function mixRgb(a: Rgb, b: Rgb, weight: number): Rgb {
  const w = Math.max(0, Math.min(1, weight));
  return [a[0] + (b[0] - a[0]) * w, a[1] + (b[1] - a[1]) * w, a[2] + (b[2] - a[2]) * w];
}

function relLum([r, g, b]: Rgb): number {
  return (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255;
}

function readPalette(el: HTMLElement | null): CanvasPalette {
  const cs = el && typeof getComputedStyle === "function" ? getComputedStyle(el) : null;
  const g = (tok: string, fb: Rgb): Rgb => (cs ? parseRgb(cs.getPropertyValue(tok), fb) : fb);
  const bg = g("--bg", [13, 14, 17]);
  const light = relLum(bg) > 0.5;
  return {
    light,
    bg,
    side: g("--side", [19, 20, 24]),
    pop: g("--pop", [27, 29, 35]),
    ink: g("--ink", light ? [20, 22, 28] : [243, 244, 246]),
    body: g("--body", light ? [45, 48, 56] : [214, 217, 224]),
    muted: g("--muted", [156, 160, 171]),
    quiet: g("--quiet", [136, 141, 153]),
    line: g("--line", [41, 44, 52]),
    lineStrong: g("--line-strong", [62, 66, 78]),
    accent: g("--accent", [235, 123, 196]),
    a1: g("--a1", [166, 70, 196]),
    a2: g("--a2", [196, 50, 128]),
    a3: g("--a3", [199, 60, 104]),
    ok: g("--ok", [94, 212, 155]),
    link: g("--link", [158, 181, 255]),
    warn: g("--warn", [230, 169, 68]),
    fontSans: cs?.fontFamily || "system-ui, -apple-system, sans-serif",
    fontMono: 'ui-monospace, "SF Mono", SFMono-Regular, Menlo, monospace',
  };
}

function quadControl(ax: number, ay: number, bx: number, by: number, curve: number): [number, number] {
  const mx = (ax + bx) * 0.5;
  const my = (ay + by) * 0.5;
  return [mx - (by - ay) * curve, my + (bx - ax) * curve];
}

function quadPoint(
  ax: number,
  ay: number,
  cx: number,
  cy: number,
  bx: number,
  by: number,
  u: number,
): [number, number] {
  const inv = 1 - u;
  return [inv * inv * ax + 2 * inv * u * cx + u * u * bx, inv * inv * ay + 2 * inv * u * cy + u * u * by];
}

function edgeHash(s: string): number {
  let h = 0;
  for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) | 0;
  return Math.abs(h % 1000) / 1000;
}

function roundedRectPath(x: number, y: number, w: number, h: number, r: number): Path2D {
  const rr = Math.min(r, w * 0.5, h * 0.5);
  return new Path2D(
    `M ${x + rr} ${y} H ${x + w - rr} Q ${x + w} ${y} ${x + w} ${y + rr}` +
      ` V ${y + h - rr} Q ${x + w} ${y + h} ${x + w - rr} ${y + h}` +
      ` H ${x + rr} Q ${x} ${y + h} ${x} ${y + h - rr}` +
      ` V ${y + rr} Q ${x} ${y} ${x + rr} ${y} Z`,
  );
}

export function CodeGraphCanvas({
  layout,
  edges,
  visiblePaths,
  selectedPath,
  activePaths,
  traceMode,
  query,
  onSelect,
  focusRequest,
}: CodeGraphCanvasProps) {
  const hostRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [size, setSize] = useState({ w: 720, h: 540 });
  const [hovered, setHovered] = useState<string | null>(null);
  const [paletteTick, setPaletteTick] = useState(0);
  const [settledTf, setSettledTf] = useState({ x: 360, y: 270, k: 1 });

  // Camera state: targetTf is where we want to be, renderTf smoothly glides there at 60fps
  const targetTf = useRef({ x: 360, y: 270, k: 1 });
  const renderTf = useRef({ x: 360, y: 270, k: 1 });
  const immediateCam = useRef(true);
  const drag = useRef<{ sx: number; sy: number; ox: number; oy: number; moved: boolean } | null>(null);
  const paletteRef = useRef<CanvasPalette>(readPalette(null));

  // Measure host size cleanly
  useEffect(() => {
    const el = hostRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const measure = () => {
      const r = el.getBoundingClientRect();
      if (r.width > 20 && r.height > 20) setSize({ w: r.width, h: r.height });
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  // Stay synchronized with omher theme (dark/light) and palette switches
  useEffect(() => {
    paletteRef.current = readPalette(hostRef.current);
    const root = document.documentElement;
    if (typeof MutationObserver === "undefined") return;
    const mo = new MutationObserver(() => {
      paletteRef.current = readPalette(hostRef.current);
      setPaletteTick((n) => n + 1);
    });
    mo.observe(root, { attributes: true, attributeFilter: ["data-theme", "data-palette", "style", "class"] });
    return () => mo.disconnect();
  }, []);

  const visibleNodes = useMemo(
    () => layout.nodes.filter((p) => visiblePaths.has(p.node.path)),
    [layout.nodes, visiblePaths],
  );

  const computeFitTransform = useCallback(() => {
    if (visibleNodes.length === 0) return { x: size.w / 2, y: size.h / 2, k: 1 };
    // Use 3rd–97th percentile bounds when dense so 1 stray peripheral node never shrinks the entire galaxy
    const xs = visibleNodes.map((p) => p.x).sort((a, b) => a - b);
    const ys = visibleNodes.map((p) => p.y).sort((a, b) => a - b);
    const trim = visibleNodes.length > 30 ? Math.floor(visibleNodes.length * 0.03) : 0;
    const minX = xs[trim] - 28;
    const maxX = xs[xs.length - 1 - trim] + 28;
    const minY = ys[trim] - 28;
    const maxY = ys[ys.length - 1 - trim] + 28;
    const bw = Math.max(120, maxX - minX);
    const bh = Math.max(120, maxY - minY);
    const padX = Math.min(34, size.w * 0.04);
    const padY = Math.min(34, size.h * 0.045);
    const k = Math.max(0.28, Math.min(1.85, Math.min((size.w - padX * 2) / bw, (size.h - padY * 2) / bh)));
    const cx = (minX + maxX) * 0.5;
    const cy = (minY + maxY) * 0.5;
    return { x: size.w * 0.5 - cx * k, y: size.h * 0.5 - cy * k, k };
  }, [visibleNodes, size.w, size.h]);

  const applyCamera = useCallback((next: { x: number; y: number; k: number }, instant = false) => {
    targetTf.current = next;
    if (instant) {
      renderTf.current = { ...next };
      immediateCam.current = true;
    } else {
      immediateCam.current = false;
    }
    setSettledTf(next);
  }, []);

  const fit = useCallback(() => {
    applyCamera(computeFitTransform(), false);
  }, [applyCamera, computeFitTransform]);

  // Auto-fit when dataset, filter, trace mode, or panel width class changes
  const widthBucket = Math.round(size.w / 140);
  const fitKey = `${layout.nodes.length}:${visiblePaths.size}:${traceMode ? "t" : "a"}:${widthBucket}`;
  const prevFitKey = useRef("");
  useEffect(() => {
    if (prevFitKey.current === fitKey && size.w > 0) return;
    const first = prevFitKey.current === "";
    prevFitKey.current = fitKey;
    applyCamera(computeFitTransform(), first);
  }, [fitKey, computeFitTransform, applyCamera, size.w]);

  // Smoothly glide camera to a node requested by the inspector
  useEffect(() => {
    if (!focusRequest) return;
    const target = layout.byPath.get(focusRequest.path);
    if (!target) return;
    const nextK = Math.max(targetTf.current.k, 1.15);
    applyCamera({ x: size.w * 0.5 - target.x * nextK, y: size.h * 0.5 - target.y * nextK, k: nextK }, false);
  }, [focusRequest, layout.byPath, size.w, size.h, applyCamera]);

  const activePath = hovered ?? selectedPath;
  const activeNode = activePath ? layout.byPath.get(activePath)?.node ?? null : null;

  const focusSets = useMemo(() => {
    if (!activePath) return null;
    const imports = new Set<string>();
    const importedBy = new Set<string>();
    for (const e of edges) {
      if (e.source === activePath) imports.add(e.target);
      if (e.target === activePath) importedBy.add(e.source);
    }
    const cochange = new Set<string>((activeNode?.cochange ?? []).map((c) => c.path));
    const tests = new Set<string>((activeNode?.affected_tests ?? []).map((item) => item.path));
    const cone =
      traceMode && selectedPath
        ? computeImpactCone(
            selectedPath,
            layout.nodes.map((p) => p.node),
            edges,
          )
        : null;
    return { imports, importedBy, cochange, tests, cone };
  }, [activePath, activeNode, edges, traceMode, selectedPath, layout.nodes]);

  // Pre-partition visible edges for fast 60fps painting
  const renderedEdges = useMemo(() => {
    const out: Array<{
      a: PositionedNode;
      b: PositionedNode;
      role: "bg" | "trace" | "out" | "in";
      curve: number;
      phase: number;
    }> = [];
    const cone = focusSets?.cone ?? null;
    for (const e of edges) {
      if (!visiblePaths.has(e.source) || !visiblePaths.has(e.target)) continue;
      const a = layout.byPath.get(e.source);
      const b = layout.byPath.get(e.target);
      if (!a || !b) continue;
      let role: "bg" | "trace" | "out" | "in" = "bg";
      if (activePath) {
        if (e.source === activePath) role = "out";
        else if (e.target === activePath) role = "in";
        else if (cone && cone.all.has(e.source) && cone.all.has(e.target)) role = "trace";
      }
      const h = edgeHash(`${e.source}->${e.target}`);
      const curve = (h > 0.5 ? 1 : -1) * (0.08 + (h % 0.1));
      out.push({ a, b, role, curve, phase: h });
    }
    return out;
  }, [edges, visiblePaths, layout.byPath, activePath, focusSets?.cone]);

  // Non-import git co-change arcs (hidden coupling signal!)
  const cochangeArcs = useMemo(() => {
    const anchor = activePath;
    if (!anchor) return [];
    const sel = layout.byPath.get(anchor);
    if (!sel) return [];
    const staticNeighbors = new Set<string>();
    for (const e of edges) {
      if (e.source === anchor) staticNeighbors.add(e.target);
      if (e.target === anchor) staticNeighbors.add(e.source);
    }
    const arcs: Array<{ from: PositionedNode; to: PositionedNode; count: number; untouched: boolean; phase: number }> =
      [];
    for (const co of sel.node.cochange) {
      if (staticNeighbors.has(co.path)) continue;
      if (!visiblePaths.has(co.path)) continue;
      const partner = layout.byPath.get(co.path);
      if (!partner) continue;
      arcs.push({
        from: sel,
        to: partner,
        count: co.count,
        untouched: sel.node.changed && !co.changed,
        phase: edgeHash(co.path),
      });
    }
    return arcs;
  }, [activePath, layout.byPath, edges, visiblePaths]);

  const rankedVisible = useMemo(() => {
    return [...visibleNodes].sort(
      (a, b) =>
        b.node.imported_by_count - a.node.imported_by_count ||
        b.node.rank - a.node.rank ||
        a.node.path.localeCompare(b.node.path),
    );
  }, [visibleNodes]);

  // Accessible DOM hotspot subset (guarantees keyboard Tab/Enter and Playwright getByTestId("cg-node-<name>") clicks!)
  const hotspotNodes = useMemo(() => {
    const picked = new Map<string, PositionedNode>();
    const add = (p: PositionedNode | undefined) => {
      if (p && visiblePaths.has(p.node.path) && !picked.has(p.node.path)) picked.set(p.node.path, p);
    };
    if (selectedPath) add(layout.byPath.get(selectedPath));
    if (hovered) add(layout.byPath.get(hovered));
    if (query.trim().length > 0) {
      for (const p of rankedVisible.slice(0, 44)) add(p);
    } else {
      if (focusSets) {
        for (const path of [...focusSets.cochange, ...focusSets.importedBy, ...focusSets.imports].slice(0, 16)) {
          add(layout.byPath.get(path));
        }
      }
      for (const p of rankedVisible.slice(0, 22)) add(p);
    }
    return [...picked.values()];
  }, [selectedPath, hovered, query, rankedVisible, focusSets, layout.byPath, visiblePaths]);

  // World-space hit test over ALL visible nodes (even 1,200+ nodes!)
  const hitTest = useCallback(
    (sx: number, sy: number): PositionedNode | null => {
      const tf = renderTf.current;
      const wx = (sx - tf.x) / tf.k;
      const wy = (sy - tf.y) / tf.k;
      let best: PositionedNode | null = null;
      let bestD2 = Infinity;
      const minPad = 10 / Math.max(0.3, tf.k);
      for (const p of visibleNodes) {
        const hitR = Math.max(p.r + 5, minPad);
        const dx = wx - p.x;
        const dy = wy - p.y;
        const d2 = dx * dx + dy * dy;
        if (d2 <= hitR * hitR && d2 < bestD2) {
          bestD2 = d2;
          best = p;
        }
      }
      return best;
    },
    [visibleNodes],
  );

  // Main 60fps Canvas 2D constellation paint loop
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const reducedMotion =
      typeof window !== "undefined" &&
      typeof window.matchMedia === "function" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    let raf = 0;
    let lastTs = performance.now();

    const paint = (now: number) => {
      const dt = Math.min(0.05, Math.max(0.001, (now - lastTs) / 1000));
      lastTs = now;

      // Critically-damped smooth camera glide toward targetTf
      const cur = renderTf.current;
      const tgt = targetTf.current;
      const lerp = immediateCam.current || reducedMotion ? 1 : 1 - Math.exp(-13 * dt);
      cur.x += (tgt.x - cur.x) * lerp;
      cur.y += (tgt.y - cur.y) * lerp;
      cur.k += (tgt.k - cur.k) * lerp;
      const moving =
        Math.abs(tgt.x - cur.x) > 0.15 || Math.abs(tgt.y - cur.y) > 0.15 || Math.abs(tgt.k - cur.k) > 0.001;
      if (!moving) {
        cur.x = tgt.x;
        cur.y = tgt.y;
        cur.k = tgt.k;
        immediateCam.current = true;
      }

      const dpr = Math.min(2, window.devicePixelRatio || 1);
      const pw = Math.round(size.w * dpr);
      const ph = Math.round(size.h * dpr);
      if (canvas.width !== pw || canvas.height !== ph) {
        canvas.width = pw;
        canvas.height = ph;
      }

      const pal = paletteRef.current;
      const starTones: [Rgb, Rgb, Rgb] = [
        mixRgb(pal.a2, pal.accent, 0.52),
        mixRgb(pal.a1, pal.link, 0.44),
        mixRgb(pal.a3, pal.accent, 0.38),
      ];
      const sqrtInvK = 1 / Math.sqrt(Math.max(0.28, cur.k));

      ctx.save();
      ctx.scale(dpr, dpr);

      // 1. Solid matte stage base
      ctx.fillStyle = rgba(pal.bg, 1);
      ctx.fillRect(0, 0, size.w, size.h);

      // 2. Subtle world-locked architectural dot matrix (spatial depth without clutter)
      const gridStep = cur.k < 0.55 ? 88 : 44;
      const worldLeft = -cur.x / cur.k;
      const worldTop = -cur.y / cur.k;
      const worldRight = (size.w - cur.x) / cur.k;
      const worldBottom = (size.h - cur.y) / cur.k;
      const gx0 = Math.floor(worldLeft / gridStep) * gridStep;
      const gy0 = Math.floor(worldTop / gridStep) * gridStep;
      ctx.fillStyle = rgba(pal.lineStrong, pal.light ? 0.18 : 0.24);
      for (let gx = gx0; gx <= worldRight; gx += gridStep) {
        const sx = gx * cur.k + cur.x;
        for (let gy = gy0; gy <= worldBottom; gy += gridStep) {
          const sy = gy * cur.k + cur.y;
          ctx.fillRect(sx - 0.6, sy - 0.6, 1.2, 1.2);
        }
      }

      // World-space galaxy pass
      ctx.save();
      ctx.translate(cur.x, cur.y);
      ctx.scale(cur.k, cur.k);

      // 3. Soft atmospheric nebula blooms behind relaxed module clusters (ZERO dashed circles!)
      if (!traceMode) {
        const visibleGroups = new Set<string>();
        for (const p of visibleNodes) visibleGroups.add(p.node.group);
        for (const cl of layout.clusters) {
          if (!visibleGroups.has(cl.name) || cl.count < 3) continue;
          const tone = starTones[cl.groupIndex % starTones.length];
          const rad = Math.max(70, cl.r * 1.45);
          const g = ctx.createRadialGradient(cl.x, cl.y, 0, cl.x, cl.y, rad);
          g.addColorStop(0, rgba(tone, pal.light ? 0.055 : 0.085));
          g.addColorStop(0.55, rgba(tone, pal.light ? 0.022 : 0.032));
          g.addColorStop(1, rgba(tone, 0));
          ctx.fillStyle = g;
          ctx.beginPath();
          ctx.arc(cl.x, cl.y, rad, 0, Math.PI * 2);
          ctx.fill();
        }
      }

      // 4. Background edge web (delicate glowing neural filaments connecting the galaxy)
      const bgAlpha = activePath ? (pal.light ? 0.07 : 0.055) : pal.light ? 0.16 : 0.15;
      ctx.lineWidth = 0.72 * sqrtInvK;
      ctx.strokeStyle = rgba(pal.light ? pal.muted : mixRgb(pal.lineStrong, pal.a1, 0.35), bgAlpha);
      const bgSegments: string[] = [];
      for (const e of renderedEdges) {
        if (e.role !== "bg") continue;
        const [cx, cy] = quadControl(e.a.x, e.a.y, e.b.x, e.b.y, e.curve);
        bgSegments.push(
          `M${e.a.x.toFixed(1)} ${e.a.y.toFixed(1)}Q${cx.toFixed(1)} ${cy.toFixed(1)} ${e.b.x.toFixed(1)} ${e.b.y.toFixed(1)}`,
        );
      }
      if (bgSegments.length > 0) ctx.stroke(new Path2D(bgSegments.join("")));

      // 5. Active hub beams (trace cone + inbound callers + outbound imports)
      const drawBeam = (
        a: PositionedNode,
        b: PositionedNode,
        curve: number,
        color: Rgb,
        glowAlpha: number,
        coreAlpha: number,
        coreWidth: number,
        withArrow: boolean,
        dashed = false,
      ) => {
        const [cx, cy] = quadControl(a.x, a.y, b.x, b.y, curve);
        const beamPath = new Path2D(
          `M${a.x.toFixed(1)} ${a.y.toFixed(1)}Q${cx.toFixed(1)} ${cy.toFixed(1)} ${b.x.toFixed(1)} ${b.y.toFixed(1)}`,
        );
        ctx.save();
        if (dashed) ctx.setLineDash([5.5 * sqrtInvK, 4 * sqrtInvK]);
        // Soft outer luminous bloom
        if (!pal.light) {
          ctx.strokeStyle = rgba(color, glowAlpha);
          ctx.lineWidth = (coreWidth + 2.8) * sqrtInvK;
          ctx.stroke(beamPath);
        }
        // Crisp inner core
        ctx.strokeStyle = rgba(color, coreAlpha);
        ctx.lineWidth = coreWidth * sqrtInvK;
        ctx.stroke(beamPath);
        ctx.restore();

        if (withArrow) {
          // Place subtle directional chevron just outside target node disc
          const dist = Math.hypot(b.x - a.x, b.y - a.y) || 1;
          const stopU = Math.max(0.55, Math.min(0.95, 1 - (b.r + 5) / dist));
          const [tx, ty] = quadPoint(a.x, a.y, cx, cy, b.x, b.y, stopU);
          const [px, py] = quadPoint(a.x, a.y, cx, cy, b.x, b.y, Math.max(0, stopU - 0.04));
          const ang = Math.atan2(ty - py, tx - px);
          const sz = 5.4 * sqrtInvK;
          ctx.fillStyle = rgba(color, coreAlpha);
          ctx.beginPath();
          ctx.lineTo(tx, ty);
          ctx.lineTo(tx - Math.cos(ang - 0.42) * sz, ty - Math.sin(ang - 0.42) * sz);
          ctx.lineTo(tx - Math.cos(ang + 0.42) * sz, ty - Math.sin(ang + 0.42) * sz);
          ctx.closePath();
          ctx.fill();
        }
      };

      const photonList: Array<{
        a: PositionedNode;
        b: PositionedNode;
        curve: number;
        color: Rgb;
        phase: number;
      }> = [];

      // Count active edges so mega-hubs (150+ callers) draw gossamer laser rays instead of opaque green spaghetti
      let inCount = 0;
      let outCount = 0;
      let traceCount = 0;
      for (const e of renderedEdges) {
        if (e.role === "in") inCount++;
        else if (e.role === "out") outCount++;
        else if (e.role === "trace") traceCount++;
      }
      const inDense = inCount > 28;
      const inBaseAlpha = inDense ? (pal.light ? 0.34 : 0.38) : pal.light ? 0.78 : 0.88;
      const inBaseWidth = inDense ? 0.82 : 1.32;
      const traceBaseAlpha = traceCount > 80 ? (pal.light ? 0.16 : 0.14) : pal.light ? 0.42 : 0.36;

      // Pick top prominent incoming edges to shine brighter when a mega-hub has dozens of callers
      let inArrowBudget = inDense ? 16 : 30;
      const inEdges = renderedEdges
        .filter((e) => e.role === "in")
        .sort(
          (x, y) =>
            Number(y.a.node.changed) - Number(x.a.node.changed) ||
            y.a.node.imported_by_count - x.a.node.imported_by_count ||
            y.a.node.rank - x.a.node.rank,
        );
      const topInSet = new Set(inEdges.slice(0, 18));

      for (const e of renderedEdges) {
        if (e.role === "trace") {
          drawBeam(e.a, e.b, e.curve, pal.ok, 0.08, traceBaseAlpha, 0.78, false);
        } else if (e.role === "out") {
          const dense = outCount > 24;
          drawBeam(e.a, e.b, e.curve, pal.link, dense ? 0.14 : 0.24, dense ? 0.65 : 0.9, dense ? 1.0 : 1.35, !dense);
          if (photonList.length < 30) photonList.push({ a: e.a, b: e.b, curve: e.curve, color: pal.link, phase: e.phase });
        } else if (e.role === "in") {
          const isTop = !inDense || topInSet.has(e);
          const alpha = isTop ? (inDense ? (pal.light ? 0.72 : 0.82) : inBaseAlpha) : inBaseAlpha;
          const width = isTop ? (inDense ? 1.2 : inBaseWidth) : inBaseWidth;
          const glow = isTop ? (inDense ? 0.2 : 0.26) : 0.08;
          const arrow = isTop && inArrowBudget-- > 0;
          drawBeam(e.a, e.b, e.curve, pal.ok, glow, alpha, width, arrow);
          if (isTop && photonList.length < 30) {
            photonList.push({ a: e.a, b: e.b, curve: e.curve, color: pal.ok, phase: e.phase });
          }
        }
      }

      // Non-import git co-change arcs
      for (const arc of cochangeArcs) {
        const col = arc.untouched ? pal.warn : pal.accent;
        drawBeam(arc.from, arc.to, -0.24, col, 0.26, 0.92, arc.untouched ? 1.65 : 1.45, false, true);
        if (photonList.length < 40) {
          photonList.push({ a: arc.from, b: arc.to, curve: -0.24, color: col, phase: arc.phase });
        }
      }

      // 6. Subtle animated energy photons gliding along active beams
      if (!reducedMotion && photonList.length > 0) {
        const tFlow = now * 0.00036;
        for (const ph of photonList) {
          const u = (tFlow + ph.phase) % 1;
          const [cx, cy] = quadControl(ph.a.x, ph.a.y, ph.b.x, ph.b.y, ph.curve);
          const [px, py] = quadPoint(ph.a.x, ph.a.y, cx, cy, ph.b.x, ph.b.y, u);
          const pr = 2.1 * sqrtInvK;
          const pg = ctx.createRadialGradient(px, py, 0, px, py, pr * 2.6);
          pg.addColorStop(0, rgba(pal.ink, 0.95));
          pg.addColorStop(0.45, rgba(ph.color, 0.8));
          pg.addColorStop(1, rgba(ph.color, 0));
          ctx.fillStyle = pg;
          ctx.beginPath();
          ctx.arc(px, py, pr * 2.6, 0, Math.PI * 2);
          ctx.fill();
        }
      }

      // 7. Bioluminescent starfield nodes (dimmed stars first, bright hubs & active anchor on top!)
      const pulse = reducedMotion ? 0.5 : 0.5 + 0.5 * Math.sin(now * 0.0032);
      const drawOrder: Array<{ p: PositionedNode; tier: number; role: string }> = [];

      for (const p of visibleNodes) {
        const path = p.node.path;
        const isSel = path === selectedPath;
        const isHov = path === hovered;
        const isIn = Boolean(focusSets?.importedBy.has(path));
        const isOut = Boolean(focusSets?.imports.has(path));
        const isCo = Boolean(focusSets?.cochange.has(path));
        const isTst = Boolean(focusSets?.tests.has(path));
        const inCone = Boolean(focusSets?.cone?.all.has(path));
        const isNeighbor = isIn || isOut || isCo || isTst || inCone;

        let tier = 1;
        let role = "idle";
        if (isSel) {
          tier = 4;
          role = "sel";
        } else if (isHov) {
          tier = 3;
          role = "hov";
        } else if (activePath && isNeighbor) {
          tier = 2;
          role = isCo ? "co" : isIn ? "in" : isOut ? "out" : "cone";
        } else if (activePath) {
          tier = 0;
          role = "dim";
        }
        drawOrder.push({ p, tier, role });
      }
      drawOrder.sort((a, b) => a.tier - b.tier || a.p.r - b.p.r);

      for (const { p, role } of drawOrder) {
        const { node, x, y, r, groupIndex } = p;
        const isDim = role === "dim";
        const isSel = role === "sel";
        const isHov = role === "hov";
        const isLive = activePaths.has(node.path);

        let tone = starTones[groupIndex % starTones.length];
        if (isSel) tone = traceMode ? pal.ok : pal.accent;
        else if (role === "in") tone = pal.ok;
        else if (role === "out") tone = pal.link;
        else if (role === "co") tone = node.changed ? pal.accent : pal.warn;
        else if (node.changed) tone = pal.warn;
        else if (node.is_test) tone = mixRgb(pal.ok, starTones[1], 0.35);

        const bodyAlpha = isDim ? (pal.light ? 0.24 : 0.26) : isSel || isHov ? 1 : 0.88;
        const importance = Math.min(1, (r - 2.6) / 9.5);

        // Soft outer radial aura (gives Empryo-level bioluminescence!)
        if (!isDim || importance > 0.38) {
          const auraScale = isSel ? 4.8 + pulse * 0.7 : isHov ? 3.8 : 2.35 + importance * 1.1;
          const auraAlpha = isSel
            ? pal.light
              ? 0.26
              : 0.44
            : isHov
              ? 0.34
              : isDim
                ? 0.08
                : (pal.light ? 0.14 : 0.24) * (0.55 + importance * 0.45);
          const ag = ctx.createRadialGradient(x, y, r * 0.3, x, y, r * auraScale);
          ag.addColorStop(0, rgba(tone, auraAlpha));
          ag.addColorStop(0.5, rgba(tone, auraAlpha * 0.35));
          ag.addColorStop(1, rgba(tone, 0));
          ctx.fillStyle = ag;
          ctx.beginPath();
          ctx.arc(x, y, r * auraScale, 0, Math.PI * 2);
          ctx.fill();
        }

        // Changed / live-DAG / selected crisp halo rings
        if (isLive) {
          ctx.strokeStyle = rgba(pal.accent, 0.78);
          ctx.lineWidth = 1.4 * sqrtInvK;
          ctx.setLineDash([3 * sqrtInvK, 2.5 * sqrtInvK]);
          ctx.beginPath();
          ctx.arc(x, y, r + 5.2, 0, Math.PI * 2);
          ctx.stroke();
          ctx.setLineDash([]);
        }
        if (node.changed && !isDim) {
          ctx.strokeStyle = rgba(pal.warn, 0.88);
          ctx.lineWidth = 1.5 * sqrtInvK;
          ctx.beginPath();
          ctx.arc(x, y, r + 3.1, 0, Math.PI * 2);
          ctx.stroke();
        }
        if (isSel || isHov) {
          ctx.strokeStyle = rgba(tone, isSel ? 0.92 : 0.72);
          ctx.lineWidth = (isSel ? 1.85 : 1.35) * sqrtInvK;
          ctx.beginPath();
          ctx.arc(x, y, r + (isSel ? 4.8 + pulse * 1.4 : 3.6), 0, Math.PI * 2);
          ctx.stroke();
        }

        // Node body (soft rounded diamond for tests, luminous orb for production files)
        ctx.fillStyle = rgba(tone, bodyAlpha);
        if (node.is_test) {
          ctx.save();
          ctx.translate(x, y);
          ctx.rotate(Math.PI / 4);
          const s = r * 1.38;
          ctx.fill(roundedRectPath(-s * 0.5, -s * 0.5, s, s, Math.max(1.2, r * 0.28)));
          ctx.restore();
        } else {
          ctx.beginPath();
          ctx.arc(x, y, r, 0, Math.PI * 2);
          ctx.fill();
        }

        // Bright specular hot-core pinpoint for hubs & active nodes
        if (!isDim && (isSel || isHov || importance > 0.26 || role !== "idle")) {
          ctx.fillStyle = rgba(pal.light ? pal.bg : pal.ink, isSel ? 0.95 : 0.68);
          ctx.beginPath();
          ctx.arc(x, y, Math.max(1.2, r * (isSel ? 0.44 : 0.36)), 0, Math.PI * 2);
          ctx.fill();
        }
      }

      ctx.restore(); // end world transform

      // 8. Screen-space collision-culled typography (ZERO overlapping labels!)
      const candidates: LabelCandidate[] = [];
      ctx.font = `500 11px ${pal.fontMono}`;

      const pushNodeLabel = (
        p: PositionedNode,
        kind: LabelCandidate["kind"],
        priority: number,
        fontPx: number,
      ) => {
        const sx = p.x * cur.k + cur.x;
        const sy = p.y * cur.k + cur.y + p.r * cur.k + fontPx * 0.72 + 4;
        const w = p.node.name.length * (fontPx * 0.62) + (kind === "selected" ? 14 : 4);
        const halfW = w * 0.5;
        if (
          kind !== "selected" &&
          (sx - halfW < 8 || sx + halfW > size.w - 8 || sy < 14 || sy > size.h - 44)
        ) {
          return;
        }
        const clampedX = Math.max(halfW + 8, Math.min(size.w - halfW - 8, sx));
        candidates.push({
          id: p.node.path,
          text: p.node.name,
          x: clampedX,
          y: Math.max(16, Math.min(size.h - 44, sy)),
          width: w,
          height: fontPx + (kind === "selected" ? 7 : 3),
          priority,
          kind,
        });
      };

      const seenLabel = new Set<string>();
      const tryAdd = (p: PositionedNode | undefined, kind: LabelCandidate["kind"], prio: number, fontPx = 11) => {
        if (!p || !visiblePaths.has(p.node.path) || seenLabel.has(p.node.path)) return;
        seenLabel.add(p.node.path);
        pushNodeLabel(p, kind, prio, fontPx);
      };

      if (selectedPath) tryAdd(layout.byPath.get(selectedPath), "selected", 10_000, 12);
      if (hovered && hovered !== selectedPath) tryAdd(layout.byPath.get(hovered), "hover", 9_000, 11.5);

      if (focusSets) {
        for (const path of focusSets.cochange) tryAdd(layout.byPath.get(path), "neighbor", 4_500, 11);
        for (const path of focusSets.importedBy) {
          const p = layout.byPath.get(path);
          if (p) tryAdd(p, "neighbor", 3_500 + p.node.imported_by_count * 4, 10.5);
        }
        for (const path of focusSets.imports) {
          const p = layout.byPath.get(path);
          if (p) tryAdd(p, "neighbor", 3_200 + p.node.imported_by_count * 4, 10.5);
        }
      }

      for (const p of rankedVisible) {
        if (p.node.changed || activePaths.has(p.node.path)) {
          tryAdd(p, "changed", 2_400 + p.node.imported_by_count * 3, 10.5);
        }
      }

      const hubCap = cur.k >= 1.25 ? 55 : cur.k >= 0.8 ? 34 : 22;
      for (let i = 0; i < Math.min(rankedVisible.length, hubCap); i++) {
        const p = rankedVisible[i];
        tryAdd(p, "hub", 1_000 + p.node.imported_by_count * 2 + p.node.rank * 400 - i, 10.5);
      }

      // Quiet uppercase module sector markers when zoomed out (placed only in free space!)
      if (!traceMode && cur.k < 1.15) {
        const visibleGroups = new Set<string>();
        for (const p of visibleNodes) visibleGroups.add(p.node.group);
        for (const cl of layout.clusters.slice(0, 12)) {
          if (!visibleGroups.has(cl.name) || cl.count < 4) continue;
          const sx = cl.x * cur.k + cur.x;
          const sy = (cl.y - cl.r * 0.82) * cur.k + cur.y;
          if (sx < 40 || sx > size.w - 40 || sy < 24 || sy > size.h - 44) continue;
          candidates.push({
            id: `cluster:${cl.name}`,
            text: cl.name.toUpperCase(),
            x: sx,
            y: sy,
            width: cl.name.length * 6.4 + 10,
            height: 14,
            priority: 220 + cl.count,
            kind: "cluster",
          });
        }
      }

      const labelBudget = Math.max(12, Math.min(26, Math.round((size.w * size.h) / 26000)));
      const placed = placeNonOverlappingLabels(candidates, labelBudget, 12, 8);

      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      for (const lbl of placed) {
        if (lbl.kind === "cluster") {
          ctx.font = `600 9.5px ${pal.fontSans}`;
          ctx.fillStyle = rgba(pal.quiet, pal.light ? 0.62 : 0.56);
          ctx.fillText(lbl.text, lbl.x, lbl.y);
          continue;
        }
        if (lbl.kind === "selected" || lbl.kind === "hover") {
          ctx.font = `600 11.5px ${pal.fontMono}`;
          const tw = ctx.measureText(lbl.text).width;
          const bw = tw + 14;
          const bh = 20;
          const pill = roundedRectPath(lbl.x - bw * 0.5, lbl.y - bh * 0.5, bw, bh, 5);
          ctx.fillStyle = rgba(pal.pop, 0.94);
          ctx.fill(pill);
          ctx.strokeStyle = rgba(lbl.kind === "selected" ? pal.accent : pal.lineStrong, 0.85);
          ctx.lineWidth = 1;
          ctx.stroke(pill);
          ctx.fillStyle = rgba(pal.ink, 1);
          ctx.fillText(lbl.text, lbl.x, lbl.y + 0.5);
          continue;
        }
        const isHi = lbl.kind === "neighbor" || lbl.kind === "changed";
        ctx.font = `${isHi ? 500 : 400} 10.5px ${pal.fontMono}`;
        ctx.lineJoin = "round";
        ctx.lineWidth = 3.4;
        ctx.strokeStyle = rgba(pal.bg, 0.92);
        ctx.strokeText(lbl.text, lbl.x, lbl.y);
        ctx.fillStyle = rgba(isHi ? pal.ink : pal.body, isHi ? 0.95 : activePath ? 0.56 : 0.82);
        ctx.fillText(lbl.text, lbl.x, lbl.y);
      }

      ctx.restore();

      const shouldAnimate =
        !document.hidden &&
        (moving || (!reducedMotion && (Boolean(selectedPath) || photonList.length > 0)));
      if (shouldAnimate) {
        raf = window.requestAnimationFrame(paint);
      }
    };

    raf = window.requestAnimationFrame(paint);
    const onVis = () => {
      if (!document.hidden && !raf) {
        lastTs = performance.now();
        raf = window.requestAnimationFrame(paint);
      }
    };
    document.addEventListener("visibilitychange", onVis);
    return () => {
      window.cancelAnimationFrame(raf);
      document.removeEventListener("visibilitychange", onVis);
    };
  }, [
    size.w,
    size.h,
    layout,
    visibleNodes,
    visiblePaths,
    renderedEdges,
    cochangeArcs,
    rankedVisible,
    selectedPath,
    hovered,
    activePath,
    activePaths,
    focusSets,
    traceMode,
    paletteTick,
    settledTf,
  ]);

  const onWheel = useCallback((e: RWE<HTMLDivElement>) => {
    e.preventDefault();
    const rect = e.currentTarget.getBoundingClientRect();
    const mx = e.clientX - rect.left;
    const my = e.clientY - rect.top;
    const factor = e.deltaY < 0 ? 1.14 : 0.88;
    const prev = targetTf.current;
    const k = Math.max(0.22, Math.min(3.8, prev.k * factor));
    const scale = k / prev.k;
    const next = { x: mx - (mx - prev.x) * scale, y: my - (my - prev.y) * scale, k };
    applyCamera(next, true);
  }, [applyCamera]);

  const onPointerDown = useCallback((e: RPE<HTMLCanvasElement>) => {
    e.currentTarget.setPointerCapture(e.pointerId);
    drag.current = {
      sx: e.clientX,
      sy: e.clientY,
      ox: renderTf.current.x,
      oy: renderTf.current.y,
      moved: false,
    };
  }, []);

  const onPointerMove = useCallback(
    (e: RPE<HTMLCanvasElement>) => {
      const rect = e.currentTarget.getBoundingClientRect();
      const cur = drag.current;
      if (cur) {
        const dx = e.clientX - cur.sx;
        const dy = e.clientY - cur.sy;
        if (Math.hypot(dx, dy) > 3) cur.moved = true;
        const next = { x: cur.ox + dx, y: cur.oy + dy, k: renderTf.current.k };
        applyCamera(next, true);
        return;
      }
      const hit = hitTest(e.clientX - rect.left, e.clientY - rect.top);
      const nextHov = hit?.node.path ?? null;
      setHovered((prev) => (prev === nextHov ? prev : nextHov));
    },
    [applyCamera, hitTest],
  );

  const onPointerUp = useCallback(
    (e: RPE<HTMLCanvasElement>) => {
      const cur = drag.current;
      drag.current = null;
      if (!cur || cur.moved) return;
      const rect = e.currentTarget.getBoundingClientRect();
      const hit = hitTest(e.clientX - rect.left, e.clientY - rect.top);
      if (hit) onSelect(hit.node.path);
    },
    [hitTest, onSelect],
  );

  const onDoubleClick = useCallback(
    (e: RME<HTMLCanvasElement>) => {
      const rect = e.currentTarget.getBoundingClientRect();
      const hit = hitTest(e.clientX - rect.left, e.clientY - rect.top);
      if (!hit) return;
      onSelect(hit.node.path);
      const nextK = Math.max(targetTf.current.k * 1.35, 1.3);
      applyCamera({ x: size.w * 0.5 - hit.x * nextK, y: size.h * 0.5 - hit.y * nextK, k: Math.min(3.2, nextK) }, false);
    },
    [hitTest, onSelect, applyCamera, size.w, size.h],
  );

  const zoomStep = (factor: number) => {
    const prev = targetTf.current;
    const k = Math.max(0.22, Math.min(3.8, prev.k * factor));
    const scale = k / prev.k;
    const cx = size.w * 0.5;
    const cy = size.h * 0.5;
    applyCamera({ x: cx - (cx - prev.x) * scale, y: cy - (cy - prev.y) * scale, k }, false);
  };

  const hoverNode: CodeGraphNode | null = hovered ? layout.byPath.get(hovered)?.node ?? null : null;

  return (
    <div ref={hostRef} className="cg-canvas-wrap" data-testid="codegraph-canvas" onWheel={onWheel}>
      <canvas
        ref={canvasRef}
        className={`cg-canvas${hovered ? " pointing" : ""}`}
        style={{ width: size.w, height: size.h }}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={() => {
          drag.current = null;
        }}
        onPointerLeave={() => setHovered(null)}
        onDoubleClick={onDoubleClick}
        role="img"
        aria-label={t("cg.canvasAria")}
      />

      {/* Lightweight accessible hit targets for keyboard navigation & search matches */}
      <div className="cg-hit-layer" aria-hidden="false">
        {hotspotNodes.map((p) => {
          const sx = p.x * settledTf.k + settledTf.x;
          const sy = p.y * settledTf.k + settledTf.y;
          if (sx < -24 || sx > size.w + 24 || sy < -24 || sy > size.h + 24) return null;
          const hitSize = Math.max(20, Math.min(40, Math.round(p.r * settledTf.k * 2.4)));
          return (
            <button
              key={p.node.path}
              type="button"
              className="cg-hit-btn"
              data-cg-node={p.node.path}
              data-testid={`cg-node-${p.node.name}`}
              aria-label={p.node.path}
              style={{
                left: `${sx.toFixed(1)}px`,
                top: `${sy.toFixed(1)}px`,
                width: `${hitSize}px`,
                height: `${hitSize}px`,
              }}
              onClick={() => onSelect(p.node.path)}
              onMouseEnter={() => setHovered(p.node.path)}
              onMouseLeave={() => setHovered((cur) => (cur === p.node.path ? null : cur))}
            />
          );
        })}
      </div>

      {/* Hover quick card (bottom-left above micro-legend) */}
      {hoverNode && hoverNode.path !== selectedPath && (
        <div className="cg-hover-card" role="status">
          <div className="cg-hover-path">{hoverNode.path}</div>
          <div className="cg-hover-meta">
            {t("cg.hoverMeta", {
              imp: hoverNode.imports_count,
              by: hoverNode.imported_by_count,
              sym: hoverNode.symbol_count,
            })}
          </div>
        </div>
      )}

      {/* Unobtrusive bottom-left micro-legend (keeps top of galaxy completely unobstructed) */}
      <div className="cg-legend" aria-hidden="true">
        <span className="cg-leg-item"><i className="cg-leg-dot in" />{t("cg.legIn")}</span>
        <span className="cg-leg-item"><i className="cg-leg-dot out" />{t("cg.legOut")}</span>
        <span className="cg-leg-item"><i className="cg-leg-dot co" />{t("cg.legCochange")}</span>
        <span className="cg-leg-item"><i className="cg-leg-dot chg" />{t("cg.legChanged")}</span>
      </div>

      {/* Sleek vertical zoom stack (bottom-right) */}
      <div className="cg-zoom" role="group" aria-label={t("cg.zoomAria")}>
        <button type="button" className="cg-zbtn" onClick={() => zoomStep(1.25)} title={t("cg.zoomIn")} aria-label={t("cg.zoomIn")}>+</button>
        <button type="button" className="cg-zbtn" onClick={() => zoomStep(0.8)} title={t("cg.zoomOut")} aria-label={t("cg.zoomOut")}>−</button>
        <button type="button" className="cg-zbtn cg-zbtn-fit" onClick={fit} title={t("cg.zoomFit")} aria-label={t("cg.zoomFit")} data-testid="cg-zoom-fit">
          {t("cg.fit")}
        </button>
      </div>
    </div>
  );
}
