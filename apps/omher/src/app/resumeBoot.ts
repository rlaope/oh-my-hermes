// Wires resume.ts into the running app: at boot, put back the drafts and the SESSIONS list saved before omher
// last closed (the store puts back the bot, panel and Plans view itself, once the bot list is known); after that,
// save a fresh snapshot a moment after anything it holds changes, when the page goes away, and right before an
// update installs (holding later saves until the install returns: `saveResumeAndHold`). Nothing is saved until the
// boot has put the old snapshot back, so a slow start never overwrites it with an empty one. While the session ends
// (sessionEnd.ts) only the shell's own save request writes: the debounce and the unload listeners keep the snapshot
// taken before the terminals were torn down. The two stops are separate and both must be open for a save: an update's
// hold also refuses the session end's save (the held snapshot is the one from before the install), and the session
// end coming down never releases a hold, nor a hold's release the session end.
import { getStore, heldDrafts, type AppState } from "../state/store";
import { getSessions } from "../sessions/sessions";
import { isShell } from "../sessions/agents";
import { isFgCli } from "../sessions/fgResume";
import { allDrafts, loadDrafts, onDraftChange } from "./drafts";
import { buildResume, parseResume, RESUME_KEY, type ResumeSnap, type SavedMsg } from "./resume";
import { onEndSave, sessionEnding } from "./sessionEnd";

const DEBOUNCE_MS = 400;

let booted = false;
let live = false;
let previous: ResumeSnap | null = null;
let timer: ReturnType<typeof setTimeout> | null = null;
/** Restart to update holds every save after its own (`saveResumeAndHold`) until the install returns. */
let holds = 0;

function read(): ResumeSnap | null {
  try {
    return parseResume(localStorage.getItem(RESUME_KEY));
  } catch {
    return null;
  }
}

function snapshot(): ResumeSnap {
  const st: AppState = getStore().getState();
  const ss = getSessions();
  const list = ss.getState().list;
  const snap = buildResume(
    {
      bot: st.selectedBot,
      bots: st.bots.map((b) => b.name),
      view: st.ui.view,
      session: st.ui.session,
      panelOpen: st.ui.panelOpen,
      panelTab: st.ui.panelTab,
      runsFull: st.ui.panelMax, // the maximised panel (the key predates it)
      runId: st.ui.runId,
      // a held message (steer queue) lives only in memory: it comes back in its chat's box, never lost
      drafts: heldDrafts(st, allDrafts()),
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
        // a Shell row's foreground Claude Code, Codex or oh-my-hermes, and its conversation, come back with it (one put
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
  // no bot list (the bridge is not up): keep the bot, panel and drafts the last snapshot had
  if (st.bots.length === 0 && previous) {
    const { bot, panelOpen, panelTab, runsFull, runId } = previous;
    return { ...snap, bot, panelOpen, panelTab, runsFull, runId, drafts: { ...previous.drafts, ...snap.drafts } };
  }
  return snap;
}

/** Write the snapshot now (the update button calls this right before it restarts omher). */
export function saveResumeNow(): void {
  if (!live || holds > 0) return;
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
}

/**
 * Save now, then drop every save until the returned function is called. Restart to update calls it right before the
 * install: on Windows the shell stops every pty for the installer and omher ends inside the install, so a save after
 * this one would only record the terminals as ended.
 */
export function saveResumeAndHold(): () => void {
  saveResumeNow();
  holds += 1;
  let gone = false;
  return () => {
    if (gone) return;
    gone = true;
    holds -= 1;
  };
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
export function bootResume(): void {
  if (booted) return;
  booted = true;
  previous = read();
  if (previous) {
    loadDrafts(previous.drafts);
    getSessions().restore(previous.sessions);
  } else {
    getSessions().restore([]);
  }
  void getStore().resumed.then(() => {
    live = true;
    getStore().subscribe(schedule);
    getSessions().subscribe(schedule);
    onDraftChange(schedule);
    window.addEventListener("beforeunload", autosave);
    window.addEventListener("pagehide", autosave);
    onEndSave(saveResumeNow);
    autosave();
  });
}
