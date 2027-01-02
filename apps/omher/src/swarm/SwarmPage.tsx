import { useEffect, useRef, useState } from "react";
// The shared shell loads first. Each pane below refines it.
import "./swarm.css";
import { PageBack } from "../app/PageBack";
import { swarmDraftKey } from "../app/drafts";
import { t } from "../i18n";
import { useStore } from "../state/store";
import { IconButton, PanelIcon, PlusIcon, Spinner } from "../ui";
import { Flow } from "./Flow";
import { NewSwarm } from "./NewSwarm";
import { RunPanel } from "./RunPanel";
import { SwarmHistory } from "./SwarmHistory";
import { useSwarm } from "./useSwarm";

export function SwarmPage({target}: {target?: {run: string; ticket?: string; nonce: number}}) {
  const { bots } = useStore();
  const { run, history, busy, loading, open, readError, actionError, mutate } = useSwarm(target?.run, target?.nonce);
  const [selected, setSelected] = useState<{run: string; ticket: string}>();
  const [panel, setPanel] = useState(true);
  const main = useRef<HTMLDivElement>(null);
  const ticket = run && selected?.run === run.id ? run.tickets.find(t => t.id === selected.ticket) : undefined;
  useEffect(() => {
    if (!target) return;
    setSelected(target.ticket ? {run: target.run, ticket: target.ticket} : undefined);
    setPanel(true);
  }, [target?.run, target?.ticket, target?.nonce]);
  useEffect(() => {
    if (ticket) main.current?.querySelector<HTMLElement>('[aria-pressed="true"]')?.scrollIntoView({block:"nearest"});
  }, [ticket?.id, run?.id, target?.nonce]);
  const change = (id: string) => {
    setSelected(undefined);
    setPanel(true);
    void open(id);
  };
  const pick = (id: string) => {
    if (!run) return;
    setSelected(panel && id === ticket?.id ? undefined : {run: run.id, ticket: id});
    setPanel(true);
  };
  const show = (id: string) => {
    if (run) setSelected({run: run.id, ticket: id});
    setPanel(true);
  };
  const clear = () => {
    main.current?.querySelector<HTMLElement>('[aria-pressed="true"]')?.focus();
    setSelected(undefined);
  };
  return <div className="pg sw-page" data-testid="swarm-page">
    <header className="head pg-head" data-testid="header">
      <PageBack />
      <span className="head-title">{t("swarm.title")}</span>
      <div className="head-right">
        {history.length > 0 && <SwarmHistory runs={history} current={run?.id} busy={busy} open={change}/>}
        {run && <button type="button" className="sw-link sw-again" onClick={() => change("")} disabled={busy} data-testid="swarm-new">
          <PlusIcon />{t("swarm.new")}
        </button>}
        {run && <IconButton label={t("swarm.panel")} aria-expanded={panel} onClick={() => setPanel(!panel)}><PanelIcon /></IconButton>}
      </div>
    </header>
    {readError && <div className="sw-read" role="alert">{readError}
      <button className="sw-link" type="button" onClick={() => void open()} disabled={busy}>{t("plans.refresh")}</button>
    </div>}
    {actionError && <div className="sw-read" role="alert">{actionError}</div>}
    {loading && !run ? <Spinner /> : !run ? <NewSwarm {...{bots, busy, mutate}}/> : <div className="sw-space" data-panel={panel}>
      <div ref={main} className="sw-main">
        <Flow {...{run, bots, pick, show, mutate, busy}} selected={panel ? ticket?.id : undefined}/>
      </div>
      {panel && <RunPanel key={swarmDraftKey(run.id, ticket?.id)} {...{run, ticket, bots, busy, mutate, clear, pick}}/>}
    </div>}
  </div>;
}
