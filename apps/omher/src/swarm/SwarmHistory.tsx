import { useRef, useState } from "react";
import { shortTime } from "../app/time";
import { t } from "../i18n";
import { ChevronDown, Popover } from "../ui";
import { StateGlyph } from "./Flow";
import { goalTitle } from "./model";
import type { SwarmSummary } from "./types";

const glyph = (run: SwarmSummary) => run.paused ? "paused"
  : run.status === "done" || run.status === "cancelled" || run.status === "blocked" ? run.status : "running";

export function SwarmHistory({ runs, current, busy, open }: {
  runs: SwarmSummary[]; current?: string; busy: boolean; open: (id: string) => void;
}) {
  const [shown, setShown] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const first = useRef<HTMLButtonElement>(null);
  const at = Math.max(0, runs.findIndex(run => run.id === current));
  return <>
    <button ref={trigger} type="button" className="sw-link" aria-haspopup="dialog" aria-expanded={shown}
      aria-label={t("swarm.history")} data-testid="swarm-history" onClick={() => setShown(!shown)}>
      {t("term.history")}<ChevronDown/>
    </button>
    <Popover open={shown} anchor={trigger} initialFocus={first} width={340} maxHeight={420} label={t("swarm.history")}
      onClose={why => { setShown(false); if (why === "escape") trigger.current?.focus(); }}>
      <div className="sw-history" onBlur={e => {
        if (e.relatedTarget && !e.currentTarget.contains(e.relatedTarget) && e.relatedTarget !== trigger.current) setShown(false);
      }} onKeyDown={e => {
        if (e.key !== "ArrowUp" && e.key !== "ArrowDown") return;
        e.preventDefault();
        const items = Array.from(e.currentTarget.querySelectorAll("button"));
        const index = items.indexOf(e.target as HTMLButtonElement);
        items[(index + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length].focus();
      }}>
        {runs.map((run, i) => <button type="button" key={run.id} ref={i === at ? first : undefined} disabled={busy}
          aria-current={run.id === current || undefined} data-state={glyph(run)} title={run.goal}
          onClick={() => { setShown(false); trigger.current?.focus(); if (run.id !== current) open(run.id); }}>
          <StateGlyph state={glyph(run)}/>
          <span><strong>{goalTitle(run.goal)}</strong>
            <small><span>{run.paused ? t("swarm.paused") : t(`swarm.${run.status}`)}</span> · {shortTime(run.updated)}</small></span>
        </button>)}
      </div>
    </Popover>
  </>;
}
