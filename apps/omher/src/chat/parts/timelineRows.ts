import type { ReactNode } from "react";
import type { TimelineItem } from "../../state/store";

/** Keep the prefix's actual elements in the same keyed list as the live rows. Splitting the list
 *  into two components would remount messages when a turn ends or the insertion point moves.
 *  A delta replaces only the live activity. Check all other references, including the tail:
 *  a later answer can change an earlier progress note's face. */
export function timelineRows(turnId?: string, slotId?: string) {
  let previous: TimelineItem[] = [];
  let prefix: ReactNode[] = [];
  let end = 0;
  const live = (it: TimelineItem) => it.kind === "activity" && it.turn.id === turnId;
  return (items: TimelineItem[], render: (it: TimelineItem, i: number) => ReactNode[]): ReactNode[] => {
    if (items !== previous && (items.length !== previous.length ||
        items.some((it, i) => it !== previous[i] && !(i >= end && live(it) && live(previous[i]))))) {
      const at = items.findIndex((it) => live(it) || it.id === slotId);
      end = at < 0 ? items.length : at;
      prefix = items.slice(0, end).flatMap(render);
    }
    previous = items;
    if (end === items.length) return prefix;
    const rows = prefix.slice();
    for (let i = end; i < items.length; i++) rows.push(...render(items[i], i));
    return rows;
  };
}
