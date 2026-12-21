import { useEffect, useState } from "react";

const reduced = () => typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;

/** `on`, held true for `ms` after it turns false, so content can leave with its container's motion instead of in one
 *  frame. Under reduced motion it follows `on` at once. */
export function useLinger(on: boolean, ms: number): boolean {
  const [held, setHeld] = useState(on);
  useEffect(() => {
    if (on || reduced()) {
      setHeld(on);
      return;
    }
    const id = setTimeout(() => setHeld(false), ms);
    return () => clearTimeout(id);
  }, [on, ms]);
  return on || (held && !reduced());
}
