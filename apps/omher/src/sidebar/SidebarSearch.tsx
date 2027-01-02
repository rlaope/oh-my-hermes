import type { ReactNode } from "react";
import { t } from "../i18n";
import { activityLabel, type Assignment } from "../swarm/activity";

/** One shortcut next to search, even when Tasks is hidden. The board orders blocked tickets first. */
type ShortcutProps = {
  items: Assignment[];
  current: boolean;
  open: (run?: string, ticket?: string) => void;
};

export function SidebarSearch({children, localDesktop, ...shortcut}: ShortcutProps & {children: ReactNode; localDesktop: boolean}) {
  return <div className="search">
    {children}
    {localDesktop && <SwarmShortcut {...shortcut} />}
  </div>;
}

export function SwarmShortcut({ items, current, open }: ShortcutProps) {
  const first = items[0];
  const label = t("swarm.title");
  // A single bot may hold tickets in multiple swarms. Count live tickets, not bots or boards.
  const running = items.filter(item => item.status === "running").length;
  const count = running === 1 ? t("swarm.activeOne") : t("swarm.activeCount", { n: running });
  const blocked = first?.phase === "blocked";
  const detail = first && (blocked || (items.length === 1 && first.role !== "work")) ? activityLabel(first) : count;
  const title = [label, first && (blocked || items.length === 1) && activityLabel(first), running > 0 && count]
    .filter(Boolean).join(" · ");
  return (
    <button
      type="button"
      className="side-swarm"
      onClick={() => first ? open(first.run, first.phase === "blocked" ? first.id : undefined) : open()}
      aria-current={current ? "page" : undefined}
      aria-label={title}
      title={title}
      data-phase={first?.phase}
      data-testid="nav-swarm"
    >
      <svg width="15" height="15" viewBox="0 0 20 18" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true">
        <path d="M8.5 5.5 5 11.8m6.5-6.3 3.5 6.3m-8.5 2h7"/>
        <circle cx="10" cy="3.8" r="2.4"/><circle cx="4" cy="13.8" r="2.4"/><circle cx="16" cy="13.8" r="2.4"/>
      </svg>
      <span className="side-swarm-label">{first ? t("swarm.short") : label}</span>
      {first && <span className="side-swarm-state" data-phase={first.phase} role="status">{detail}</span>}
    </button>
  );
}
