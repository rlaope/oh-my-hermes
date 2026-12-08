// The omher Hermes character mark: follows the active colour set's diagonal gradient (--g-accent) on a rounded tile,
// or renders as an unboxed diagonal-gradient silhouette under the Amethyst theme (apps/omher/DESIGN.md).
import type { CSSProperties } from "react";
import glyph from "../assets/omher-mark-glyph.png";

export function OmherMark({ size = 20, className }: { size?: number; className?: string }) {
  const style = { width: size, height: size, "--omh-glyph": `url("${glyph}")` } as CSSProperties;
  return (
    <span className={className ? `ui-omh-mark ${className}` : "ui-omh-mark"} data-testid="omher-mark" style={style}>
      <img src={glyph} alt="" width={size} height={size} draggable={false} />
    </span>
  );
}
