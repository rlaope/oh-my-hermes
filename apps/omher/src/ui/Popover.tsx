import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode, type RefObject } from "react";
import { createPortal } from "react-dom";
import { popoverPosition } from "./popoverPosition";

/**
 * Anchored popover: render it inside a `position: relative` wrapper next to its trigger.
 * Closes on outside click and on Escape; `onClose` gets which one, so a trigger can take focus back on Escape.
 */
export function Popover({
  open,
  onClose,
  children,
  align = "right",
  side = "bottom",
  width = 248,
  className,
  label,
  anchor,
  maxHeight,
  initialFocus,
  id,
}: {
  open: boolean;
  onClose: (why: "escape" | "outside") => void;
  children: ReactNode;
  align?: "left" | "right";
  side?: "top" | "bottom";
  /** px, or any CSS width (e.g. a `min()` that keeps a menu inside the sidebar) */
  width?: number | string;
  className?: string;
  label?: string;
  /** Opt-in portal placement for triggers inside scrolling / clipped content. */
  anchor?: RefObject<HTMLElement | null>;
  /** Optional vertical cap (px) for portal-anchored popovers; defaults to 320. */
  maxHeight?: number;
  /** Element to focus once the popover is positioned and visible (portal popovers mount hidden until measured). */
  initialFocus?: RefObject<HTMLElement | null>;
  id?: string;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [position, setPosition] = useState<CSSProperties>({ visibility: "hidden" });
  const [positioned, setPositioned] = useState(false);
  useLayoutEffect(() => {
    if (!open || !anchor) {
      setPositioned(false);
      return;
    }
    const update = () => {
      const el = ref.current;
      const trigger = anchor.current;
      if (!el || !trigger) return;
      const a = trigger.getBoundingClientRect();
      const box = el.getBoundingClientRect();
      setPosition({
        position: "fixed", right: "auto", bottom: "auto",
        ...popoverPosition(a, box.width, el.scrollHeight + 2, { width: window.innerWidth, height: window.innerHeight }, side, maxHeight),
      });
      setPositioned(true);
    };
    update();
    const observer = new ResizeObserver(update);
    if (ref.current) observer.observe(ref.current);
    if (anchor.current) observer.observe(anchor.current);
    window.addEventListener("resize", update);
    window.addEventListener("scroll", update, true);
    return () => {
      observer.disconnect();
      window.removeEventListener("resize", update);
      window.removeEventListener("scroll", update, true);
    };
  }, [open, anchor, side, maxHeight]);
  useLayoutEffect(() => {
    if (!open || (anchor && !positioned)) return;
    initialFocus?.current?.focus();
  }, [open, anchor, positioned, initialFocus]);
  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => {
      const el = ref.current;
      const trigger = anchor?.current ?? el?.parentElement;
      if (el && trigger && !el.contains(e.target as Node) && !trigger.contains(e.target as Node)) onClose("outside");
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        onClose("escape");
      }
    };
    document.addEventListener("pointerdown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open, onClose, anchor]);
  if (!open) return null;
  const content = (
    <div
      ref={ref}
      id={id}
      role="dialog"
      aria-label={label}
      className={`ui-pop ui-pop-${side} ui-pop-${align}${className ? ` ${className}` : ""}`}
      style={{ width, ...(anchor ? position : {}) }}
    >
      {children}
    </div>
  );
  return anchor ? createPortal(content, document.body) : content;
}
