// The session is ending (src-tauri session_end.rs): omher is quitting, or Windows is logging the person off,
// restarting or shutting down. The shell sends `session-ending` `{ending, ttlMs, save?}`. With `save`, the page saves
// what comes back after a restart (the resume snapshot and the terminal history) right away, while the terminals'
// programs still run, and answers `session_end_saved(save)`; the shell waits at most 3 s for that answer. While
// `ending` is true the automatic saves (resumeBoot's 400 ms debounce and unload listeners, the history's 30-s tick,
// unload and park saves, and its removal of a closed terminal's history) write nothing: at a Windows logoff the
// programs are killed before omher is, and a save after that would record them as ended, so they would come back
// ended instead of resuming. When it comes down again (a cancelled logoff, or `ttlMs` passing without a word, so a
// missed cancel cannot stop saving for good) saving resumes and one save runs.
//
// The mock host has no shell: e2e sends the same notice through `window.__omherSessionEnding(notice)` and reads the
// answers from `window.__omherSessionEndAcks`.

export interface EndNotice {
  ending: boolean;
  ttlMs: number;
  save?: number;
}

/** What a notice asks of the page, in order: save first (and answer), then stop or resume the automatic saves. */
export interface EndSteps {
  saveFirst: boolean;
  /** the time the automatic saves resume by themselves (ms since the epoch); 0: they run */
  until: number;
  /** the automatic saves were stopped and run again now: one save */
  saveAfter: boolean;
}

/** `wasUntil`: the last notice's stop (0 when saving ran; a passed time still counts, since the time-to-live's own
 *  wake-up comes through here too). */
export function endSteps(n: EndNotice, wasUntil: number, now: number): EndSteps {
  const until = n.ending ? now + Math.max(0, n.ttlMs) : 0;
  return { saveFirst: n.save !== undefined, until, saveAfter: wasUntil !== 0 && until === 0 };
}

type Saver = () => Promise<void> | void;
const savers: Saver[] = [];
let until = 0;
let wake: ReturnType<typeof setTimeout> | null = null;

/** True while the automatic saves must not write. */
export function sessionEnding(now = Date.now()): boolean {
  return until > now;
}

/** A save that runs when the shell asks for one (before the stop) and once when saving resumes. */
export function onEndSave(save: Saver): void {
  savers.push(save);
}

async function saveAll(): Promise<void> {
  await Promise.all(
    savers.map(async (s) => {
      try {
        await s();
      } catch {
        /* one save failing does not hold back the others or the answer */
      }
    }),
  );
}

const inTauri = () => typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;

async function answer(n: number): Promise<void> {
  if (inTauri()) {
    const { invoke } = await import("@tauri-apps/api/core");
    await invoke("session_end_saved", { n });
    return;
  }
  const w = window as unknown as { __omherSessionEndAcks?: number[] };
  (w.__omherSessionEndAcks ??= []).push(n);
}

/** One notice from the shell. */
export async function onEndNotice(n: EndNotice): Promise<void> {
  const now = Date.now();
  const steps = endSteps(n, until, now);
  if (steps.saveFirst) {
    await saveAll();
    try {
      await answer(n.save!);
    } catch {
      /* the shell stops waiting by itself */
    }
  }
  until = steps.until;
  if (wake) clearTimeout(wake);
  wake = null;
  if (until > now) {
    // no word before the time-to-live ends: carry on saving, as the shell does
    wake = setTimeout(() => void onEndNotice({ ending: false, ttlMs: 0 }), until - now);
  }
  if (steps.saveAfter) await saveAll();
}

let listening = false;
/** Hear the shell's notices, and ask once whether the session is already ending (a reload during it). */
export function listenSessionEnd(): void {
  if (listening || typeof window === "undefined") return;
  listening = true;
  if (!inTauri()) {
    (window as unknown as { __omherSessionEnding?: (n: EndNotice) => Promise<void> }).__omherSessionEnding = onEndNotice;
    return;
  }
  void (async () => {
    try {
      const { listen } = await import("@tauri-apps/api/event");
      await listen<EndNotice>("session-ending", (e) => void onEndNotice(e.payload));
      const { invoke } = await import("@tauri-apps/api/core");
      const now = await invoke<EndNotice>("session_end_state");
      if (now.ending) await onEndNotice({ ending: true, ttlMs: now.ttlMs });
    } catch {
      listening = false;
    }
  })();
}
