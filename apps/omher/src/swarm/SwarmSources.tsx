import { useEffect, useMemo, useState } from "react";
import { sourceName } from "../elsewhere/format";
import { t } from "../i18n";
import { useBoardOn } from "../items/blocked";
import { readBoard, useBoard } from "../items/board";
import type { KanbanTask } from "../lib/kanbanBoard";
import type { Away } from "../lib/protocol";
import { maskSecrets } from "../lib/secrets";
import { getStore, useStore } from "../state/store";
import type { ThreadRow } from "../threads/types";
import { ChatIcon, PlusIcon, SourceIcon } from "../ui";
import "./SwarmSources.css";

interface Source {
  key: string;
  source: string;
  title: string;
  meta: string;
  preview: string;
  draft: string;
  time: number;
}

// Only copy the summary shown in the picker, never a channel target, thread ID,
// stored message, raw coordinator payload or link hidden behind a label.
function summary(value?: string | null) {
  if (!value) return "";
  const text = maskSecrets(value).replace(/\s+/g, " ").trim();
  if (/^(?:OMH Swarm · |\x60\x60\x60|\{|\[\s*[{"])/i.test(text)) return "";
  return text.replace(/\b(?:[a-z][a-z0-9+.-]*:\/\/|www\.)\S+|\b(?:slack|discord|telegram):\S+/gi, "").trim();
}

const pending = ["ready", "todo", "triage", "scheduled"];
export function ticketSources(tasks: KanbanTask[]): Source[] {
  const rows: Source[] = [];
  for (const task of tasks) {
    if (!pending.includes(task.status) || task.completed_at != null || task.retry_pending ||
        task.lane === "running" || task.lane === "done" || ["running", "cancelled", "verified", "reported done"].includes(task.evidence)) continue;
    const title = summary(task.title);
    if (!title) continue;
    const id = summary(task.id);
    const status = task.status === "scheduled" ? t("swarm.scheduled") : task.status === "ready" ? t("kv.col.ready")
      : task.status === "triage" ? t("kv.col.triage") : t("kv.col.todo");
    const preview = summary(task.block_reason);
    rows.push({ key: task.id, source: "ticket", title, preview, time: task.updated_at ?? task.created_at ?? 0,
      meta: [status, summary(task.assignee), id].filter(Boolean).join(" · "),
      draft: [title, preview, id && "[" + id + "]"].filter(Boolean).join("\n") });
  }
  return rows.sort((a, b) => b.time - a.time);
}

const sourceLabel = (source: string) => source === "thread" ? t("origin.thread") : sourceName(source);
export function sessionSources(threads: ThreadRow[], away: Away[]): Source[] {
  const rows: Source[] = [];
  function add(source: string, key: string, time: number, name: string, excerpt?: string | null, place?: string | null) {
    const id = key.slice(key.indexOf(":") + 1);
    const visible = (text?: string | null) => text?.trim() === id ? "" : summary(text);
    const detail = visible(excerpt);
    const title = visible(name) || detail;
    if (!title) return;
    const room = visible(place);
    const meta = [sourceLabel(source), room !== title && room].filter(Boolean).join(" · ");
    const preview = detail === title ? "" : detail.slice(0, 160);
    rows.push({ source, key, time, title, preview, meta, draft: [title, preview, meta].filter(Boolean).join("\n") });
  }
  for (const row of threads) {
    if (row.pending || /^Swarm [a-f0-9]{8} · /.test(row.title)) continue;
    add("thread", "thread:" + row.thread, row.last ?? row.started_at, row.title, row.preview);
  }
  for (const row of away) {
    const source = /^[a-z][a-z0-9_-]*$/.test(row.source) && !Object.hasOwn(Object.prototype, row.source) ? row.source : "";
    add(source || "elsewhere", "away:" + row.id, row.last_active, (row.label !== row.id && row.label) || row.title || row.place || "", row.last_reply, row.place);
  }
  return rows.sort((a, b) => b.time - a.time);
}

export function SwarmSources({ onInsert, text = "" }: { onInsert: (text: string) => boolean; text?: string }) {
  const on = useBoardOn();
  const read = useBoard();
  const { bots, selectedBot, threads, elsewhere, conn, ui } = useStore();
  const [sessions, setSessions] = useState(false);
  const [chosen, setChosen] = useState("");
  const [source, setSource] = useState("");
  const [query, setQuery] = useState("");
  const [limit, setLimit] = useState(12);
  const [full, setFull] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [loading, setLoading] = useState(false);
  const bot = bots.find(b => b.name === chosen)?.name || bots.find(b => b.name === selectedBot)?.name || bots[0]?.name;
  useEffect(() => { if (on) void readBoard(); }, [on]);
  useEffect(() => {
    if (!sessions || !bot || conn !== "open") return;
    let active = true;
    const { loadThreads, loadElsewhere } = getStore().actions;
    setLoading(true);
    void Promise.allSettled([loadThreads(bot), loadElsewhere(bot)]).then(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [sessions, bot, conn, refresh]);

  const board = on && read?.omh === "ok" ? read.board : null;
  const tickets = useMemo(() => ticketSources(board?.state === "ok" ? board.tasks : []), [board, ui.lang]);
  const readable = sessions && bot && conn === "open";
  const local = readable ? threads[bot] : undefined;
  const away = readable ? elsewhere[bot] : undefined;
  const history = useMemo(() => sessionSources(local ?? [], away ?? []), [local, away, ui.lang]);
  const sources = [...new Set(history.map(row => row.source))];
  const activeSource = sources.includes(source) ? source : "";
  const rows = sessions ? history : tickets;
  const needle = query.trim().toLowerCase();
  const filtered = rows.filter(row => (!activeSource || activeSource === row.source) && (!needle ||
    [row.meta, row.title, row.preview].some(v => v.toLowerCase().includes(needle))));
  const unavailable = sessions ? !bot || conn !== "open" || (!loading && !local && !away)
    : !on || (read && board?.state !== "ok" && board?.state !== "no_board");
  const waiting = sessions ? readable && loading : on && !read;
  const empty = waiting ? t("plug.loading") : unavailable ? t(sessions ? "swarm.sessionError" : "kv.unavailable")
    : activeSource || needle ? t("find.none") : t(sessions ? "swarm.noSessions" : "swarm.noTickets");
  function reset() {
    setSource("");
    setQuery("");
    setLimit(12);
    setFull(false);
  }
  return <section className="sw-sources" data-testid="swarm-sources">
    <div className="sw-source-tabs">
      <button type="button" aria-pressed={!sessions} data-testid="swarm-sources-tickets"
        onClick={() => { setSessions(false); reset(); }}>{t("swarm.tickets")}{tickets.length > 0 && <small>{tickets.length}</small>}</button>
      <button type="button" aria-pressed={sessions} data-testid="swarm-sources-sessions"
        onClick={() => { setSessions(true); reset(); }}>{t("nav.sessions")}</button>
      <button type="button" aria-label={t("plans.refresh")} title={t("plans.refresh")} disabled={waiting || (sessions ? !bot || conn !== "open" : !on)}
        onClick={() => sessions ? setRefresh(n => n + 1) : void readBoard(true)}>
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
          <path d="M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7"/>
        </svg>
      </button>
    </div>
    {sessions && <div className="sw-source-filters">
      <select value={bot ?? ""} aria-label={t("nav.bots")} data-testid="swarm-source-bot"
        onChange={e => { setChosen(e.target.value); reset(); }}>
        {bots.map(b => <option key={b.name} value={b.name}>{b.display_name || b.name}{b.host && " · " + (b.host.label || b.host.peer)}</option>)}
      </select>
      <select value={activeSource} aria-label={t("plug.sheet.source")} data-testid="swarm-source-filter"
        onChange={e => { setSource(e.target.value); setLimit(12); }}>
        <option value="">{t("swarm.allSources")}</option>
        {sources.map(s => <option key={s} value={s}>{sourceLabel(s)}</option>)}
      </select>
    </div>}
    {(rows.length > 8 || query) && <input type="search" value={query} placeholder={t("nav.search")} aria-label={t("nav.search")}
      data-testid="swarm-source-search" onChange={e => { setQuery(e.target.value); setLimit(12); }}/>}
    {full && <p role="alert">{t("swarm.sourceFull")}</p>}
    {!filtered.length && <p role="status">{empty}</p>}
    {filtered.slice(0, limit).map(row => {
      const added = text.includes(row.draft);
      return <button key={row.key} type="button" className="sw-source" data-added={added} aria-disabled={added || undefined}
      data-testid={sessions ? "swarm-source-session" : "swarm-source-ticket"}
      title={t("swarm.useSource") + "\n" + row.draft} aria-label={t(added ? "swarm.added" : "swarm.useSource") + " · " + row.title + " · " + row.meta}
      onClick={() => { if (!added) setFull(!onInsert(row.draft)); }}>
      {sessions && (row.source === "thread" ? <ChatIcon/> : <SourceIcon source={row.source} size={15}/>)}
      <span><strong>{row.title}</strong>{row.preview && <span>{row.preview}</span>}<small>{row.meta}</small></span>
      {added ? <em>{t("swarm.added")}</em> : <PlusIcon/>}
    </button>;
    })}
    {filtered.length > limit && <button type="button" className="sw-link" onClick={() => setLimit(v => v + 12)}>{t("tasks.me.more")}</button>}
  </section>;
}
