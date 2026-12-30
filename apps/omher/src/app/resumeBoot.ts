// Wires resume.ts into the running app: at boot, put back the drafts and the SESSIONS list saved before omher
// last closed (the store puts back the bot, panel and Plans view itself, once the bot list is known); after that,
// save a fresh snapshot a moment after anything it holds changes, when the page goes away, and when the shell asks as
// a quit, Restart to update or the session's end begins (sessionEnd.ts). Nothing is saved until the boot has put the
// old snapshot back, so a slow start never overwrites it with an empty one. While the session ends only the shell's
// own save request and an explicit save (Restart again's) write: the debounce and the unload listeners keep the
// snapshot taken before the terminals were torn down. After an unclean end (a crash, a kill, a power loss) the saved
// TERMINALS rows wait for the person's choice instead (restoreAsk.ts); the snapshot keeps carrying them meanwhile.
import { getStore, heldDrafts, readSavedHeldQueues, stripSavedHeldFromDrafts, type AppState, type SavedHeldItem, type Store } from "../state/store";
import { flushScroll } from "../chat/parts/scrollMemory";
import { getSessions, type SessionsStore } from "../sessions/sessions";
import { isShell } from "../sessions/agents";
import { isFgCli } from "../sessions/fgResume";
import { allDrafts, draftText, loadDrafts, onDraftChange } from "./drafts";
import { buildResume, parseResume, RESUME_KEY, type ResumeSnap, type SavedMsg } from "./resume";
import { onEndSave, sessionEnding } from "./sessionEnd";
import { ASK_KEY, askAtBoot, parseAsk, readLastEnd } from "./lastEnd";
import { heldSaved, onAskChange, startAsk } from "./restoreAsk";
import { modeIsKnown, modeKnown } from "./remote";
import { isKept } from "../sessions/kept";

const DEBOUNCE_MS = 400;

export interface ResumeBootDeps {
  store?: Store;
  sessions?: SessionsStore;
  readSavedHeld?: () => Record<string, SavedHeldItem[]>;
}

let booted = false;
let live = false;
let bootGen = 0;
let previous: ResumeSnap | null = null;
let timer: ReturnType<typeof setTimeout> | null = null;
let activeDeps: ResumeBootDeps | undefined;
let cleanups: (() => void)[] = [];

const activeStore = () => activeDeps?.store ?? getStore();
const activeSessions = () => activeDeps?.sessions ?? getSessions();

function read(): ResumeSnap | null {
  try {
    return parseResume(localStorage.getItem(RESUME_KEY));
  } catch {
    return null;
  }
}

function readAsk() {
  try {
    return parseAsk(localStorage.getItem(ASK_KEY));
  } catch {
    return null;
  }
}

function snapshot(): ResumeSnap {
  const store = activeStore();
  const st: AppState = store.getState();
  const ss = activeSessions();
  const list = ss.getState().list;
  const snap = buildResume(
    {
      bot: st.selectedBot,
      bots: st.bots.map((b) => b.name),
      view: st.ui.view,
      session: st.ui.session,
      thread: st.ui.thread ?? store.pendingThread?.() ?? null,
      panelOpen: st.ui.panelOpen && !st.ui.chatPreview,
      panelTab: st.ui.panelTab,
      runsFull: st.ui.panelMax && !st.ui.chatPreview, // the maximised panel (the key predates it)
      runId: st.ui.runId,
      runLink: st.ui.runLink,
      // a held message (steer queue) lives only in memory: it comes back in its chat's box, never lost
      drafts: heldDrafts(st, allDrafts(), store.pendingHeld?.() ?? {}),
      sessions: list.map((r) => ({
        id: r.id,
        ...(r.linkId ? { linkId: r.linkId } : {}),
        agent: r.agent,
        cwd: r.cwd,
        startedAt: r.startedAt,
        view: r.view,
        ...(r.open ? { open: r.open } : {}),
        // a paused one was running before the last restart and still waits for Resume
        running: r.status === "running" || r.status === "starting" || !!r.paused,
        ...(r.status === "draft" ? { draft: true } : {}),
        ...(r.status === "failed" ? { failed: true } : {}),
        ...(r.resumeFailed && r.status === "exited" ? { resumeFailed: true } : {}),
        ...(r.used ? { used: true } : {}),
        ...(r.exitCode !== undefined ? { exitCode: r.exitCode } : {}),
        ...(r.error ? { error: r.error } : {}),
        ...(r.agentSession ? { agentSession: r.agentSession } : {}),
        ...(r.account ? { account: r.account } : {}),
        ...(r.bot ? { bot: r.bot } : {}),
        ...(r.model ? { model: r.model } : {}),
        ...(r.title ? { title: r.title } : {}),
        ...(r.agentTitle ? { agentTitle: r.agentTitle } : {}),
        ...(r.promptTitle ? { promptTitle: r.promptTitle } : {}),
        ...(r.mode ? { mode: r.mode } : {}),
        ...(r.effort ? { effort: r.effort } : {}),
        ...(r.shell ? { shell: r.shell } : {}),
        // a row on another computer: where it runs, optional harness and remote folder (rule 68)
        ...(r.on
          ? {
              on: r.on,
              ...(r.onLabel ? { onLabel: r.onLabel } : {}),
              ...(r.remoteAgent ? { remoteAgent: r.remoteAgent } : {}),
              ...(r.remoteCwd ? { remoteCwd: r.remoteCwd } : {}),
              ...(r.moved ? { moved: r.moved } : {}),
            }
          : {}),
        // a Shell row's foreground Claude Code, Codex, Antigravity or oh-my-hermes, and its conversation, come back with it (one put
        // back by the last restart keeps what it was put back with until that CLI is in front again)
        ...(isShell(r.agent) && isFgCli(r.fgAgent)
          ? { fgCli: r.fgAgent, ...(r.fgSession ? { fgSession: r.fgSession } : {}) }
          : isShell(r.agent) && r.fgBack
            ? { fgCli: r.fgBack.cli, ...(r.fgBack.session ? { fgSession: r.fgBack.session } : {}) }
            : {}),
      })),
      messages: (id) => {
        const key = ss.chatKey(id);
        const chat = key ? st.chats[key] : undefined;
        return chat?.messages as SavedMsg[] | undefined;
      },
    },
    Date.now(),
  );
  // the sessions the restore question holds back are kept as they were saved, until it is answered
  const held = heldSaved().filter((h) => !snap.sessions.some((x) => x.id === h.id));
  if (held.length) snap.sessions = [...snap.sessions, ...held];
  // no bot list (the bridge is not up): keep the bot, panel and drafts the last snapshot had
  if (st.bots.length === 0 && previous) {
    const { bot, thread, panelOpen, panelTab, runsFull, runId, runLink } = previous;
    return { ...snap, bot, thread, panelOpen, panelTab, runsFull, runId, runLink, drafts: { ...previous.drafts, ...snap.drafts } };
  }
  return snap;
}

/** Write the snapshot now (the shell's save request; the update button calls this right before it restarts omher). */
export function saveResumeNow(): Promise<void> | undefined {
  const written = flushScroll();
  if (!live) return written;
  if (timer) {
    clearTimeout(timer);
    timer = null;
  }
  try {
    const snap = snapshot();
    localStorage.setItem(RESUME_KEY, JSON.stringify(snap));
    previous = snap;
  } catch {
    /* no storage, or full: the next change tries again */
  }
  return written;
}

/** A save nobody asked for (the debounce, the page going away): none while the session ends. */
function autosave(): void {
  if (!sessionEnding()) saveResumeNow();
}

function schedule(): void {
  if (!live || timer) return;
  timer = setTimeout(() => {
    timer = null;
    autosave();
  }, DEBOUNCE_MS);
}

/** Once per page load, before the app renders. */
export function bootResume(deps?: ResumeBootDeps): void {
  if (booted) return;
  booted = true;
  activeDeps = deps;
  const gen = ++bootGen;
  previous = read();
  let draftsReady: Promise<void> = Promise.resolve();
  if (previous) {
    const drafts = previous.drafts;
    const flatDrafts = Object.fromEntries(Object.entries(drafts).map(([k, v]) => [k, draftText(v)]));
    const readHeld = deps?.readSavedHeld ?? readSavedHeldQueues;
    const restoreDrafts = () => loadDrafts(stripSavedHeldFromDrafts(flatDrafts, readHeld()));
    if (modeIsKnown()) restoreDrafts();
    else draftsReady = modeKnown().then(restoreDrafts);
    // after an unclean end, or a question left for later: the person picks what comes back (restoreAsk.ts)
    const ask = askAtBoot(readLastEnd(), readAsk());
    // only the TERMINALS rows it lists wait for the answer; everything else comes back now, as at a clean start
    // a row whose program kept running across Restart to update (rule 69) is attached, never asked about
    const held = ask ? startAsk(ask, previous.sessions.filter((s) => !isKept(s.linkId))) : null;
    if (deps?.sessions) deps.sessions.restore(held ? previous.sessions.filter((s) => !held.has(s.id)) : previous.sessions);
    else getSessions().restore(held ? previous.sessions.filter((s) => !held.has(s.id)) : previous.sessions);
  } else {
    activeSessions().restore([]);
  }
  const store = activeStore();
  const ss = activeSessions();
  void Promise.all([store.resumed, draftsReady]).then(() => {
    if (gen !== bootGen) return;
    live = true;
    cleanups.push(
      store.subscribe(schedule),
      ss.subscribe(schedule),
      onAskChange(schedule),
      onDraftChange(schedule),
      onEndSave(saveResumeNow),
    );
    if (typeof window !== "undefined") {
      window.addEventListener("beforeunload", autosave);
      window.addEventListener("pagehide", autosave);
      window.addEventListener("blur", flushScroll);
      cleanups.push(() => {
        window.removeEventListener("beforeunload", autosave);
        window.removeEventListener("pagehide", autosave);
        window.removeEventListener("blur", flushScroll);
      });
    }
    if (typeof document !== "undefined") {
      document.addEventListener("scrollend", flushScroll, true);
      cleanups.push(() => document.removeEventListener("scrollend", flushScroll, true));
    }
    autosave();
  });
}

/** Tests only. */
export function resetResumeBootForTest(): void {
  bootGen += 1;
  if (timer) {
    clearTimeout(timer);
    timer = null;
  }
  for (const stop of cleanups) stop();
  cleanups = [];
  booted = false;
  live = false;
  previous = null;
  activeDeps = undefined;
}
