/** One observer per timeline. React attaches this stable ref only to new rows and runs each cleanup on removal. */
export function timelineRowRef(resize: ResizeObserverCallback) {
  let observer: ResizeObserver | undefined;
  return (row: HTMLDivElement | null) => {
    if (!row || typeof ResizeObserver === "undefined") return;
    const ro = (observer ??= new ResizeObserver(resize));
    ro.observe(row);
    return () => ro.unobserve(row);
  };
}
