// Pure model for the Spaces sidebar tab and Space detail page (#4112).
// Groups each bot's threads alongside terminals into Spaces owned by Hermes projects (when Hermes exposes
// `projects.tree`) or by folder path (graceful fallback when Hermes lacks `projects.*`), with a single
// `No project` bucket last for folder-less threads. Read-only over existing store state; never a new store.
import type { Bot, PlanItem } from "../lib/protocol";
import { matchesSearch, searchKey } from "../lib/textMatch";
import { folderName, type SessionRec } from "../sessions/agents";
import { groupSpaces, orderFolders, pathKey, pathSpelling, withAdded, folderGroups, worktreeParentName } from "../sessions/folders";
import { plain } from "../sidebar/BotRow";
import { askText, selectAsks, selectSidebarBots, type AppState, type Ask, type Chat } from "../state/store";
import { liveSubagents, threadHasLiveWork, threadLiveStartedAt, threadWaitingBg } from "../threads/ThreadTree";
import { threadStatus, type ThreadStatus } from "../threads/status";
import { threadKey, type HermesProject, type ThreadRow } from "../threads/types";

export const NO_PROJECT_SPACE_ID = "__no_project__";

export interface SpaceThreadEntry {
  bot: Bot;
  row: ThreadRow;
  key: string;
  status: ThreadStatus;
  chat: Chat | undefined;
  asks: Ask[];
  askText: string | null;
  liveStep: string | null;
  previewText: string;
  previewTs: number;
  startedAtMs: number | null;
  unread: number;
  plan: { done: number; total: number; items: PlanItem[] } | null;
}

export interface SpaceCounts {
  waiting: number;
  running: number;
  failed: number;
  done: number;
  idle: number;
  totalThreads: number;
  totalTerminals: number;
}

export interface SpaceGroupItem {
  id: string;
  name: string;
  cwd: string | null;
  /** Something of this computer names exactly `cwd` (a bot's project or thread, a terminal or an added folder here).
   *  False: only bots on another computer do, so it is a path over there (BOUNDARY rule 31). */
  cwdHere: boolean;
  folders: string[];
  /** Per-bot Hermes project id, when backed by Hermes projects. */
  projectIds: Record<string, string>;
  /** Explicit projects with a primary folder, not auto-discovered groups. */
  startProjectIds: Record<string, string>;
  /** Bots that own or have threads in this Space. */
  bots: string[];
  isProject: boolean;
  isNoProject: boolean;
  threads: SpaceThreadEntry[];
  terminals: SessionRec[];
  worktrees: { cwd: string; label: string; rows: SessionRec[] }[];
  counts: SpaceCounts;
  lastActivity: number;
}

export interface SpaceSummaryLabels {
  waiting: (n: number) => string;
  failed: (n: number) => string;
  done: (n: number) => string;
  running: (n: number) => string;
  threads: (n: number) => string;
  sessions: (n: number) => string;
}

export interface SpaceSummaryText {
  /** Most urgent single state kept visible on narrow sidebars (waiting > failed > running > done). */
  primary: string;
  /** Remaining states shown when width permits, prefixed with `, ` when non-empty. */
  rest: string;
  /** Full one-line summary (`1 waiting, 3 running`). */
  full: string;
  /** Urgent state kind for visual accenting. */
  tone: "waiting" | "failed" | "running" | "done" | "idle";
}

export interface MoveProjectTarget {
  id: string;
  name: string;
  cwd: string;
  isProject: boolean;
}

/** A server takes only its own bots' registered project ids, never a folder from this computer. */
export function newThreadBots(space: SpaceGroupItem, online: readonly Bot[], server: boolean): readonly Bot[] {
  if (server && !space.isNoProject) return online.filter((b) => !b.host && space.startProjectIds[b.name]);
  if (!space.cwd) return online;
  return !space.cwdHere ? [] : online.filter((b) => !b.host);
}

export function spaceThreadOptions(space: SpaceGroupItem, bot: string, server: boolean) {
  if (server && !space.isNoProject) return { projectId: space.startProjectIds[bot] ?? "" };
  return space.cwd ? { cwd: space.cwd } : undefined;
}

/** The bot New thread in `space` starts on unless the person picks: the first of the Space's own that `can` holds, else
 *  the selected one, else the first. */
export function defaultSpaceBot(space: Pick<SpaceGroupItem, "bots">, can: readonly Bot[], selected: string | null): string | null {
  const names = can.map((b) => b.name);
  return [...space.bots, selected].find((b) => b !== null && names.includes(b)) ?? names[0] ?? null;
}

/** Whether "Move to project…" is offered for a thread of `bot`: `thread.move` runs only on the computer the bot runs on
 *  (refused for a peer's bot, and never sent to a server). */
export const canMoveThread = (bot: Pick<Bot, "status" | "host">, server: boolean): boolean => !server && !bot.host && bot.status !== "offline";

const THREAD_RANK: Record<ThreadStatus, number> = {
  needs_you: 0,
  running: 1,
  waiting: 2,
  failed: 3,
  done: 4,
  idle: 5,
};

function isInsideFolder(targetKey: string, folderKey: string): boolean {
  if (!targetKey || !folderKey) return false;
  if (targetKey === folderKey) return true;
  const sep = folderKey.includes("\\") ? "\\" : "/";
  const prefix = folderKey.endsWith(sep) ? folderKey : folderKey + sep;
  return targetKey.startsWith(prefix);
}

/** Resolve the linked main repo path when `cwd` follows a git worktree layout (`<repo>-worktrees/<branch>`, etc.). */
function worktreeBasePath(cwd: string): string | null {
  const wt = worktreeParentName(cwd);
  if (!wt) return null;
  const p = pathSpelling(cwd);
  const sep = p.includes("\\") ? "\\" : "/";
  const parts = p.split(sep);
  for (let i = 0; i < parts.length - 1; i++) {
    const seg = sep === "\\" ? parts[i]!.toLowerCase() : parts[i]!;
    if (seg === ".worktrees" || seg === ".git-worktrees") {
      if (i > 0) return parts.slice(0, i).join(sep) || sep;
    }
    for (const suffix of ["-worktrees", "-wt"] as const) {
      if (seg.endsWith(suffix) && parts[i]!.length > suffix.length) {
        const parentName = parts[i]!.slice(0, -suffix.length);
        return [...parts.slice(0, i), parentName].join(sep) || sep;
      }
    }
  }
  return null;
}

/** Match a folder path to the Hermes project whose folder contains it; innermost folder wins.
 *  Also matches linked git worktrees back to their main repository's project folder. */
export function matchFolderToProject(cwd: string, projects: readonly HermesProject[]): HermesProject | null {
  if (!cwd.trim() || projects.length === 0) return null;
  const candidates = [pathKey(cwd)];
  const base = worktreeBasePath(cwd);
  if (base) candidates.push(pathKey(base));
  let best: HermesProject | null = null;
  let bestLen = -1;
  for (const proj of projects) {
    const folders = proj.folders.length ? proj.folders : proj.path ? [proj.path] : [];
    for (const f of folders) {
      const fk = pathKey(f);
      if (!fk) continue;
      for (const cand of candidates) {
        if (isInsideFolder(cand, fk) && fk.length > bestLen) {
          best = proj;
          bestLen = fk.length;
        }
      }
    }
  }
  return best;
}

function currentLiveStep(chat: Chat | undefined): string | null {
  const turn = chat?.turn;
  if (turn) {
    if (turn.status?.trim()) return plain(turn.status);
    for (let i = turn.steps.length - 1; i >= 0; i -= 1) {
      const step = turn.steps[i]!;
      if (step.endedAt === undefined) return step.detail ? `${step.name}: ${plain(step.detail)}` : step.name;
    }
  }
  const subs = liveSubagents(chat);
  if (subs.length > 0) {
    const latest = subs[subs.length - 1]!;
    const label = latest.step?.trim() || latest.tool?.trim() || latest.goal?.trim();
    if (label) return plain(label);
  }
  return null;
}

function threadPlan(chat: Chat | undefined): { done: number; total: number; items: PlanItem[] } | null {
  const plan = chat?.turn?.plan ?? chat?.lastTurn?.plan;
  if (!plan?.length) return null;
  let done = 0;
  for (const item of plan) if (item.status === "completed") done += 1;
  return { done, total: plan.length, items: plan };
}

function threadPreview(chat: Chat | undefined, row: ThreadRow, ask: string | null): { text: string; ts: number } {
  const items = chat?.items ?? [];
  let said: (typeof items)[number] | undefined;
  for (let i = items.length - 1; i >= 0 && !said; i -= 1) {
    if (items[i]!.kind === "assistant" || items[i]!.kind === "user" || items[i]!.kind === "splitTask") {
      said = items[i];
    }
  }
  const ts = Math.max(row.last ?? 0, row.started_at ?? 0, said?.ts ?? 0);
  if (ask) return { text: ask, ts };
  if (said && (said.kind === "assistant" || said.kind === "user" || said.kind === "splitTask")) {
    const text = plain(said.kind === "splitTask" ? said.task : said.text);
    if (text) return { text, ts };
  }
  return { text: row.preview ? plain(row.preview) : "", ts };
}

/** Format a collapsed Space's one-line state summary.
 *  Full order: waiting, failed, done, running (e.g. `1 waiting, 3 running`, `1 done, 1 running`).
 *  Narrow width keeps only the single most important state (`primary`: waiting > failed > running > done). */
export function formatSpaceSummary(counts: SpaceCounts, labels: SpaceSummaryLabels): SpaceSummaryText {
  const parts: { kind: SpaceSummaryText["tone"]; text: string }[] = [];
  if (counts.waiting > 0) parts.push({ kind: "waiting", text: labels.waiting(counts.waiting) });
  if (counts.failed > 0) parts.push({ kind: "failed", text: labels.failed(counts.failed) });
  if (counts.done > 0) parts.push({ kind: "done", text: labels.done(counts.done) });
  if (counts.running > 0) parts.push({ kind: "running", text: labels.running(counts.running) });

  if (parts.length === 0) {
    const total = counts.totalThreads + counts.totalTerminals;
    if (total === 0) return { primary: "", rest: "", full: "", tone: "idle" };
    const text = counts.totalThreads > 0 ? labels.threads(counts.totalThreads) : labels.sessions(counts.totalTerminals);
    return { primary: text, rest: "", full: text, tone: "idle" };
  }

  // Narrow-width priority: waiting > failed > running > done.
  const priorityOrder: SpaceSummaryText["tone"][] = ["waiting", "failed", "running", "done"];
  const primaryItem = priorityOrder.map((k) => parts.find((p) => p.kind === k)).find((x): x is (typeof parts)[number] => !!x) ?? parts[0]!;
  const restItems = parts.filter((p) => p !== primaryItem);
  return {
    primary: primaryItem.text,
    rest: restItems.length ? `, ${restItems.map((p) => p.text).join(", ")}` : "",
    full: parts.map((p) => p.text).join(", "),
    tone: primaryItem.kind,
  };
}

export interface BuildSpacesOptions {
  noProjectLabel: string;
  needle?: string;
  /** Terminal IDs currently waiting for user input (asks / bell). */
  waitingTermIds?: ReadonlySet<string>;
  /** Terminal IDs that ended with an error. */
  failedTermIds?: ReadonlySet<string>;
}

/** Build the unified Spaces list combining Hermes projects, folders, bot threads, and local terminals. */
export function buildSpaces(
  state: AppState,
  localTerms: readonly SessionRec[],
  added: readonly string[],
  folderOrder: readonly string[],
  opts: BuildSpacesOptions,
): SpaceGroupItem[] {
  const bots = selectSidebarBots(state);
  const asksByKey = new Map<string, Ask[]>();
  for (const a of selectAsks(state)) {
    const list = asksByKey.get(a.bot);
    if (list) list.push(a);
    else asksByKey.set(a.bot, [a]);
  }

  const spacesById = new Map<string, SpaceGroupItem>();
  // Map primary/normalized folder key -> space id so two bots sharing a project folder merge into one Space.
  const spaceByFolderKey = new Map<string, string>();
  // Map `<bot>\0<projectId>` -> space id so `session_projects` hits land in the merged Space.
  const spaceByBotProject = new Map<string, string>();
  const allProjects: HermesProject[] = [];

  const ensureSpace = (
    id: string,
    init: { name: string; cwd: string | null; folders: string[]; isProject: boolean; isNoProject: boolean },
  ): SpaceGroupItem => {
    let sp = spacesById.get(id);
    if (!sp) {
      sp = {
        id,
        name: init.name,
        cwd: init.cwd,
        cwdHere: false,
        folders: [...init.folders],
        projectIds: {},
        startProjectIds: Object.create(null),
        bots: [],
        isProject: init.isProject,
        isNoProject: init.isNoProject,
        threads: [],
        terminals: [],
        worktrees: [],
        counts: { waiting: 0, running: 0, failed: 0, done: 0, idle: 0, totalThreads: 0, totalTerminals: 0 },
        lastActivity: 0,
      };
      spacesById.set(id, sp);
    }
    return sp;
  };

  // 1. Seed Spaces from each bot's profile-scoped Hermes projects (`projects.tree`).
  for (const bot of bots) {
    const bp = state.projects[bot.name];
    if (!bp?.supported || !bp.projects.length) continue;
    for (const proj of bp.projects) {
      const folders = proj.folders.length ? proj.folders.map(pathSpelling) : proj.path ? [pathSpelling(proj.path)] : [];
      const primary = proj.path ? pathSpelling(proj.path) : folders[0] ?? null;
      const primaryKey = primary ? pathKey(primary) : "";
      const existingId = primaryKey ? spaceByFolderKey.get(primaryKey) : undefined;
      const spaceId = existingId ?? `project:${proj.id}`;
      const sp = ensureSpace(spaceId, {
        name: proj.name,
        cwd: primary,
        folders,
        isProject: true,
        isNoProject: false,
      });
      // two computers can name one project by the same id with other paths: the one here is the Space's folder
      if (!bot.host && primary && !sp.cwdHere) {
        sp.cwd = primary;
        sp.cwdHere = true;
      }
      sp.projectIds[bot.name] = proj.id;
      if (primary && !proj.is_auto) sp.startProjectIds[bot.name] = proj.id;
      if (!sp.bots.includes(bot.name)) sp.bots.push(bot.name);
      for (const f of folders) {
        if (!sp.folders.some((x) => pathKey(x) === pathKey(f))) sp.folders.push(f);
        spaceByFolderKey.set(pathKey(f), spaceId);
      }
      spaceByBotProject.set(`${bot.name}\u0000${proj.id}`, spaceId);
      allProjects.push(proj);
    }
  }

  // 2. Group local terminals and added folders using existing folder/worktree rules, then attach to matching
  //    Hermes project Spaces or create folder Spaces.
  const rawFolderGroups = orderFolders(withAdded(folderGroups(localTerms), added), folderOrder);
  const groupedLocal = groupSpaces(rawFolderGroups);
  for (const g of groupedLocal) {
    const matchedProj = matchFolderToProject(g.cwd, allProjects);
    const fk = pathKey(g.cwd);
    const spaceId =
      spaceByFolderKey.get(fk) ??
      (matchedProj ? [...spacesById.values()].find((s) => Object.values(s.projectIds).includes(matchedProj.id))?.id : undefined) ??
      `folder:${fk}`;
    const sp = ensureSpace(spaceId, {
      name: matchedProj ? matchedProj.name : folderName(g.cwd),
      cwd: pathSpelling(g.cwd),
      folders: [pathSpelling(g.cwd)],
      isProject: !!matchedProj,
      isNoProject: false,
    });
    if (!spaceByFolderKey.has(fk)) spaceByFolderKey.set(fk, spaceId);
    if (sp.cwd && pathKey(sp.cwd) === fk) sp.cwdHere = true;
    for (const rec of g.rows) sp.terminals.push(rec);
    for (const wt of g.worktrees) sp.worktrees.push({ cwd: wt.cwd, label: wt.label, rows: [...wt.rows] });
  }

  // 3. Place every bot's threads into the Space matching that bot's own Hermes projects, else its folder, else No project.
  for (const bot of bots) {
    const rows = state.threads[bot.name] ?? [];
    const bp = state.projects[bot.name];
    const botProjects = bp?.supported ? bp.projects : [];
    const sessionMap = bp?.supported ? bp.session_projects : {};

    for (const row of rows) {
      const key = threadKey(bot.name, row.thread);
      const chat = state.chats[key];
      const asks = asksByKey.get(key) ?? [];
      const firstAsk = asks.length ? plain(askText(asks[asks.length - 1]!.item)) : null;
      const status = threadStatus({
        running: chat ? threadHasLiveWork(chat) : row.running,
        waitingBg: threadWaitingBg(chat, row),
        asks: chat ? asks.length : row.needs ? 1 : 0,
        lastOutcome: chat?.lastTurn?.outcome ?? null,
      });
      const pv = threadPreview(chat, row, firstAsk);
      const entry: SpaceThreadEntry = {
        bot,
        row,
        key,
        status,
        chat,
        asks,
        askText: firstAsk,
        liveStep: status === "running" || status === "waiting" ? currentLiveStep(chat) : null,
        previewText: pv.text,
        previewTs: pv.ts,
        startedAtMs: threadLiveStartedAt(chat),
        unread: status === "needs_you" ? 0 : (state.unread[key] ?? 0),
        plan: threadPlan(chat),
      };

      // Resolve Space strictly within THIS bot's Hermes projects first.
      let spaceId: string | undefined;
      const mappedPid = sessionMap[row.thread];
      if (mappedPid) {
        spaceId = spaceByBotProject.get(`${bot.name}\u0000${mappedPid}`);
      }
      if (!spaceId && row.cwd) {
        const matched = matchFolderToProject(row.cwd, botProjects);
        if (matched) {
          spaceId = spaceByBotProject.get(`${bot.name}\u0000${matched.id}`);
        }
      }
      if (!spaceId && row.cwd) {
        const spelled = pathSpelling(row.cwd);
        const fk = pathKey(spelled);
        const base = worktreeBasePath(spelled);
        const baseKey = base ? pathKey(base) : "";
        spaceId = spaceByFolderKey.get(fk) ?? (baseKey ? spaceByFolderKey.get(baseKey) : undefined) ?? `folder:${fk}`;
        ensureSpace(spaceId, {
          name: folderName(spelled),
          cwd: spelled,
          folders: [spelled],
          isProject: false,
          isNoProject: false,
        });
        if (!spaceByFolderKey.has(fk)) spaceByFolderKey.set(fk, spaceId);
      }
      if (!spaceId) {
        spaceId = NO_PROJECT_SPACE_ID;
        ensureSpace(spaceId, {
          name: opts.noProjectLabel,
          cwd: null,
          folders: [],
          isProject: false,
          isNoProject: true,
        });
      }
      const sp = spacesById.get(spaceId)!;
      if (!bot.host && row.cwd && sp.cwd && pathKey(sp.cwd) === pathKey(row.cwd)) sp.cwdHere = true;
      sp.threads.push(entry);
      if (!sp.bots.includes(bot.name)) sp.bots.push(bot.name);
      if (pv.ts > sp.lastActivity) sp.lastActivity = pv.ts;
    }
  }

  // 4. Compute counts, sort threads inside each Space, and filter by search needle.
  const needle = searchKey((opts.needle ?? "").trim());
  const waitingTerms = opts.waitingTermIds ?? new Set<string>();
  const failedTerms = opts.failedTermIds ?? new Set<string>();
  const result: SpaceGroupItem[] = [];

  for (const sp of spacesById.values()) {
    // Keep Hermes projects even with 0 threads/terminals only if they have threads/terminals or are explicit non-auto projects?
    // Keep every Space that has a thread, terminal, added folder, or explicit Hermes project (drop empty auto-discovered projects).
    const allTerms = [...sp.terminals, ...sp.worktrees.flatMap((w) => w.rows)];
    if (sp.threads.length === 0 && allTerms.length === 0 && sp.isProject && !sp.cwd) continue;

    sp.threads.sort((a, b) => THREAD_RANK[a.status] - THREAD_RANK[b.status] || b.previewTs - a.previewTs);

    const c = sp.counts;
    c.totalThreads = sp.threads.length;
    c.totalTerminals = allTerms.length;
    for (const th of sp.threads) {
      if (th.status === "needs_you") c.waiting += 1;
      else if (th.status === "running" || th.status === "waiting") c.running += 1;
      else if (th.status === "failed") c.failed += 1;
      else if (th.status === "done") c.done += 1;
      else c.idle += 1;
    }
    for (const rec of allTerms) {
      if (waitingTerms.has(rec.id)) c.waiting += 1;
      else if (failedTerms.has(rec.id) || rec.status === "failed") c.failed += 1;
      else if (rec.status === "running" || rec.status === "starting") c.running += 1;
      if (rec.startedAt > sp.lastActivity) sp.lastActivity = rec.startedAt;
    }

    if (needle) {
      const spaceMatches = matchesSearch(needle, sp.name, sp.cwd, ...sp.folders);
      if (!spaceMatches) {
        const matchedThreads = sp.threads.filter((th) =>
          matchesSearch(needle, th.row.title, th.bot.display_name, th.bot.name, th.previewText, th.askText, th.liveStep),
        );
        const matchedTerms = sp.terminals.filter((r) => matchesSearch(needle, r.title, r.agent, r.cwd));
        const matchedWts = sp.worktrees
          .map((w) => ({ ...w, rows: w.rows.filter((r) => matchesSearch(needle, w.label, r.title, r.agent, r.cwd)) }))
          .filter((w) => w.rows.length > 0 || matchesSearch(needle, w.label, w.cwd));
        if (matchedThreads.length === 0 && matchedTerms.length === 0 && matchedWts.length === 0) continue;
        sp.threads = matchedThreads;
        sp.terminals = matchedTerms;
        sp.worktrees = matchedWts;
      }
    }
    result.push(sp);
  }

  // 5. Sort Spaces: waiting first, then active/saved order, `No project` ALWAYS last.
  const savedRank = new Map<string, number>();
  for (const c of folderOrder) {
    const k = pathKey(c);
    if (!savedRank.has(k)) savedRank.set(k, savedRank.size);
  }
  const rankOf = (sp: SpaceGroupItem): number => {
    if (!sp.cwd) return Number.MAX_SAFE_INTEGER;
    return savedRank.get(pathKey(sp.cwd)) ?? Number.MAX_SAFE_INTEGER;
  };

  result.sort((a, b) => {
    if (a.isNoProject !== b.isNoProject) return a.isNoProject ? 1 : -1;
    const aw = a.counts.waiting > 0 ? 1 : 0;
    const bw = b.counts.waiting > 0 ? 1 : 0;
    if (aw !== bw) return bw - aw;
    if (a.counts.waiting !== b.counts.waiting) return b.counts.waiting - a.counts.waiting;
    const ar = a.counts.running > 0 ? 1 : 0;
    const br = b.counts.running > 0 ? 1 : 0;
    if (ar !== br) return br - ar;
    const oa = rankOf(a);
    const ob = rankOf(b);
    if (oa !== ob) return oa - ob;
    if (a.lastActivity !== b.lastActivity) return b.lastActivity - a.lastActivity;
    return a.name.localeCompare(b.name);
  });

  return result;
}

/** Projects/folders a thread of `bot` can move to ("Move to project…").
 *  Strictly lists ONLY the projects Hermes assigned to `bot`'s own profile; when Hermes lacks `projects.*`
 *  or the bot has no projects, falls back to local Space folders. */
export function moveTargetsForBot(
  state: AppState,
  bot: string,
  extraFolders: readonly string[] = [],
): MoveProjectTarget[] {
  const bp = state.projects[bot];
  if (bp?.supported && bp.projects.length > 0) {
    const out: MoveProjectTarget[] = [];
    const seen = new Set<string>();
    for (const p of bp.projects) {
      const folder = p.path || p.folders[0];
      if (!folder) continue;
      const key = pathKey(folder);
      if (seen.has(key)) continue;
      seen.add(key);
      out.push({ id: p.id, name: p.name, cwd: pathSpelling(folder), isProject: true });
    }
    return out;
  }
  const seen = new Set<string>();
  const out: MoveProjectTarget[] = [];
  for (const raw of extraFolders) {
    if (!raw) continue;
    const spelled = pathSpelling(raw);
    const key = pathKey(spelled);
    if (seen.has(key)) continue;
    seen.add(key);
    out.push({ id: `folder:${key}`, name: folderName(spelled), cwd: spelled, isProject: false });
  }
  return out;
}
