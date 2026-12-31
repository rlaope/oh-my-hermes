// Interactive SVG code dependency canvas for omher's Code Graph tab.
// Uses omher's solid-matte semantic design tokens (zero backdrop-filter, zero hardcoded hex).
import { useCallback, useEffect, useMemo, useRef, useState, type PointerEvent as RPE, type WheelEvent as RWE } from "react";
import type { CodeGraphEdge, CodeGraphNode } from "../lib/protocol";
import { t } from "../i18n";
import { computeImpactCone, type CodeGraphLayout, type PositionedNode } from "./layoutCodeGraph";

export interface CodeGraphCanvasProps {
  layout: CodeGraphLayout;
  edges: readonly CodeGraphEdge[];
  visiblePaths: ReadonlySet<string>;
  selectedPath: string | null;
  activePaths: ReadonlySet<string>;
  traceMode: boolean;
  onSelect: (path: string) => void;
  focusRequest: { path: string; seq: number } | null;
}

const CLUSTER_COLORS = [
  "var(--sp-1)",
  "var(--sp-2)",
  "var(--sp-3)",
  "var(--sp-4)",
  "var(--sp-5)",
  "var(--sp-0)",
];

function clusterTone(index: number): string {
  return CLUSTER_COLORS[index % CLUSTER_COLORS.length];
}

function edgePath(ax: number, ay: number, bx: number, by: number, curve = 0.14): string {
  const mx = (ax + bx) / 2;
  const my = (ay + by) / 2;
  const dx = bx - ax;
  const dy = by - ay;
  const cx = mx - dy * curve;
  const cy = my + dx * curve;
  return `M ${ax.toFixed(1)} ${ay.toFixed(1)} Q ${cx.toFixed(1)} ${cy.toFixed(1)} ${bx.toFixed(1)} ${by.toFixed(1)}`;
}

export function CodeGraphCanvas({
  layout,
  edges,
  visiblePaths,
  selectedPath,
  activePaths,
  traceMode,
  onSelect,
  focusRequest,
}: CodeGraphCanvasProps) {
  const hostRef = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ w: 680, h: 520 });
  const [tf, setTf] = useState({ x: 0, y: 0, k: 1 });
  const [hovered, setHovered] = useState<string | null>(null);
  const drag = useRef<{ sx: number; sy: number; ox: number; oy: number; moved: boolean } | null>(null);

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

  const fit = useCallback(() => {
    const visible = layout.nodes.filter((p) => visiblePaths.has(p.node.path));
    if (visible.length === 0) {
      setTf({ x: size.w / 2, y: size.h / 2, k: 1 });
      return;
    }
    let minX = Infinity;
    let minY = Infinity;
    let maxX = -Infinity;
    let maxY = -Infinity;
    for (const p of visible) {
      minX = Math.min(minX, p.x - p.r - 32);
      minY = Math.min(minY, p.y - p.r - 28);
      maxX = Math.max(maxX, p.x + p.r + 32);
      maxY = Math.max(maxY, p.y + p.r + 28);
    }
    const bw = Math.max(120, maxX - minX);
    const bh = Math.max(120, maxY - minY);
    const k = Math.max(0.28, Math.min(1.6, Math.min((size.w - 36) / bw, (size.h - 36) / bh)));
    const cx = (minX + maxX) / 2;
    const cy = (minY + maxY) / 2;
    setTf({ x: size.w / 2 - cx * k, y: size.h / 2 - cy * k, k });
  }, [layout, visiblePaths, size.w, size.h]);

  // Refit whenever the layout, visible filter set, or panel width class changes (docked <-> maximised)
  const widthBucket = Math.round(size.w / 140);
  const fitKey = `${layout.nodes.length}:${visiblePaths.size}:${traceMode ? "t" : "a"}:${widthBucket}`;
  const prevFitKey = useRef("");
  useEffect(() => {
    if (prevFitKey.current === fitKey && size.w > 0) return;
    prevFitKey.current = fitKey;
    fit();
  }, [fitKey, fit, size.w]);

  // Center canvas when user clicks an import/dependent/cochange link in the inspector
  useEffect(() => {
    if (!focusRequest) return;
    const target = layout.byPath.get(focusRequest.path);
    if (!target) return;
    setTf((prev) => {
      const nextK = Math.max(prev.k, 1.05);
      return { x: size.w / 2 - target.x * nextK, y: size.h / 2 - target.y * nextK, k: nextK };
    });
  }, [focusRequest, layout.byPath, size.w, size.h]);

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
    const cone = traceMode && selectedPath ? computeImpactCone(selectedPath, layout.nodes.map((p) => p.node), edges) : null;
    return { imports, importedBy, cochange, tests, cone };
  }, [activePath, activeNode, edges, traceMode, selectedPath, layout.nodes]);

  // Direct co-change links that are NOT already static import edges (the hidden coupling signal!)
  const cochangeArcs = useMemo(() => {
    if (!selectedPath) return [];
    const sel = layout.byPath.get(selectedPath);
    if (!sel) return [];
    const edgeSet = new Set<string>();
    for (const e of edges) {
      if (e.source === selectedPath) edgeSet.add(e.target);
      if (e.target === selectedPath) edgeSet.add(e.source);
    }
    const arcs: Array<{ from: PositionedNode; to: PositionedNode; count: number; untouched: boolean }> = [];
    for (const co of sel.node.cochange) {
      if (edgeSet.has(co.path)) continue;
      if (!visiblePaths.has(co.path)) continue;
      const partner = layout.byPath.get(co.path);
      if (!partner) continue;
      arcs.push({ from: sel, to: partner, count: co.count, untouched: sel.node.changed && !co.changed });
    }
    return arcs;
  }, [selectedPath, layout.byPath, edges, visiblePaths]);

  // Top hub paths always get labels at normal zoom so the map is immediately readable
  const hubLabels = useMemo(() => {
    const ranked = [...layout.nodes]
      .filter((p) => visiblePaths.has(p.node.path))
      .sort((a, b) => b.node.imported_by_count - a.node.imported_by_count || b.node.rank - a.node.rank);
    return new Set(ranked.slice(0, 14).map((p) => p.node.path));
  }, [layout.nodes, visiblePaths]);

  const onWheel = useCallback((e: RWE<SVGSVGElement>) => {
    e.preventDefault();
    const rect = e.currentTarget.getBoundingClientRect();
    const mx = e.clientX - rect.left;
    const my = e.clientY - rect.top;
    const factor = e.deltaY < 0 ? 1.14 : 0.88;
    setTf((prev) => {
      const k = Math.max(0.22, Math.min(3.4, prev.k * factor));
      const scale = k / prev.k;
      return { x: mx - (mx - prev.x) * scale, y: my - (my - prev.y) * scale, k };
    });
  }, []);

  const onPointerDown = useCallback((e: RPE<SVGSVGElement>) => {
    if ((e.target as HTMLElement).closest("[data-cg-node]")) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    drag.current = { sx: e.clientX, sy: e.clientY, ox: tf.x, oy: tf.y, moved: false };
  }, [tf.x, tf.y]);

  const onPointerMove = useCallback((e: RPE<SVGSVGElement>) => {
    const cur = drag.current;
    if (!cur) return;
    const dx = e.clientX - cur.sx;
    const dy = e.clientY - cur.sy;
    if (Math.hypot(dx, dy) > 3) cur.moved = true;
    setTf((prev) => ({ ...prev, x: cur.ox + dx, y: cur.oy + dy }));
  }, []);

  const onPointerUp = useCallback(() => {
    drag.current = null;
  }, []);

  const zoomStep = (factor: number) => {
    setTf((prev) => {
      const k = Math.max(0.22, Math.min(3.4, prev.k * factor));
      const scale = k / prev.k;
      const cx = size.w / 2;
      const cy = size.h / 2;
      return { x: cx - (cx - prev.x) * scale, y: cy - (cy - prev.y) * scale, k };
    });
  };

  const visibleNodes = useMemo(
    () => layout.nodes.filter((p) => visiblePaths.has(p.node.path)),
    [layout.nodes, visiblePaths],
  );

  const renderedEdges = useMemo(() => {
    const out: Array<{ key: string; a: PositionedNode; b: PositionedNode; role: "idle" | "out" | "in" | "dim" }> = [];
    for (const e of edges) {
      if (!visiblePaths.has(e.source) || !visiblePaths.has(e.target)) continue;
      const a = layout.byPath.get(e.source);
      const b = layout.byPath.get(e.target);
      if (!a || !b) continue;
      let role: "idle" | "out" | "in" | "dim" = "idle";
      if (activePath) {
        if (e.source === activePath) role = "out";
        else if (e.target === activePath) role = "in";
        else role = "dim";
      }
      out.push({ key: `${e.source}->${e.target}`, a, b, role });
    }
    // Paint highlighted edges on top of dimmed edges
    out.sort((x, y) => {
      const rank = (r: string) => (r === "dim" ? 0 : r === "idle" ? 1 : 2);
      return rank(x.role) - rank(y.role);
    });
    return out;
  }, [edges, visiblePaths, layout.byPath, activePath]);

  const hoverNode: CodeGraphNode | null = hovered ? layout.byPath.get(hovered)?.node ?? null : null;

  return (
    <div ref={hostRef} className="cg-canvas-wrap" data-testid="codegraph-canvas">
      <svg
        className="cg-svg"
        width={size.w}
        height={size.h}
        onWheel={onWheel}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={onPointerUp}
        role="img"
        aria-label={t("cg.canvasAria")}
      >
        <defs>
          <marker id="cg-arrow-out" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
            <path d="M 1 2 L 8 5 L 1 8 z" fill="var(--link)" />
          </marker>
          <marker id="cg-arrow-in" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
            <path d="M 1 2 L 8 5 L 1 8 z" fill="var(--ok)" />
          </marker>
        </defs>

        <g transform={`translate(${tf.x.toFixed(1)}, ${tf.y.toFixed(1)}) scale(${tf.k.toFixed(3)})`}>
          {/* Cluster boundary rings and package labels */}
          {!traceMode &&
            layout.clusters.map((cl) => {
              const hasVisible = visibleNodes.some((p) => p.node.group === cl.name);
              if (!hasVisible) return null;
              const tone = clusterTone(cl.groupIndex);
              return (
                <g key={cl.name} className="cg-cluster">
                  <circle cx={cl.x} cy={cl.y} r={cl.r} className="cg-cluster-ring" style={{ stroke: tone }} />
                  <text x={cl.x} y={cl.y - cl.r - 6} textAnchor="middle" className="cg-cluster-lbl" style={{ fill: tone }}>
                    {cl.name}
                  </text>
                </g>
              );
            })}

          {/* Static internal import edges */}
          {renderedEdges.map(({ key, a, b, role }) => (
            <path
              key={key}
              d={edgePath(a.x, a.y, b.x, b.y)}
              className={`cg-edge cg-edge-${role}`}
              markerEnd={role === "out" ? "url(#cg-arrow-out)" : role === "in" ? "url(#cg-arrow-in)" : undefined}
            />
          ))}

          {/* Non-import Git co-change coupling arcs */}
          {cochangeArcs.map((arc) => (
            <path
              key={`co:${arc.from.node.path}:${arc.to.node.path}`}
              d={edgePath(arc.from.x, arc.from.y, arc.to.x, arc.to.y, -0.22)}
              className={`cg-edge cg-edge-cochange${arc.untouched ? " untouched" : ""}`}
            />
          ))}

          {/* Nodes */}
          {visibleNodes.map((p) => {
            const { node, x, y, r, groupIndex } = p;
            const isSelected = node.path === selectedPath;
            const isHover = node.path === hovered;
            const isNeighbor =
              !!focusSets &&
              (focusSets.imports.has(node.path) ||
                focusSets.importedBy.has(node.path) ||
                focusSets.cochange.has(node.path) ||
                focusSets.tests.has(node.path));
            const dimmed = !!activePath && !isSelected && !isHover && !isNeighbor;
            const isChatActive = activePaths.has(node.path);
            const showLabel =
              isSelected ||
              isHover ||
              (activePath && isNeighbor) ||
              node.changed ||
              isChatActive ||
              tf.k >= 1.15 ||
              (!activePath && hubLabels.has(node.path));
            const tone = node.changed ? "var(--warn)" : node.is_test ? "var(--sp-3)" : clusterTone(groupIndex);

            return (
              <g
                key={node.path}
                data-cg-node={node.path}
                data-testid={`cg-node-${node.name}`}
                transform={`translate(${x.toFixed(1)}, ${y.toFixed(1)})`}
                className={`cg-node${isSelected ? " sel" : ""}${dimmed ? " dim" : ""}${node.changed ? " chg" : ""}${isChatActive ? " live" : ""}`}
                onClick={(e) => {
                  e.stopPropagation();
                  onSelect(node.path);
                }}
                onMouseEnter={() => setHovered(node.path)}
                onMouseLeave={() => setHovered((cur) => (cur === node.path ? null : cur))}
              >
                {isChatActive && <circle r={r + 5.5} className="cg-halo-live" />}
                {node.changed && <circle r={r + 3.5} className="cg-halo-changed" />}
                {isSelected && <circle r={r + 4.5} className="cg-halo-sel" />}
                {node.is_test ? (
                  <rect
                    x={-r * 0.86}
                    y={-r * 0.86}
                    width={r * 1.72}
                    height={r * 1.72}
                    rx={2.5}
                    className="cg-dot"
                    style={{ fill: isSelected ? "var(--accent)" : tone }}
                  />
                ) : (
                  <circle r={r} className="cg-dot" style={{ fill: isSelected ? "var(--accent)" : tone }} />
                )}
                {showLabel && (
                  <text y={r + 12} textAnchor="middle" className={`cg-lbl${isSelected || isHover ? " hi" : ""}`}>
                    {node.name}
                  </text>
                )}
              </g>
            );
          })}
        </g>
      </svg>

      {/* Legend chip (top-left) */}
      <div className="cg-legend" aria-hidden="true">
        <span className="cg-leg-item"><i className="cg-leg-dot in" />{t("cg.legIn")}</span>
        <span className="cg-leg-item"><i className="cg-leg-dot out" />{t("cg.legOut")}</span>
        <span className="cg-leg-item"><i className="cg-leg-dot co" />{t("cg.legCochange")}</span>
        <span className="cg-leg-item"><i className="cg-leg-dot chg" />{t("cg.legChanged")}</span>
      </div>

      {/* Hover quick card */}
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

      {/* Zoom controls (bottom-right) */}
      <div className="cg-zoom" role="group" aria-label={t("cg.zoomAria")}>
        <button type="button" className="cg-zbtn" onClick={() => zoomStep(1.22)} title={t("cg.zoomIn")} aria-label={t("cg.zoomIn")}>+</button>
        <button type="button" className="cg-zbtn" onClick={() => zoomStep(0.82)} title={t("cg.zoomOut")} aria-label={t("cg.zoomOut")}>−</button>
        <button type="button" className="cg-zbtn" onClick={fit} title={t("cg.zoomFit")} aria-label={t("cg.zoomFit")} data-testid="cg-zoom-fit">
          {t("cg.fit")}
        </button>
      </div>
    </div>
  );
}
