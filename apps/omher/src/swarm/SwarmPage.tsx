import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { draftRevision, getDraft, onDraftChange, setDraft, swarmDraftKey } from "../app/drafts";
import { elapsed } from "../app/time";
import { useNow } from "../elsewhere/useNow";
import { useBoardMotion } from "./useBoardMotion";
import { PageBack } from "../app/PageBack";
import { locale, t } from "../i18n";
import { startKey, clearStart } from "./submission";
import { slots } from "../features";
import { SwarmResult } from "./SwarmResult";
import { composing } from "../lib/ime";
import type { Bot } from "../lib/protocol";
import { AttachCard } from "../peers/AttachCard";
import { getStore, useStore } from "../state/store";
import { ArrowLeft, ArrowUp, Avatar, IconButton, PanelIcon, PlusIcon, Spinner } from "../ui";
import { boardColumns, columnOf, missingMembers, pinTeam, type TeamDraft, emptyTeam, goalTitle, isFinished, MAX_TEAM, MAX_TEXT, members, progress, setRole,
  teamRole, validTeam, type Team, type TeamRole } from "./model";
import type { SwarmParams, SwarmRun, SwarmSummary, SwarmTicket } from "./types";
import { useSwarm } from "./useSwarm";
import "./swarm.css";

const runStatus = (r: SwarmSummary) => r.paused ? t("swarm.paused") : t(`swarm.${r.status}`);
const machine = (b: Bot) => b.host ? b.host.label || b.host.peer : t("swarm.local");
const caption = (bots: Bot[], name: string) => {
  const bot = bots.find(b => b.name === name);
  return bot ? (bot.display_name || bot.name) + " · " + machine(bot) : name;
};
type Mutate = (params: SwarmParams) => Promise<boolean>;

function Owner({ bots, name, compact }: { bots: Bot[]; name: string; compact?: boolean }) {
  const bot = compact && bots.find(b => b.name === name);
  if (bot) return <span className="sw-owner" title={caption(bots, name)}>
    <Avatar bot={name} size={26}/>
    <span className="sw-assignee">
      <span>{bot.display_name || name}</span>
      <small>{machine(bot)}</small>
    </span>
  </span>;
  return <span className="sw-owner" title={name}>
    <Avatar bot={name} size={20}/><span>{caption(bots, name)}</span>
  </span>;
}

function Roster({ bots, team, missing, change }: { bots: Bot[]; team: Team; missing: string[]; change: (next: Team) => void }) {
  const [ssh, setSsh] = useState(false);
  const [query, setQuery] = useState("");
  const selected = members(team);
  const [adding, setAdding] = useState(false);
  const AddBot = slots.addBot;
  const full = selected.length >= MAX_TEAM;
  const matches = (b: Bot) => [b.name, b.display_name, b.model, machine(b)].join(" ").toLowerCase().includes(query.trim().toLowerCase());
  return <div className="sw-roster">
    <div className="sw-row">
      <h2>{t("swarm.team")}</h2>
      <button type="button" className="sw-link" onClick={() => setSsh(true)}>{t("swarm.connect")}</button>
    </div>
    {bots.length < 2 ? <div className="sw-row sw-guide">
      <p>{t("swarm.needBots")}</p>
      {AddBot && <div>
        <button className="pg-btn" type="button" onClick={() => setAdding(true)}>{t("nav.addBot")}</button>
        {adding && <AddBot onClose={() => setAdding(false)} onSsh={() => setSsh(true)}/>}
      </div>}
    </div> : <p className="sw-guide">{t("swarm.teamHelp")}</p>}
    {ssh && <AttachCard seed={{}} onClose={() => setSsh(false)} />}
    {bots.length > MAX_TEAM && <input type="search" aria-label={t("nav.search")} placeholder={t("nav.search")}
      value={query} onChange={e => setQuery(e.target.value)} />}
    {missing.length > 0 && <button className="sw-link" onClick={() => change(missing.reduce((acc, n) => setRole(acc, n, "none"), team))}>
      {t("swarm.inactive")} · {missing.join(", ")}
    </button>}
    {bots.length > MAX_TEAM && !bots.some(matches) && <p className="sw-guide">{t("ab.noMatch", {q: query})}</p>}
    {full && <small role="status">{t("swarm.teamFull")}</small>}
    {bots.map(b => {
      const role = teamRole(team, b.name);
      if (role === "none" && bots.length > MAX_TEAM && !matches(b)) return null;
      return <label className="sw-member" key={b.name} data-active={role !== "none"}>
        <Avatar bot={b.name} size={28} />
        <span className="sw-person">
          <strong>{b.display_name || b.name}</strong>
          <small>{[machine(b), b.display_name && b.display_name !== b.name && b.name, b.model, b.running ? t("swarm.working") : b.status === "offline" && t("swarm.offline")].filter(Boolean).join(" · ")}</small>
        </span>
        <select disabled={missing.includes(b.name)} aria-label={t("swarm.role", {name: b.name})} value={role} data-testid={`swarm-role-${b.name}`}
          onChange={e => change(setRole(team, b.name, e.target.value as TeamRole))}>
          <option value="none">{t("swarm.none")}</option>
          <option value="lead" disabled={full && role === "none" && !team.lead}>{t("lead.title")}</option>
          <option value="worker" disabled={role === "none" && selected.length >= MAX_TEAM}>{t("swarm.worker")}</option>
          <option value="reviewer" disabled={full && role === "none" && !team.reviewer}>{t("swarm.reviewer")}</option>
        </select>
      </label>;
    })}
  </div>;
}

const glyphs = {
  pending: <circle cx="8" cy="8" r="5.5" strokeDasharray="2 2"/>,
  running: <><circle cx="8" cy="8" r="5.5"/><path d="M8 2.5a5.5 5.5 0 0 1 0 11Z" fill="currentColor"/></>,
  reviewing: <><circle cx="6.5" cy="6.5" r="4.5"/><path d="m10 10 4 4"/></>,
  done: <><circle cx="8" cy="8" r="6"/><path d="m5.5 8 1.7 1.7 3.6-3.6"/></>,
};

function LiveTime({ started }: { started?: number }) {
  const now = useNow(started != null, 1000);
  return <span className="sw-live">
    <span className="sw-spin" aria-hidden="true"/>
    {started != null && elapsed(now - started * 1000, true)}
  </span>;
}

export function Board({ run, bots, selected, pick }: {
  run: SwarmRun; bots: Bot[]; selected?: string; pick: (id: string) => void;
}) {
  const columnsRef = useBoardMotion(run.id);
  const {done, total} = progress(run.tickets);
  const plan = run.tickets.find(ticket => ticket.role === "plan" && ticket.status === "done");
  const active = !run.paused && !isFinished(run);
  const running = run.tickets.filter(ticket => ticket.status === "running").length;
  const label = active && run.status === "working" && running > 0
    ? running === 1 ? t("swarm.activeOne") : t("swarm.activeCount", {n: running})
    : runStatus(run);
  return <div className="sw-board" data-testid="swarm-board" data-status={run.paused ? "paused" : run.status}>
    <div className="sw-board-head">
      <div className="sw-title">
        <h2 title={run.goal}>{goalTitle(run.goal)}</h2>
        <div className="sw-faces">
          {run.bots.map(name => <span key={name} title={caption(bots, name)}><Avatar bot={name} size={25}/></span>)}
        </div>
      </div>
      <div className="sw-row">
        <small role="status" className="sw-progress-label">
          {(run.status !== "done" || !total) && <span>{label}</span>}
          {total > 0 && <span>{t("swarm.completedCount", { done, total })}</span>}
        </small>
        {plan && <button className="sw-link" type="button" aria-pressed={selected === plan.id}
          onClick={() => pick(plan.id)} data-testid="swarm-ticket-plan">
          <svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.35" strokeLinecap="round" aria-hidden="true">
            <path d="M6.5 4h7m-7 4h7m-7 4h7M2 4l.7.7L4 3.3M2 8l.7.7L4 7.3M2 12l.7.7L4 11.3"/>
          </svg>{t("swarm.plan")}
        </button>}
      </div>
      <div className="sw-track" key={run.id}
        role="progressbar" aria-label={t("swarm.progress")} aria-valuemin={0}
        aria-valuenow={total ? done : undefined} aria-valuemax={total || undefined}
        aria-valuetext={total ? t("swarm.completedCount", {done, total}) : label}>
        <span style={{ transform: `scaleX(${total ? done / total : 0})` }}/>
      </div>
    </div>
    <div className="sw-columns" ref={columnsRef} tabIndex={0} role="region" aria-label={t("swarm.title")}>
      {boardColumns(run.tickets).map(({id, cards}) => {
        const lane = t(`swarm.${id}`);
        return <section key={id} data-column={id} aria-label={lane}>
          <h3>
            <svg width="18" height="18" viewBox="0 0 16 16" fill="none" stroke="currentColor"
              strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{glyphs[id]}</svg>
            {lane}<small>{cards.filter(card => card.status !== "cancelled").length}</small>
          </h3>
          <div className="sw-cards" data-empty={!cards.length}>
            {cards.map(ticket => {
              const waits = ticket.depends.filter(dep => run.tickets.find(c => c.id === dep)?.status !== "done");
              const live = active && ticket.status === "running";
              const flag = ticket.status === "blocked" || ticket.status === "cancelled" ? ticket.status
                : run.paused && ticket.status === "running" ? "paused" : undefined;
              return <button type="button" className="sw-card" key={ticket.id} aria-pressed={ticket.id === selected}
                data-ticket={ticket.id} data-state={flag ?? (live ? "live" : ticket.status)}
                onClick={() => pick(ticket.id)} data-testid={`swarm-ticket-${ticket.id}`}>
                <span className="sw-card-meta">
                  {!flag && <span className="sw-compact-state">{lane}</span>}
                  {ticket.role === "work" && <small>{t("swarm.work")} {ticket.id}</small>}
                  {flag && <span>{t(`swarm.${flag}`)}</span>}
                  {live && <LiveTime started={ticket.started}/>}
                </span>
                <strong>{ticket.role === "work" ? ticket.title : t(`swarm.${ticket.role}`)}</strong>
                <Owner bots={bots} name={ticket.bot} compact/>
                {waits.length > 0 && ticket.status === "pending" && <small>{t("swarm.waits", { names: waits.map(dep => dep === "review" ? t("swarm.review") : dep).join(", ") })}</small>}
                {ticket.error && <span className="sw-alert">{ticket.error}</span>}
              </button>;
            })}
          </div>
        </section>;
      })}
    </div>
  </div>;
}

function Retry({run, ticket, bots, mutate, busy}: {run: SwarmRun; ticket: SwarmTicket; bots: Bot[]; mutate: Mutate; busy: boolean}) {
  const [bot, setBot] = useState(ticket.bot);
  return <div className="sw-row sw-retry">
    {ticket.role === "work" && run.bots.length > 2 && <select aria-label={t("swarm.reassign")} value={bot} onChange={e => setBot(e.target.value)}>
      {run.bots.slice(0, -1).map(name => <option key={name} value={name}>{caption(bots, name)}</option>)}
    </select>}
    <button type="button" className="pg-btn" disabled={busy} data-testid="swarm-retry"
      onClick={() => void mutate({action: "retry", run: run.id, ticket: ticket.id, ...(bot !== ticket.bot ? {assignee: bot} : {})})}>
      {t("graph.retry")}
    </button>
  </div>;
}

// Keep unsubmitted roles across navigation in this desktop, without persisting remote consent.
let unsentTeam = pinTeam(emptyTeam, []);

function Instructions({ run, ticket, bots, draft, missing, busy, mutate, clear, pick }: {
  run?: SwarmRun; ticket?: SwarmTicket; bots: Bot[]; draft: TeamDraft; missing: string[]; busy: boolean;
  mutate: Mutate; clear: () => void; pick: (id: string) => void;
}) {
  const team = draft.team;
  const sending = useRef(false);
  const [confirm, setConfirm] = useState(false);
  const scope = swarmDraftKey(run?.id, ticket?.id);
  const text = useSyncExternalStore(onDraftChange, () => getDraft(scope), () => "");
  const valid = !missing.length && validTeam(team, new Set(bots.map(b => b.name)));
  const ready = !busy && !run?.paused && !!text.trim() && (!!run || valid);
  const closed = run && isFinished(run);
  const readOnly = closed || ticket?.status === "done" || ticket?.status === "cancelled";
  const result = ticket ? ticket.result : run?.result;
  const report = run?.status === "done" && !!run.result;
  const heading = report ? t("swarm.result") : run ? t("swarm.scope") : t("swarm.new");
  const blocked = run?.tickets.find(item => item.status === "blocked");
  const retry = ticket?.status === "blocked" && run?.status === "blocked";
  const placeholder = run ? t("swarm.followup") : t("swarm.goal");
  const submit = async () => {
    if (!ready || readOnly) return;
    const revision = draftRevision(scope);
    let sent: boolean;
    if (run) {
      sent = await mutate({ action: "message", run: run.id, ...(ticket ? {ticket: ticket.id} : {}), text: text.trim() });
    } else {
      const names = members(team);
      if (sending.current) return;
      sending.current = true;
      try {
        const key = await startKey(text.trim(), names, draft.hosts);
        if (revision !== draftRevision(scope) || unsentTeam !== draft) {
          clearStart(key);
          return;
        }
        sent = await mutate({action: "start", text: text.trim(), bots: names, key});
        if (sent) clearStart(key);
      } finally {
        sending.current = false;
      }
    }
    if (sent && revision === draftRevision(scope)) setDraft(scope, "");
  };
  return <aside className="sw-side" data-testid="swarm-panel">
    <div className="sw-row sw-side-head">
        {ticket && <button className="sw-link" type="button" onClick={clear}><ArrowLeft />{heading}</button>}
        {!ticket && <strong>{heading}</strong>}
        {!ticket && report && <Owner bots={bots} name={run.bots[0]}/>}
        {run && !ticket && !closed && <button type="button" className="sw-link" disabled={busy}
          onClick={() => confirm ? void mutate({action:"cancel", run:run.id}).then(() => setConfirm(false)) : setConfirm(true)}>
          {confirm ? t("swarm.confirm") : t("swarm.cancel")}
        </button>}
        {confirm && !ticket && !closed && <button className="sw-link" type="button" onClick={() => setConfirm(false)}>{t("page.cancel")}</button>}
      </div>
    {run?.paused && <button type="button" className="pg-btn sw-resume" disabled={busy}
      onClick={() => void mutate({ action: "resume", run: run.id })}>{t("swarm.resume")}</button>}
    <div className="sw-context" key={report && !ticket ? "result" : "conversation"}>
      {run && !ticket && blocked && <button className="sw-attention" type="button" onClick={() => pick(blocked.id)}>
        {t("swarm.blocked")} · {blocked.title}
      </button>}
      {run && !ticket && !report && <p className="sw-user">{run.goal}</p>}
      {ticket && run && <>
        <h2>{ticket.role === "work" ? ticket.title : t(`swarm.${ticket.role}`)}</h2>
        <Owner bots={bots} name={ticket.bot}/>
        <div className="sw-row">
          <small>{run.paused && ticket.status === "running" ? t("swarm.paused") : t(`swarm.${columnOf(ticket)}`)}
            {ticket.attempt > 0 && <> · {t("swarm.attempt", { n: ticket.attempt })}</>}</small>
          {ticket.thread && <button className="sw-link" type="button" onClick={() => void getStore().actions.openThread(ticket.bot, ticket.thread!)}>
            {t("swarm.open")}
          </button>}
        </div>
        {ticket.error && <p className="sw-alert">{ticket.error}</p>}
        {ticket.description && <p>{ticket.description}</p>}
        {ticket.history?.map(prior => <details className="sw-attempt" key={prior.attempt}>
          <summary>{t("swarm.attempt", { n: prior.attempt })} · {caption(bots, prior.bot)}</summary>
          {prior.result && <p>{prior.result}</p>}
          {prior.error && <p className="sw-alert">{prior.error}</p>}
          {prior.thread && <button className="sw-link" type="button" onClick={() => void getStore().actions.openThread(prior.bot, prior.thread!)}>
            {t("swarm.open")}
          </button>}
        </details>)}
      </>}
      {!run && <>
        <p>{t("swarm.share")}</p>
        {members(team).map(name => {
          const role = teamRole(team, name);
          return <div className="sw-row sw-team" key={name}>
            <Owner bots={bots} name={name}/><small>{role === "lead" ? t("lead.title") : t(`swarm.${role}`)}</small>
          </div>;
        })}
      </>}
      {!ticket && run?.error && <p className="sw-alert">{run.error}</p>}
      {result && report && !ticket && <SwarmResult text={result} final/>}
      {report && !ticket && <details className="sw-more">
        <summary>{t("swarm.objective")}</summary><p>{run.goal}</p>
      </details>}
      {run?.messages.filter(msg => (msg.ticket || undefined) === ticket?.id).map((msg, i) => <p key={i} className="sw-user">{msg.text}</p>)}
      {result && (ticket || !report) && <SwarmResult text={result} final={ticket?.role === "synthesis" && ticket.status === "done"}/>}
    </div>
    {retry && run && <Retry key={ticket.attempt} {...{run, ticket, bots, mutate}} busy={busy || !!text.trim()}/>}
    {!readOnly && <form className="sw-compose" onSubmit={e => { e.preventDefault(); void submit(); }}>
      <textarea key={scope} aria-label={placeholder} placeholder={placeholder} rows={3} maxLength={MAX_TEXT}
        data-testid="swarm-input" value={text} onChange={e => { if (!run) clearStart(); setDraft(scope, e.target.value); }}
        onKeyDown={e => {
          if (e.key !== "Enter" || e.shiftKey || composing(e)) return;
          e.preventDefault();
          void submit();
        }}/>
      <div className="sw-row">
        <small>{retry && text.trim() ? t("swarm.retryHint") : ticket ? ticket.id + " · " + ticket.bot :
          run ? t("swarm.scope") : valid ? t("swarm.start") : t("swarm.choose")}</small>
        <button className="sw-send" type="submit" disabled={!ready} aria-label={run ? t("swarm.send") : t("swarm.start")}
          data-testid="swarm-send"><ArrowUp /></button>
      </div>
    </form>}
  </aside>;
}

export function SwarmPage({target}: {target?: {run: string; ticket?: string; nonce: number}}) {
  const { bots } = useStore();
  const { run, history, busy, loading, open, readError, actionError, mutate } = useSwarm(target?.run, target?.nonce);
  const [draft, setDraftTeam] = useState(() => unsentTeam);
  const team = draft.team;
  const missing = missingMembers(draft, bots);
  const [selected, setSelected] = useState<{run: string; ticket: string}>();
  const [panel, setPanel] = useState(true);
  const board = useRef<HTMLDivElement>(null);
  const ticket = run && selected?.run === run.id ? run.tickets.find(t => t.id === selected.ticket) : undefined;
  useEffect(() => {
    if (!target) return;
    setSelected(target.ticket ? {run: target.run, ticket: target.ticket} : undefined);
    setPanel(true);
  }, [target?.run, target?.ticket, target?.nonce]);
  useEffect(() => {
    if (ticket) board.current?.querySelector<HTMLElement>('[aria-pressed="true"]')?.scrollIntoView({block:"nearest"});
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
  const clear = () => {
    board.current?.querySelector<HTMLElement>('[aria-pressed="true"]')?.focus();
    setSelected(undefined);
  };
  const send: Mutate = async params => {
    const sent = await mutate(params);
    if (sent && params.action === "start" && unsentTeam === draft) {
      unsentTeam = pinTeam(emptyTeam, []);
      setDraftTeam(unsentTeam);
    }
    return sent;
  };
  return <div className="pg sw-page" data-testid="swarm-page">
    <header className="head pg-head" data-testid="header">
      <PageBack />
      <span className="head-title">{t("swarm.title")}</span>
      {history.length > 0 && <select aria-label={t("swarm.history")} disabled={busy} value={run?.id ?? ""} title={run?.goal}
        onChange={e => change(e.target.value)} data-testid="swarm-history">
        <option value="">{t("swarm.new")}</option>
        {history.map(item => <option key={item.id} value={item.id} title={item.goal}>
          {new Date(item.updated * 1000).toLocaleString(locale(), { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })} · {runStatus(item)}
          {item.id !== run?.id && " · " + goalTitle(item.goal)}
        </option>)}
      </select>}
      <div className="head-right">
        {run && <button type="button" className="sw-link sw-new" onClick={() => change("")} disabled={busy} data-testid="swarm-new">
          <PlusIcon />{t("swarm.new")}
        </button>}
        <IconButton label={t("swarm.panel")} aria-expanded={panel} onClick={() => setPanel(!panel)}><PanelIcon /></IconButton>
      </div>
    </header>
    {readError && <div className="sw-read" role="alert">{readError}
      <button className="sw-link" type="button" onClick={() => void open()} disabled={busy}>{t("plans.refresh")}</button>
    </div>}
    {actionError && <div className="sw-read" role="alert">{actionError}</div>}
    {loading && !run ? <Spinner /> : <div className="sw-space" data-panel={panel}>
      <div ref={board} className="sw-main">
        {run ? <Board {...{run, bots, pick}} selected={panel ? ticket?.id : undefined} />
          : <Roster {...{bots, team, missing}} change={next => {
            unsentTeam = pinTeam(next, bots, draft);
            setDraftTeam(unsentTeam);
            setPanel(true);
          }}/>}
      </div>
      {panel && <Instructions key={swarmDraftKey(run?.id, ticket?.id)} {...{run, ticket, bots, draft, missing, busy, clear, pick}} mutate={send}/>}
    </div>}
  </div>;
}
