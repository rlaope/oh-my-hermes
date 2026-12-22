import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";

/** A row that scrolls sideways on a phone says which of its ends has more past it: `data-more` "start", "end",
 *  "both" or nothing, and its CSS fades only those ends (a row scrolled to its end shows its last item whole).
 *  `dep`: what changes the row's items. */
export function useSideMore<T extends HTMLElement>(dep: unknown) {
  const ref = useRef<T>(null);
  const [more, setMore] = useState("");
  const measure = useCallback(() => {
    const el = ref.current;
    if (!el) return;
    const start = el.scrollLeft > 1;
    const end = el.scrollLeft + el.clientWidth < el.scrollWidth - 1;
    setMore(start && end ? "both" : start ? "start" : end ? "end" : "");
  }, []);
  useLayoutEffect(measure, [dep, measure]);
  useEffect(() => {
    window.addEventListener("resize", measure);
    return () => window.removeEventListener("resize", measure);
  }, [measure]);
  return { ref, "data-more": more || undefined, onScroll: measure };
}
