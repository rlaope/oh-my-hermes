/** A viewport-bound popover: prefer the requested side, flip when the other side has more room. */
export function popoverPosition(
  anchor: { left: number; top: number; bottom: number },
  width: number,
  height: number,
  viewport: { width: number; height: number },
  side: "top" | "bottom",
  cap = 320,
) {
  const edge = 8;
  const gap = 6;
  const above = Math.max(0, anchor.top - edge - gap);
  const below = Math.max(0, viewport.height - anchor.bottom - edge - gap);
  const top = side === "top" ? above >= height || above >= below : below < height && above > below;
  const maxHeight = Math.min(cap, top ? above : below);
  const shown = Math.min(height, maxHeight);
  return {
    left: Math.max(edge, Math.min(anchor.left, viewport.width - width - edge)),
    top: Math.max(edge, top ? anchor.top - gap - shown : anchor.bottom + gap),
    maxHeight,
  };
}
