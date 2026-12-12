// Antigravity-inspired Overview card at the top of the Details tab: quick jumps (Review, Files, Terminal, Plugins)
// plus live summaries of Pull Requests, Background Tasks, and Artifacts derived purely from already-loaded state
// (zero extra bridge RPCs, preserving read-only panel invariants).
import { useMemo, useState } from "react";
import type { Bot } from "../lib/protocol";
import { subagentEnded, useStore } from "../state/store";
import { useSessions } from "../sessions/sessions";
import { isTerminalRec } from "../sessions/agents";
import { isLive, useBotRuns } from "../runs/live";
import { runName } from "../runs/format";
import { shownPrs, useThreadPrs } from "../threads/ThreadPrs";
import { threadKey } from "../threads/types";
import type { ThreadPr } from "../threads/prs";
import { splitMedia } from "../chat/parts/mediaLines";
import { openExternal } from "../lib/openExternal";
import { PrIcon } from "../ui/PrIcon";
import { t as tr } from "../i18n";

const SHOW_ROWS = 3;

const I = {
  width: 14,
  height: 14,
  viewBox: "0 0 24 24",
  fill: "none",
  stroke: "currentColor",
  strokeWidth: 1.8,
  strokeLinecap: "round" as const,
  strokeLinejoin: "round" as const,
  "aria-hidden": true as const,
};

interface BgTaskRow {
  id: string;
  label: string;
  live: boolean;
  kind: "run" | "subagent" | "terminal";
  onClick: () => void;
}

interface ArtifactRow {
  id: string;
  label: string;
  title: string;
  onClick: () => void;
}

const baseName = (p: string) => p.split(/[\\/]/).filter(Boolean).pop() ?? p;

export function DetailsOverview({ bot, onOpenSubagents }: { bot: Bot; onOpenSubagents: () => void }) {
  const s = useStore();
  const sess = useSessions();
  const { runs } = useBotRuns(bot.name);
  const threadPrs = useThreadPrs();
  const [allPrs, setAllPrs] = useState(false);
  const [allTasks, setAllTasks] = useState(false);
  const [allArtifacts, setAllArtifacts] = useState(false);

  const chat = s.chats[bot.name];
  const items = chat?.items;

  // Diff stats and terminal step count from already-loaded activity items in this chat
  const { added, removed, fileCount, termSteps } = useMemo(() => {
    let add = 0;
    let del = 0;
    let term = 0;
    const files = new Set<string>();
    for (const it of items ?? []) {
      if (it.kind !== "activity") continue;
      for (const st of it.turn.steps) {
        if (st.name === "terminal") term += 1;
        for (const d of st.diff ?? []) {
          add += d.added;
          del += d.removed;
          if (d.path) files.add(d.path);
        }
      }
    }
    return { added: add, removed: del, fileCount: files.size, termSteps: term };
  }, [items]);

  // Pull Requests mentioned in this bot's main chat or threads (deduped by URL)
  const prs = useMemo(() => {
    const seen = new Set<string>();
    const out: ThreadPr[] = [];
    const push = (list: readonly ThreadPr[]) => {
      for (const pr of list) {
        if (seen.has(pr.url)) continue;
        seen.add(pr.url);
        out.push(pr);
      }
    };
    push(shownPrs(items, undefined));
    for (const th of s.threads[bot.name] ?? []) {
      const thChat = s.chats[threadKey(bot.name, th.thread)];
      push(shownPrs(thChat?.items, threadPrs.get(bot.name, th.thread)));
    }
    return out;
  }, [bot.name, items, s.chats, s.threads, threadPrs]);

  // Background tasks: bot plans/runs, active/recent subagents, and running terminal sessions
  const tasks = useMemo<BgTaskRow[]>(() => {
    const out: BgTaskRow[] = [];
    for (const r of runs ?? []) {
      const live = isLive(r);
      const label = r.goal?.trim() || runName(r.id);
      out.push({
        id: `run:${r.id}`,
        label,
        live,
        kind: "run",
        onClick: () => s.openRun(r.id),
      });
    }
    const seenSub = new Set<string>();
    for (const it of [...(items ?? [])].reverse()) {
      if (it.kind !== "activity") continue;
      for (const f of it.turn.fanouts ?? []) {
        for (const sub of f.subs) {
          if (seenSub.has(sub.id)) continue;
          seenSub.add(sub.id);
          out.push({
            id: `sub:${sub.id}`,
            label: sub.goal?.trim() || sub.id,
            live: !subagentEnded(sub),
            kind: "subagent",
            onClick: onOpenSubagents,
          });
        }
      }
    }
    for (const rec of sess.list) {
      if (!isTerminalRec(sess.agents, rec)) continue;
      if (rec.status !== "running") continue;
      out.push({
        id: `term:${rec.id}`,
        label: rec.title?.trim() || baseName(rec.cwd || rec.agent),
        live: true,
        kind: "terminal",
        onClick: () => s.openSession(rec.id),
      });
    }
    // Live items first while preserving relative order
    out.sort((a, b) => Number(b.live) - Number(a.live));
    return out;
  }, [runs, items, sess.list, sess.agents, s, onOpenSubagents]);

  // Artifacts: media files produced by the bot + files shared in the conversation
  const artifacts = useMemo<ArtifactRow[]>(() => {
    const seen = new Set<string>();
    const out: ArtifactRow[] = [];
    for (const it of [...(items ?? [])].reverse()) {
      if (it.kind === "assistant") {
        const { paths } = splitMedia(it.text);
        for (const p of paths) {
          if (seen.has(p)) continue;
          seen.add(p);
          out.push({
            id: `media:${p}`,
            label: baseName(p),
            title: p,
            onClick: () => {
              document.querySelector<HTMLElement>(`[data-testid="bubble-bot"]`)?.scrollIntoView({ block: "nearest" });
            },
          });
        }
      } else if (it.kind === "user" && it.files?.length) {
        for (const f of it.files) {
          const key = f.name;
          if (!key || seen.has(key)) continue;
          seen.add(key);
          out.push({
            id: `file:${key}`,
            label: baseName(key),
            title: key,
            onClick: () => {
              document.querySelector<HTMLElement>(`[data-item="${CSS.escape(it.id)}"]`)?.scrollIntoView({ block: "center", behavior: "smooth" });
            },
          });
        }
      }
    }
    return out;
  }, [items]);

  const shownPrList = allPrs ? prs : prs.slice(0, SHOW_ROWS);
  const shownTaskList = allTasks ? tasks : tasks.slice(0, SHOW_ROWS);
  const shownArtifactList = allArtifacts ? artifacts : artifacts.slice(0, SHOW_ROWS);

  return (
    <section className="ov-card" data-testid="details-overview" aria-label={tr("ov.title")}>
      <div className="ov-sec ov-sec-top">
        <div className="ov-head">
          <span className="ov-title">{tr("ov.title")}</span>
        </div>
        <div className="ov-nav">
          <button type="button" className="ov-row" onClick={() => s.setPanelTab("diff")} data-testid="overview-review">
            <svg {...I}>
              <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
              <path d="M14 2v6h6M9 14h6M12 11v6" />
            </svg>
            <span className="ov-label">{tr("ov.review")}</span>
            {(added > 0 || removed > 0) && (
              <span className="ov-diff" data-testid="overview-diff-stats">
                <i className="ov-add">+{added}</i> <i className="ov-del">-{removed}</i>
              </span>
            )}
          </button>
          <button type="button" className="ov-row" onClick={() => s.setPanelTab("worktrees")} data-testid="overview-files">
            <svg {...I}>
              <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
              <path d="M14 2v6h6" />
            </svg>
            <span className="ov-label">{tr("ov.files")}</span>
            {fileCount > 0 && <span className="ov-count">{fileCount}</span>}
          </button>
          <button type="button" className="ov-row" onClick={() => s.setPanelTab("terminal")} data-testid="overview-terminal">
            <svg {...I}>
              <rect x="3" y="4" width="18" height="16" rx="2" />
              <path d="m7 9 3 3-3 3M13 15h4" />
            </svg>
            <span className="ov-label">{tr("ov.terminal")}</span>
            {termSteps > 0 && <span className="ov-count">{termSteps}</span>}
          </button>
          <button type="button" className="ov-row" onClick={() => s.openPlugins()} data-testid="overview-plugins">
            <svg {...I}>
              <path d="M12 2v4M8 6h8a2 2 0 0 1 2 2v3a6 6 0 0 1-12 0V8a2 2 0 0 1 2-2zM12 17v5" />
            </svg>
            <span className="ov-label">{tr("ov.plugins")}</span>
            <span className="ov-chev" aria-hidden="true">›</span>
          </button>
        </div>
      </div>

      {prs.length > 0 && (
        <div className="ov-sec" data-testid="overview-prs">
          <div className="ov-head">
            <span className="ov-title">{tr("ov.prs")}</span>
            <span className="ov-badge">{prs.length}</span>
          </div>
          <div className="ov-list">
            {shownPrList.map((pr) => (
              <button
                key={pr.url}
                type="button"
                className="ov-item"
                title={pr.url}
                onClick={() => void openExternal(pr.url).catch(() => {})}
                data-testid="overview-pr-row"
              >
                <PrIcon state={pr.state} size={13} />
                <span className="ov-item-num">#{pr.number}</span>
                <span className="ov-item-t">{pr.repo}</span>
              </button>
            ))}
          </div>
          {prs.length > SHOW_ROWS && (
            <button type="button" className="ov-more" onClick={() => setAllPrs((v) => !v)}>
              {allPrs ? tr("ov.showLess") : tr("ov.seeAll")}
            </button>
          )}
        </div>
      )}

      {tasks.length > 0 && (
        <div className="ov-sec" data-testid="overview-tasks">
          <div className="ov-head">
            <span className="ov-title">{tr("ov.bgTasks")}</span>
            <span className="ov-badge">{tasks.length}</span>
          </div>
          <div className="ov-list">
            {shownTaskList.map((task) => (
              <button key={task.id} type="button" className="ov-item" title={task.label} onClick={task.onClick} data-testid="overview-task-row">
                <span className={`ov-task-ic${task.live ? " live" : ""}`} aria-hidden="true">
                  {task.kind === "terminal" ? ">_" : task.kind === "run" ? "◈" : "●"}
                </span>
                <span className="ov-item-t">{task.label}</span>
              </button>
            ))}
          </div>
          {tasks.length > SHOW_ROWS && (
            <button type="button" className="ov-more" onClick={() => setAllTasks((v) => !v)}>
              {allTasks ? tr("ov.showLess") : tr("ov.seeAll")}
            </button>
          )}
        </div>
      )}

      {artifacts.length > 0 && (
        <div className="ov-sec" data-testid="overview-artifacts">
          <div className="ov-head">
            <span className="ov-title">{tr("ov.artifacts")}</span>
            <span className="ov-badge">{artifacts.length}</span>
          </div>
          <div className="ov-list">
            {shownArtifactList.map((art) => (
              <button key={art.id} type="button" className="ov-item" title={art.title} onClick={art.onClick} data-testid="overview-artifact-row">
                <svg {...I}>
                  <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
                  <path d="M14 2v6h6M8 13h8M8 17h5" />
                </svg>
                <span className="ov-item-t">{art.label}</span>
              </button>
            ))}
          </div>
          {artifacts.length > SHOW_ROWS && (
            <button type="button" className="ov-more" onClick={() => setAllArtifacts((v) => !v)}>
              {allArtifacts ? tr("ov.showLess") : tr("ov.seeAll")}
            </button>
          )}
        </div>
      )}
    </section>
  );
}
