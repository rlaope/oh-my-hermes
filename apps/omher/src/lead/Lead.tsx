import { useContext, useRef, type ReactNode } from "react";
import { getDraft, setDraft } from "../app/drafts";
import { useNow } from "../elsewhere/useNow";
import { t } from "../i18n";
import { validLeadBot } from "../layout/layoutConfig";
import { matchesSearch } from "../lib/textMatch";
import { getStore, selectSidebarBots, useStore } from "../state/store";
import { StatusGlyph } from "../threads/StatusGlyph";
import { AV, Avatar } from "../ui";
import { spaceKey } from "./model";
import { LeadContext, type Lane, type Lead } from "./useLead";
import "./lead.css";

const labels = { needs_you: "threads.ov.needsCount", running: "space.sumRunning", failed: "space.sumFailed", done: "space.sumDone" } as const;
const time = (ts: number) => new Date(ts * 1000).toTimeString().slice(0, 5);

function Track({ lead, id, space = false }: { lead: Lead; id: string; space?: boolean }) {
  const key = space ? "untrackedSpaces" : "untrackedBots";
  const list = lead.prefs[key];
  const off = list.includes(id);
  const label = t(off ? "lead.track" : "lead.stop");
  return <button type="button" title={label} aria-label={label} className="lead-track"
    disabled={!off && (list.length >= (space ? 128 : 64) || (!space && !validLeadBot(id)))}
    onClick={() => lead.save({ [key]: off ? list.filter(x => x !== id) : [...list, id] })}>
    {off ? t("lead.off") : "−"}
  </button>;
}

export function LeadHome({ lead }: { lead: Lead }) {
  const summary = lead.counts.map(({ status, n }) => t(labels[status], { n })).join(" · ") || t("lead.quiet");
  return <>
    <button type="button" data-testid="lead-home" className="lead-home" onClick={lead.close}>
      <Avatar bot={lead.name} size={AV.md} />
      <span><b>{t("lead.home")} · @{lead.name}</b><small title={summary}>{summary}</small></span>
    </button>
    {lead.failed && <div role="alert">{t("lead.saveError")}</div>}
  </>;
}

export function LeadList({ lead, needle }: { lead: Lead; needle: string }) {
  const s = useStore();
  const now = useNow(lead.lanes.some(l => l.status === "running"));
  const bots = selectSidebarBots(s);
  return <nav className="lead-list" data-testid="lead-list" aria-label={t("lead.home")}>
    <button type="button" data-lead-go="" onClick={() => lead.openBoard()}>{t("layout.viewKanban")}</button>
    {lead.spaces.map(space => {
      const id = spaceKey(space.id);
      const off = lead.prefs.untrackedSpaces.includes(id);
      const threads = space.threads.filter(e => !needle || matchesSearch(needle, space.name, e.row.title, e.bot.name));
      const tasks = lead.lanes.filter(l => l.task && l.project === id && matchesSearch(needle, space.name, l.title, l.bot));
      if (needle && !threads.length && !tasks.length && !matchesSearch(needle, space.name)) return null;
      return <section key={space.id} data-muted={off}>
        <div className="lead-line">
          <button type="button" data-lead-go="" onClick={() => s.openSpace(space.id)}><b>{space.name}</b></button>
          <Track lead={lead} id={id} space />
        </div>
        {tasks.map(l => <LaneLink key={l.task} lead={lead} lane={l} />)}
        {threads.map(({ bot, row, key, status, startedAtMs }) => {
          const live = !off && lead.tracked.has(bot.name);
          return <button key={key} type="button" className="lead-thread" data-lead-go=""
            aria-current={s.ui.thread === row.thread && s.selectedBot === bot.name || undefined}
            onClick={() => void s.openThread(bot.name, row.thread)}>
            {live && <StatusGlyph status={status} />}
            <span>{row.title || t("thread.untitled")}</span>
            {bots.length > 1 && <small>@{bot.name}</small>}
            {live && startedAtMs && <small>{t("lead.minutes", { n: Math.max(0, Math.floor((now - startedAtMs) / 60000)) })}</small>}
          </button>;
        })}
      </section>;
    })}
    {bots.length > 1 && <section>
      {bots.filter(b => matchesSearch(needle, b.name, b.display_name)).map(bot => <div key={bot.name} className="lead-line" data-muted={lead.prefs.untrackedBots.includes(bot.name)}>
        <button type="button" data-lead-go="" data-testid={`bot-${bot.name}`} onClick={() => void s.selectBot(bot.name)}>
          <Avatar bot={bot.name} size={AV.sm} /><span>@{bot.name}{bot.host && ` · ${bot.host.label}`}</span>
        </button>
        <Track lead={lead} id={bot.name} />
      </div>)}
    </section>}
  </nav>;
}

export function LeadStrip({ lead }: { lead: Lead }) {
  return <div className="lead-strip" data-testid="lead-strip">
    <b>{t("lead.title")} · @{lead.name}</b>
    {lead.counts.map(({ status, n }) => <button type="button" key={status} onClick={() => lead.openBoard(status)}>
      <StatusGlyph status={status} />{t(labels[status], { n })}
    </button>)}
    {!lead.counts.length && <span>{t("lead.quiet")}</span>}
  </div>;
}

function LaneLink({ lane, lead }: { lane: Lane; lead: Lead }) {
  return <button type="button" className="lead-lane" data-lead-go="" onClick={() => lead.open(lane)}>
    <StatusGlyph status={lane.status} /><span>{lane.title}</span>
    {(lane.task || lane.thread) && <small>@{lane.bot}</small>}
  </button>;
}

export function LeadBoard({ lead }: { lead: Lead }) {
  const lane = lead.selected;
  const lanes = lead.lanes.filter(l => !lead.filter || l.status === lead.filter);
  return <div className="lead-board" data-testid="lead-board">
    <button type="button" onClick={() => lead.openBoard()}>{t("layout.viewKanban")}</button>
    {lane ? <article>
      <small>{lane.project} · @{lane.bot} · {lane.task}</small>
      <h3><StatusGlyph status={lane.status} /> {lane.title}</h3>
      <p>{lane.context}</p>
      {!!lane.ts && <time>{time(lane.ts)}</time>}
    </article> : lanes.length ? lanes.map(l => <LaneLink key={JSON.stringify([l.bot, l.thread, l.task])} lane={l} lead={lead} />)
      : <p>{t("lead.quiet")}</p>}
  </div>;
}

export function LeadUpdates({ before }: { before: string | null }) {
  const lead = useContext(LeadContext);
  if (!lead) return null;
  const rows = lead.groups.get(before);
  return <>
    {rows && <details className="lead-digest" data-testid="lead-digest">
      <summary>{t("lead.away", { n: rows.length })} · {time(rows[0]!.ts)}–{time(rows[rows.length - 1]!.ts)}</summary>
      {rows.map((l, i) => <LaneLink key={JSON.stringify([l.bot, l.thread, l.task, l.ts, i])} lane={l} lead={lead} />)}
    </details>}
    {!before && lead.briefs.map(l => <article className="lead-brief" key={l.task} data-testid="lead-brief">
      <small>{t("ss.needsYou")} · {l.project} · @{l.bot}</small>
      <b>{l.title}</b>
      {l.context && <p>{l.context}</p>}
      <button type="button" onClick={() => lead.open(l)}>{t("lead.lane")}</button>
      <button type="button" onClick={() => {
        const draft = getDraft(lead.name);
        const state = getStore().getState();
        if (!draft && !state.replyTo[lead.name] && !state.chats[lead.name]?.target) setDraft(lead.name, `${l.project} · ${l.task}: `);
        lead.close();
      }}>{t("mr.reply")}</button>
    </article>)}
  </>;
}

export function LeadPeek({ lead, children }: { lead: Lead; children: ReactNode }) {
  const s = useStore();
  const ref = useRef<HTMLElement>(null);
  const bot = s.bots.find(b => b.name === s.selectedBot);
  const chat = s.ui.view === "chat" && !lead.showBoard && bot;
  const width = lead.prefs.peekWidth;
  return <aside ref={ref} className="peek-col" data-testid="lead-peek" style={{ width }} aria-label={t("lead.peek")}>
    <div className="lead-resize" role="separator" tabIndex={0} aria-label={t("lead.width")} aria-orientation="vertical"
      aria-valuemin={320} aria-valuemax={640} aria-valuenow={width}
      onKeyDown={e => {
        if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
        e.preventDefault();
        lead.save({ peekWidth: Math.max(320, Math.min(640, width + (e.key === "ArrowLeft" ? 16 : -16))) });
      }}
      onPointerDown={e => e.currentTarget.setPointerCapture(e.pointerId)}
      onPointerMove={e => {
        if (!e.currentTarget.hasPointerCapture(e.pointerId) || !ref.current) return;
        const next = Math.round(ref.current.getBoundingClientRect().right - e.clientX);
        ref.current.style.width = `${Math.max(320, Math.min(640, next))}px`;
      }}
      onPointerUp={() => lead.save({ peekWidth: parseInt(ref.current!.style.width, 10) })} />
    <div className="lead-strip">
      <b>{t("lead.peek")}{chat && ` · @${chat.name}${chat.host ? ` · ${chat.host.label}` : ""}`}</b>
      {chat && chat.name !== lead.name && validLeadBot(chat.name) &&
        <button type="button" onClick={() => lead.save({ pinnedBot: chat.name })}>{t("lead.pin")}</button>}
      <button type="button" className="lead-close" onClick={lead.close} aria-label={t("page.close")}>{t("lead.close")}</button>
    </div>
    {children}
  </aside>;
}
