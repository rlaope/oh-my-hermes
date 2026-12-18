import { afterEach, describe, expect, it, vi } from "vitest";
import { setLang } from "../i18n";
import {
  agentStateOf,
  clearAgentStates,
  DONE_SETTLE_MS,
  hookState,
  HOOK_LAG_MS,
  ENTER_OPEN_MS,
  needsYou,
  QUIET_CLOSE_MS,
  reportOf,
  resolveAgentState,
  setReport,
  startAgentStatePoll,
  ASK_STALE_MS,
  ASK_TIMEOUT_MS,
  stateLine,
  waitOf,
  type AgentState,
  type HookFacts,
  type ShellFacts,
  type StateInput,
  type TailFacts,
} from "./agentState";
import { termStatus } from "./agents";
import { onEndNotice } from "../app/sessionEnd";

const NOW = 1_800_000_000_000;
const tail = (p: Partial<TailFacts> & Pick<TailFacts, "turn">, ago = 60_000): TailFacts => ({ changedAt: NOW - ago, ...p });
const run = (p: Partial<StateInput>): Pick<AgentState, "state" | "wait" | "by"> | null => {
  const s = resolveAgentState({ now: NOW, working: false, ...p });
  return s && { state: s.state, ...(s.wait ? { wait: s.wait } : {}), by: s.by };
};

describe("each source alone", () => {
  const cases: [string, Partial<StateInput>, ReturnType<typeof run>][] = [
    ["nothing known: no state (the row keeps its output's)", {}, null],
    ["the list: busy", { list: { status: "busy" } }, { state: "working", by: "list" }],
    ["the list: waiting for a permission", { list: { status: "waiting", waitingFor: "permission" } }, { state: "waiting", wait: "permission", by: "list" }],
    ["the list: a bare waiting is not an approval", { list: { status: "waiting" } }, { state: "idle", by: "list" }],
    ["the list: idle", { list: { status: "idle" } }, { state: "idle", by: "list" }],
    ["the transcript: a turn that runs and moves", { tail: tail({ turn: "open" }, 1_000) }, { state: "working", by: "transcript" }],
    ["the transcript: a completed turn, settled", { tail: tail({ turn: "done" }) }, { state: "done", by: "transcript" }],
    ["the transcript: an interrupted turn", { tail: tail({ turn: "stopped" }) }, { state: "idle", by: "transcript" }],
    ["the transcript: an open question", { tail: tail({ turn: "open", question: true }) }, { state: "waiting", wait: "question", by: "transcript" }],
    ["the screen: a permission dialog", { screen: "approve" }, { state: "waiting", wait: "permission", by: "screen" }],
    ["the screen: a choice menu", { screen: "question" }, { state: "waiting", wait: "question", by: "screen" }],
    ["the work signal alone: the row's output decides, as before", { working: true }, null],
    ["an Enter alone: nothing to say of a turn", { enterAt: NOW - 100 }, null],
  ];
  for (const [name, input, want] of cases) it(name, () => expect(run(input)).toEqual(want));
});

describe("two sources that disagree", () => {
  const cases: [string, Partial<StateInput>, ReturnType<typeof run>][] = [
    ["the list's named wait beats the transcript's open turn", { list: { status: "waiting", waitingFor: "permission" }, tail: tail({ turn: "open" }, 500) }, { state: "waiting", wait: "permission", by: "list" }],
    ["busy in the list beats a completed transcript", { list: { status: "busy" }, tail: tail({ turn: "done" }) }, { state: "working", by: "list" }],
    ["idle in the list closes a transcript turn that looks open", { list: { status: "idle" }, tail: tail({ turn: "open" }, 500) }, { state: "idle", by: "list" }],
    ["the screen's dialog decides when the list says busy", { list: { status: "busy" }, screen: "approve" }, { state: "waiting", wait: "permission", by: "screen" }],
    ["the screen's dialog decides over a bare waiting", { list: { status: "waiting" }, screen: "question" }, { state: "waiting", wait: "question", by: "screen" }],
    ["the screen's dialog decides when the transcript says done", { tail: tail({ turn: "done" }), screen: "approve" }, { state: "waiting", wait: "permission", by: "screen" }],
    ["the work signal raises a done turn to working", { tail: tail({ turn: "done" }), working: true }, { state: "working", by: "work" }],
    ["the work signal raises an idle list to working", { list: { status: "idle" }, working: true }, { state: "working", by: "work" }],
    ["the work signal never lowers a wait", { list: { status: "waiting", waitingFor: "permission" }, working: true }, { state: "waiting", wait: "permission", by: "list" }],
    ["the work signal never hides a limit", { tail: tail({ turn: "stopped", error: { kind: "limit", text: "You've hit your limit · resets 9pm" } }), working: true }, { state: "limited", by: "transcript" }],
    ["the work signal keeps a quiet open turn open", { tail: tail({ turn: "open" }, QUIET_CLOSE_MS + 10_000), working: true }, { state: "working", by: "transcript" }],
  ];
  for (const [name, input, want] of cases) it(name, () => expect(run(input)).toEqual(want));
});

describe("the timing rules", () => {
  it("for 4 s after Enter the turn counts as open before any source says so", () => {
    const idle = { list: { status: "idle" as const }, tail: tail({ turn: "done" }) };
    expect(run({ ...idle, enterAt: NOW - 100 })).toEqual({ state: "working", by: "enter" });
    expect(run({ ...idle, enterAt: NOW - ENTER_OPEN_MS + 1 })?.by).toBe("enter");
    expect(run({ ...idle, enterAt: NOW - ENTER_OPEN_MS })).toEqual({ state: "done", by: "transcript" });
    // Enter on a dialog answers it: the dialog still decides while it shows
    expect(run({ screen: "approve", enterAt: NOW - 100 })?.state).toBe("waiting");
  });

  it("an open turn with no work, no dialog and no growth for 6 s is closed", () => {
    expect(run({ tail: tail({ turn: "open" }, QUIET_CLOSE_MS - 1) })?.state).toBe("working");
    expect(run({ tail: tail({ turn: "open" }, QUIET_CLOSE_MS) })).toEqual({ state: "idle", by: "transcript" });
    // an API error that ended the turn without a closing line shows once it is closed
    expect(run({ tail: tail({ turn: "open", error: { kind: "auth", text: "Login expired" } }, QUIET_CLOSE_MS) })?.state).toBe("signedOut");
  });

  it("done only after the completed turn stayed unchanged for 5 s and nothing runs in the background", () => {
    expect(run({ tail: tail({ turn: "done" }, DONE_SETTLE_MS - 1) })).toEqual({ state: "idle", by: "transcript" });
    expect(run({ tail: tail({ turn: "done" }, DONE_SETTLE_MS) })).toEqual({ state: "done", by: "transcript" });
    expect(run({ tail: tail({ turn: "done" }), background: 2 })).toEqual({ state: "idle", by: "transcript" });
  });
});

describe("errors and limits", () => {
  it("a limit keeps its reset time, a lost login says sign in again, others say the CLI's words", () => {
    setLang("en");
    const limit = resolveAgentState({ now: NOW, working: false, tail: tail({ turn: "stopped", error: { kind: "limit", text: "You've hit your weekly limit · resets Nov 18, 9pm (Asia/Seoul)" } }) });
    expect(limit?.state).toBe("limited");
    expect(stateLine(limit)).toBe("Limited until Nov 18, 9pm (Asia/Seoul)");
    const codex = resolveAgentState({ now: NOW, working: false, tail: tail({ turn: "done", error: { kind: "limit", text: "You've hit your usage limit." } }) });
    expect(stateLine(codex)).toBe("Usage limit reached");
    const auth = resolveAgentState({ now: NOW, working: false, tail: tail({ turn: "stopped", error: { kind: "auth", text: "Login expired · Please run /login" } }) });
    expect([auth?.state, stateLine(auth)]).toEqual(["signedOut", "Signed out: sign in again"]);
    const other = resolveAgentState({ now: NOW, working: false, tail: tail({ turn: "stopped", error: { kind: "other", text: "API Error: 400 invalid request" } }) });
    expect([other?.state, stateLine(other), other?.transient]).toEqual(["error", "API Error: 400 invalid request", undefined]);
  });

  it("a transient error or a retry is marked so it never rings", () => {
    const overloaded = resolveAgentState({ now: NOW, working: false, tail: tail({ turn: "stopped", error: { kind: "transient", text: "API Error: Repeated 529 Overloaded errors." } }) });
    expect([overloaded?.state, overloaded?.transient]).toEqual(["error", true]);
    const retry = resolveAgentState({ now: NOW, working: false, tail: tail({ turn: "open", retrying: true }, 500) });
    expect([retry?.state, retry?.transient]).toEqual(["working", true]);
    setLang("en");
    expect(stateLine(retry)).toBe("Retrying the request");
    expect(needsYou(overloaded)).toBe(false);
  });

  it("a later message the person typed clears it (the shell sends no error then): working again", () => {
    expect(run({ tail: tail({ turn: "open" }, 200) })?.state).toBe("working");
  });
});

describe("what a wait is for", () => {
  it("only a permission or a question is a wait for the person", () => {
    expect(waitOf("permission")).toBe("permission");
    expect(waitOf("question")).toBe("question");
    expect(waitOf("elicitation")).toBe("question");
    expect(waitOf("idle")).toBeNull();
    expect(waitOf(undefined)).toBeNull();
  });
});

describe("the row's glyph from the resolved state", () => {
  const running = { status: "running" as const, exitCode: null };
  const st = (s: AgentState["state"], more: Partial<AgentState> = {}): AgentState => ({ state: s, by: "transcript", ...more });
  it("needs you, done, stopped wrong, working; and an ended row keeps its end", () => {
    expect(termStatus(running, undefined, st("waiting", { wait: "permission" }))).toBe("bell");
    expect(termStatus(running, undefined, st("waiting"))).toBeNull();
    expect(termStatus(running, undefined, st("done"))).toBe("ok");
    expect(termStatus(running, undefined, st("limited"))).toBe("err");
    expect(termStatus(running, undefined, st("signedOut"))).toBe("err");
    expect(termStatus(running, undefined, st("working"))).toBe("busy");
    expect(termStatus(running, undefined, st("idle"))).toBeNull();
    // a ring nobody saw is still news over a finished turn, never over a wait
    expect(termStatus(running, "bell", st("done"))).toBe("news");
    expect(termStatus(running, "bell", st("waiting", { wait: "question" }))).toBe("bell");
    expect(termStatus({ status: "exited", exitCode: 1 }, undefined, st("working"))).toBe("err");
  });
});

describe("Claude Code's own hooks (rule 66)", () => {
  const hook = (event: HookFacts["event"], ago: number, tool?: string): HookFacts => ({ event, at: NOW - ago, ...(tool ? { tool } : {}) });

  it("with no hook reading every other source decides exactly as before", () => {
    const cases: Partial<StateInput>[] = [
      {},
      { list: { status: "busy" } },
      { list: { status: "waiting", waitingFor: "permission" } },
      { tail: tail({ turn: "done" }) },
      { tail: tail({ turn: "open" }, 1_000) },
      { screen: "approve" },
      { working: true, tail: tail({ turn: "done" }, 1_000) },
    ];
    for (const c of cases) {
      expect(resolveAgentState({ now: NOW, working: false, ...c, hook: null })).toEqual(resolveAgentState({ now: NOW, working: false, ...c }));
      expect(hookState({ now: NOW, working: false, ...c })).toBeNull();
    }
  });

  it("a hook event newer than every other reading decides at once", () => {
    // a prompt just submitted while the transcript still shows the last finished turn
    expect(run({ hook: hook("prompt", 100), tail: tail({ turn: "done" }, 30_000) })).toEqual({ state: "working", by: "hook" });
    // the turn finished: done now, without waiting for the file to settle
    expect(run({ hook: hook("stop", 100), tail: tail({ turn: "open" }, 3_000) })).toEqual({ state: "done", by: "hook" });
    // an approval opened, before Claude Code's list would say so (its last answer is older)
    expect(run({ hook: hook("permission", 100, "Bash"), list: { status: "busy" }, listAt: NOW - 3_000, tail: tail({ turn: "open" }, 2_000) })).toEqual({ state: "waiting", wait: "permission", by: "hook" });
    expect(run({ hook: hook("permission", 100, "AskUserQuestion") })).toEqual({ state: "waiting", wait: "question", by: "hook" });
    expect(run({ hook: hook("question", 100) })).toEqual({ state: "waiting", wait: "question", by: "hook" });
    // the same instant as the newest reading still counts as newest
    expect(run({ hook: hook("stop", 1_000), tail: tail({ turn: "done" }, 1_000) })).toEqual({ state: "done", by: "hook" });
  });

  it("a hook event older than a reading that disagrees never overrides it", () => {
    // the transcript moved after an approval opened: it was answered, the turn runs
    expect(run({ hook: hook("permission", 5_000), tail: tail({ turn: "open" }, 1_000), working: true })).toEqual({ state: "working", by: "transcript" });
    // an interrupt (no Stop fires) leaves its line in the transcript after the prompt
    expect(run({ hook: hook("prompt", 5_000), tail: tail({ turn: "stopped" }, 1_000) })).toEqual({ state: "idle", by: "transcript" });
    // an API error (StopFailure, not Stop) is the transcript's newer word
    const limited = run({ hook: hook("prompt", 5_000), tail: tail({ turn: "done", error: { kind: "limit", text: "limit · resets 5pm" } }, 1_000) });
    expect(limited).toEqual({ state: "limited", by: "transcript" });
    // a newer list: busy after the approval, waiting after the prompt, busy after the stop
    expect(run({ hook: hook("permission", 5_000), list: { status: "busy" }, listAt: NOW - 1_000 })).toEqual({ state: "working", by: "list" });
    expect(run({ hook: hook("prompt", 5_000), list: { status: "waiting", waitingFor: "permission" }, listAt: NOW - 1_000 })).toEqual({ state: "waiting", wait: "permission", by: "list" });
    expect(run({ hook: hook("stop", 5_000), list: { status: "busy" }, listAt: NOW - 1_000 })).toEqual({ state: "working", by: "list" });
    // a list whose time is unknown counts as newer
    expect(run({ hook: hook("permission", 100), list: { status: "busy" } })).toEqual({ state: "working", by: "list" });
    // a newer transcript never agrees with a wait
    expect(hookState({ now: NOW, working: false, hook: hook("question", 5_000), tail: tail({ turn: "open", question: true }, 1_000) })).toBeNull();
  });

  it("a newer reading that agrees keeps the hook's word", () => {
    // the transcript catches up after the prompt / the stop (written late, or the snapshot appended after a turn)
    expect(run({ hook: hook("prompt", 5_000), tail: tail({ turn: "open" }, 1_000) })).toEqual({ state: "working", by: "hook" });
    expect(run({ hook: hook("stop", 5_000), tail: tail({ turn: "done" }, 1_000) })).toEqual({ state: "done", by: "hook" });
    expect(run({ hook: hook("stop", 5_000), list: { status: "idle" }, listAt: NOW - 1_000 })).toEqual({ state: "done", by: "hook" });
    expect(run({ hook: hook("permission", 5_000), list: { status: "waiting" }, listAt: NOW - 1_000 })).toEqual({ state: "waiting", wait: "permission", by: "hook" });
  });

  it("a wait ends as soon as anything shows the dialog was met, measured against the relay's late stamp (review M3)", () => {
    // P1 from the review: the person answered at once, before the relay (started by `sh`, then omher) stamped the event
    const p1: Partial<StateInput> = { hook: hook("permission", 800), keyAt: NOW - 950, list: { status: "busy" }, listAt: NOW - 3_000, tail: tail({ turn: "open" }, 1_000) };
    expect(hookState({ now: NOW, working: true, ...p1 })).toBeNull();
    expect(run({ ...p1, working: true })).toEqual({ state: "working", by: "list" });
    // a key well before the dialog (typing ahead) is not an answer
    expect(run({ hook: hook("permission", 800), keyAt: NOW - 800 - HOOK_LAG_MS - 1 })).toEqual({ state: "waiting", wait: "permission", by: "hook" });
    // P1b: answered from the card (no key): output that means work after the wait ends it, the spinner of the tool run
    const spin = (from: number, to: number) => Array.from({ length: Math.floor((to - from) / 300) + 1 }, (_, k) => ({ at: from + k * 300, line: false }));
    expect(hookState({ now: NOW, working: true, beats: spin(NOW - 2_400, NOW - 100), hook: hook("permission", 5_000) })).toBeNull();
    expect(hookState({ now: NOW, working: false, beats: spin(NOW - 2_400, NOW - 100), hook: hook("question", 5_000) })).toBeNull();
    // a progress report alone (OSC 9;4 may hold through a dialog) does not end it
    expect(run({ hook: hook("permission", 5_000), working: true })).toEqual({ state: "waiting", wait: "permission", by: "hook" });
    // review R5: the spinner that ran up to the dialog is not evidence the turn moved on after it; only beats after the
    // event count, so the wait shows at once
    expect(run({ hook: hook("permission", 300), working: true, beats: spin(NOW - 3_000, NOW - 400) })).toEqual({ state: "waiting", wait: "permission", by: "hook" });
    expect(run({ hook: hook("permission", 300), working: true, beats: [...spin(NOW - 3_000, NOW - 400), { at: NOW - 200, line: false }] })).toEqual({ state: "waiting", wait: "permission", by: "hook" });
  });

  it("a finished turn is done only while nothing shows work after it (review S2: the person's own Stop hook can block it)", () => {
    expect(hookState({ now: NOW, working: true, hook: hook("stop", 2_000) })).toBeNull();
    expect(run({ hook: hook("stop", 2_000), working: true, tail: tail({ turn: "done" }, 60_000) })).toEqual({ state: "working", by: "work" });
    expect(run({ hook: hook("stop", 2_000), working: false })).toEqual({ state: "done", by: "hook" });
  });

  it("the person's key, an Enter, the screen, background work and an earlier run end the hook's say", () => {
    // a key after the approval opened: they met it; the other sources decide
    expect(hookState({ now: NOW, working: false, hook: hook("permission", 5_000), keyAt: NOW - 1_000 })).toBeNull();
    expect(run({ hook: hook("permission", 5_000), keyAt: NOW - 5_000 - HOOK_LAG_MS - 1 })).toEqual({ state: "waiting", wait: "permission", by: "hook" });
    // an Enter after a finished turn is a new prompt
    expect(run({ hook: hook("stop", 5_000), enterAt: NOW - 1_000, tail: tail({ turn: "done" }, 30_000) })).toEqual({ state: "working", by: "enter" });
    // keys while it works do not stop a turn
    expect(run({ hook: hook("prompt", 5_000), keyAt: NOW - 1_000 })).toEqual({ state: "working", by: "hook" });
    // an interrupted prompt sends no Stop: with no work and nothing written for 6 s it expires into rule 58's reading
    expect(hookState({ now: NOW, working: false, hook: hook("prompt", QUIET_CLOSE_MS), tail: tail({ turn: "done" }, 60_000) })).toBeNull();
    expect(run({ hook: hook("prompt", QUIET_CLOSE_MS), working: true })).toEqual({ state: "working", by: "hook" });
    expect(run({ hook: hook("prompt", QUIET_CLOSE_MS - 1) })).toEqual({ state: "working", by: "hook" });
    // a dialog on the screen the hooks did not tell of
    expect(run({ hook: hook("prompt", 100), screen: "question" })).toEqual({ state: "waiting", wait: "question", by: "screen" });
    // background work still running after the turn: not done
    expect(hookState({ now: NOW, working: false, hook: hook("stop", 100), background: 1 })).toBeNull();
    // an event from before the row started (an earlier run of the same conversation)
    expect(hookState({ now: NOW, working: false, hook: hook("permission", 60_000), since: NOW - 10_000 })).toBeNull();
    expect(hookState({ now: NOW, working: false, hook: { event: "stop", at: Number.NaN } })).toBeNull();
  });
});

describe("the poll", () => {
  afterEach(() => {
    vi.useRealTimers();
    clearAgentStates();
  });

  it("asks the shell for the rows with Claude Code or Codex in front, and tells of a change once", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(NOW);
    const asked: unknown[] = [];
    const changes: [string, string | null][] = [];
    const models: string[] = [];
    let facts: ShellFacts[] = [{ pty: 7, status: "waiting", waitingFor: "permission", tail: { turn: "open", model: "claude-opus-5-5", changedAt: NOW } }];
    const stop = startAgentStatePoll(
      {
        rows: () => [
          { id: "a", pty: 7, agent: "claude", conversation: "11111111-2222-4333-8444-555555555555" },
          { id: "g", pty: 8, agent: "grok" },
        ],
        ask: async (a) => {
          asked.push(a);
          return facts;
        },
        listOk: () => true,
        local: () => ({ working: false }),
        changed: (id, s) => changes.push([id, s ? `${s.state}:${s.wait ?? ""}` : null]),
        model: (_, m) => models.push(m),
      },
      1_000,
    );
    await vi.advanceTimersByTimeAsync(1_000);
    expect(asked).toEqual([[{ pty: 7, agent: "claude", conversation: "11111111-2222-4333-8444-555555555555", list: true }]]);
    expect(changes).toEqual([["a", "waiting:permission"]]);
    expect(agentStateOf("a")?.wait).toBe("permission");
    expect(models).toEqual(["claude-opus-5-5"]);
    // the same answer again: no change
    await vi.advanceTimersByTimeAsync(1_000);
    expect(changes.length).toBe(1);
    facts = [{ pty: 7, status: "busy", tail: { turn: "open", changedAt: NOW } }];
    await vi.advanceTimersByTimeAsync(1_000);
    expect(changes.at(-1)).toEqual(["a", "working:"]);
    expect(vi.getTimerCount()).toBe(1); // only the next tick, no deadlines from the three quick answers
    stop();
    expect(vi.getTimerCount()).toBe(0);
  });

  it("a rejected ask drops its deadline and the next tick still asks", async () => {
    vi.useFakeTimers();
    const ask = vi.fn(async () => { throw new Error("shell unavailable"); });
    const stop = startAgentStatePoll(
      {
        rows: () => [{ id: "a", pty: 7, agent: "codex" }],
        ask,
        listOk: () => false,
        local: () => ({ working: false, screen: "approve" }),
        changed: vi.fn(),
        model: vi.fn(),
      },
      1_000,
    );
    await vi.advanceTimersByTimeAsync(2_000);
    expect(ask).toHaveBeenCalledTimes(2);
    expect(agentStateOf("a")?.by).toBe("screen");
    expect(vi.getTimerCount()).toBe(1);
    stop();
    expect(vi.getTimerCount()).toBe(0);
  });

  it("stopping with an ask in flight clears its deadline immediately and ignores the late answer", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(NOW);
    let answer!: (facts: ShellFacts[]) => void;
    const changed = vi.fn();
    const model = vi.fn();
    const edits = vi.fn();
    const stop = startAgentStatePoll(
      {
        rows: () => [{ id: "a", pty: 7, agent: "codex" }],
        ask: () => new Promise<ShellFacts[]>((resolve) => { answer = resolve; }),
        listOk: () => false,
        local: () => ({ working: false, screen: "approve" }),
        changed,
        model,
        edits,
      },
      1_000,
    );
    await vi.advanceTimersByTimeAsync(1_000);
    expect(vi.getTimerCount()).toBe(1);
    stop();
    expect(vi.getTimerCount()).toBe(0);
    answer([{ pty: 7, tail: { turn: "open", model: "gpt-5", changedAt: NOW } }]);
    await vi.advanceTimersByTimeAsync(ASK_TIMEOUT_MS);
    expect(agentStateOf("a")).toBeUndefined();
    expect(changed).not.toHaveBeenCalled();
    expect(model).not.toHaveBeenCalled();
    expect(edits).not.toHaveBeenCalled();
    expect(vi.getTimerCount()).toBe(0);
  });

  it("asks nothing and changes nothing while the session ends, and goes on after", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(NOW);
    vi.stubGlobal("window", {});
    let asks = 0;
    const changes: [string, string | null][] = [];
    const stop = startAgentStatePoll(
      {
        rows: () => [{ id: "a", pty: 7, agent: "codex" }],
        ask: async () => {
          asks++;
          return [{ pty: 7, tail: { turn: "open", changedAt: NOW } }];
        },
        listOk: () => false,
        local: () => ({ working: false }),
        changed: (id, s) => changes.push([id, s?.state ?? null]),
        model: () => undefined,
      },
      1_000,
    );
    await onEndNotice({ ending: true, ttlMs: 120_000 });
    await vi.advanceTimersByTimeAsync(3_000);
    expect(asks).toBe(0);
    expect(changes).toEqual([]);
    await onEndNotice({ ending: false, ttlMs: 0 });
    await vi.advanceTimersByTimeAsync(1_000);
    expect(asks).toBe(1);
    expect(changes).toEqual([["a", "working"]]);
    stop();
    vi.unstubAllGlobals();
  });

  it("asks for the files edited only while the warning is on, and hands them on per row (rule 64)", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(NOW);
    let on = true;
    let rows = [{ id: "a", pty: 7, agent: "claude" }, { id: "b", pty: 8, agent: "codex" }];
    const asked: { edits?: boolean }[][] = [];
    const seen: [string, string[]][][] = [];
    const stop = startAgentStatePoll(
      {
        rows: () => rows,
        // the shell sends them only when asked (agent_state.rs); a row it says nothing of gets none
        ask: async (a) => {
          asked.push(a);
          return a[0]?.edits ? [{ pty: 7, tail: { turn: "open", changedAt: NOW, edits: [{ path: "/home/u/proj/src/app.ts", at: NOW - 1_000 }] } }] : [{ pty: 7, tail: { turn: "open", changedAt: NOW } }];
        },
        listOk: () => false,
        local: () => ({ working: false }),
        changed: () => undefined,
        model: () => undefined,
        editsOk: () => on,
        edits: (s) => seen.push(s.map((x) => [x.row.id, x.edits.map((e) => e.path)])),
      },
      1_000,
    );
    await vi.advanceTimersByTimeAsync(1_000);
    expect(asked.at(-1)!.map((a) => a.edits)).toEqual([true, true]);
    expect(seen.at(-1)).toEqual([["a", ["/home/u/proj/src/app.ts"]], ["b", []]]);
    on = false;
    await vi.advanceTimersByTimeAsync(1_000);
    expect(asked.at(-1)!.map((a) => a.edits)).toEqual([undefined, undefined]);
    expect(seen.at(-1)).toEqual([["a", []], ["b", []]]);
    // no row left: told so, so what was kept goes
    rows = [];
    await vi.advanceTimersByTimeAsync(1_000);
    expect(seen.at(-1)).toEqual([]);
    stop();
  });

  it("reads hook records only while the switch is on, only for Claude Code rows omher started, with the list's own time (rule 66)", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(NOW);
    let on = true;
    const asked: { pty: number; hooks?: boolean; list: boolean }[][] = [];
    const changes: [string, string | null][] = [];
    // the shell's list answer is 3 s old (it keeps one per Claude home for 4 s); the approval opened after it
    const facts = (): ShellFacts[] => [
      { pty: 7, status: "busy", listAt: Date.now() - 3_000, tail: { turn: "open", changedAt: Date.now() - 2_000 }, hook: { event: "permission", at: Date.now() - 500, tool: "Bash" } },
      { pty: 8, status: "busy", listAt: Date.now() - 3_000, tail: { turn: "open", changedAt: Date.now() - 2_000 }, hook: { event: "permission", at: Date.now() - 500 } },
    ];
    const stop = startAgentStatePoll(
      {
        rows: () => [
          { id: "a", pty: 7, agent: "claude", conversation: "11111111-2222-4333-8444-555555555555", hooks: true, since: NOW - 60_000 },
          // a Claude Code typed into a Shell row: omher gave it no hooks
          { id: "s", pty: 8, agent: "claude", conversation: "22222222-2222-4333-8444-555555555555" },
          { id: "c", pty: 9, agent: "codex", hooks: true },
        ],
        ask: async (a) => {
          asked.push(a);
          // as the shell: a hook record only when asked for it
          return facts().map((f) => (a.find((x) => x.pty === f.pty)?.hooks ? f : { ...f, hook: null }));
        },
        listOk: () => true,
        local: () => ({ working: true }),
        activity: () => 0,
        changed: (id, s) => changes.push([id, s ? `${s.state}:${s.wait ?? ""}:${s.by}` : null]),
        model: () => undefined,
        hooksOk: () => on,
      },
      1_000,
    );
    await vi.advanceTimersByTimeAsync(1_000);
    expect(asked.at(-1)!.map((a) => [a.pty, a.hooks])).toEqual([[7, true], [8, undefined], [9, undefined]]);
    expect(agentStateOf("a")).toEqual({ state: "waiting", wait: "permission", by: "hook" });
    expect(agentStateOf("s")?.by).toBe("list");
    // the next tick takes the kept list answer with its time: the hook still decides
    await vi.advanceTimersByTimeAsync(1_000);
    expect(asked.at(-1)!.find((a) => a.pty === 7)?.list).toBe(false);
    expect(agentStateOf("a")?.by).toBe("hook");
    // switched off: nothing is asked for, and the row is what the other sources say
    on = false;
    await vi.advanceTimersByTimeAsync(1_000);
    expect(asked.at(-1)!.every((a) => a.hooks === undefined)).toBe(true);
    expect(agentStateOf("a")).toEqual({ state: "working", by: "list" });
    expect(changes.filter(([id]) => id === "a").map(([, s]) => s)).toEqual(["waiting:permission:hook", "working::list"]);
    stop();
  });

  it("a row that is gone forgets its state", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(NOW);
    let rows = [{ id: "a", pty: 7, agent: "codex" }];
    const changes: [string, string | null][] = [];
    const stop = startAgentStatePoll(
      {
        rows: () => rows,
        ask: async () => [{ pty: 7, tail: { turn: "open", changedAt: NOW } }],
        listOk: () => false,
        local: () => ({ working: false }),
        changed: (id, s) => changes.push([id, s?.state ?? null]),
        model: () => undefined,
      },
      1_000,
    );
    await vi.advanceTimersByTimeAsync(1_000);
    rows = [];
    await vi.advanceTimersByTimeAsync(1_000);
    expect(changes).toEqual([
      ["a", "working"],
      ["a", null],
    ]);
    expect(agentStateOf("a")).toBeUndefined();
    stop();
  });

  it("a reply that never comes does not stop the poll, and no second ask goes out while one is out (S1)", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(NOW);
    let asks = 0;
    const changes: [string, string | null][] = [];
    const stop = startAgentStatePoll(
      {
        rows: () => [{ id: "a", pty: 7, agent: "codex" }],
        // the shell never answers the first ask
        ask: () => (++asks === 1 ? new Promise<ShellFacts[]>(() => undefined) : Promise.resolve([{ pty: 7, tail: { turn: "open", changedAt: Date.now() } }])),
        listOk: () => false,
        local: () => ({ working: false, screen: "approve" }),
        changed: (id, s) => changes.push([id, s ? `${s.state}:${s.by}` : null]),
        model: () => undefined,
      },
      1_000,
    );
    await vi.advanceTimersByTimeAsync(1_000 + ASK_TIMEOUT_MS);
    // the poll went on without the answer: the screen's dialog is the row's state
    expect(changes).toEqual([["a", "waiting:screen"]]);
    expect(asks).toBe(1);
    await vi.advanceTimersByTimeAsync(5_000);
    // still out: not asked again yet
    expect(asks).toBe(1);
    // an ask out longer than ASK_STALE_MS is given up: the next tick asks again
    await vi.advanceTimersByTimeAsync(ASK_STALE_MS);
    expect(asks).toBeGreaterThan(1);
    stop();
  });

  it("Claude Code's list is asked less often while its answer stays the same and the row is quiet, at once again on activity, and not while the screen shows a dialog (S5)", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(NOW);
    const listed: number[] = [];
    let stirred = 0;
    let screen: "approve" | null = null;
    const stop = startAgentStatePoll(
      {
        rows: () => [{ id: "a", pty: 7, agent: "claude", conversation: "11111111-2222-4333-8444-555555555555" }],
        ask: async (a) => {
          if (a[0]!.list) listed.push(Date.now() - NOW);
          return [{ pty: 7, ...(a[0]!.list ? { status: "idle" as const } : {}) }];
        },
        listOk: () => true,
        local: () => ({ working: false, screen }),
        activity: () => stirred,
        changed: () => undefined,
        model: () => undefined,
      },
      1_000,
    );
    await vi.advanceTimersByTimeAsync(62_000);
    // 4 s, then twice as long each time the answer was the same with nothing happening in the row
    expect(listed).toEqual([1_000, 5_000, 13_000, 29_000, 61_000]);
    // the row prints or the person types: asked again once 4 s passed since the last
    stirred = NOW + 62_500;
    await vi.advanceTimersByTimeAsync(4_000);
    expect(listed.at(-1)).toBe(65_000);
    // the idle state was kept from the list between asks (not lost on the ticks that did not ask)
    expect(agentStateOf("a")?.by).toBe("list");
    // a dialog on screen decides: the list is not run for it
    screen = "approve";
    stirred = NOW + 70_000;
    const n = listed.length;
    await vi.advanceTimersByTimeAsync(10_000);
    expect(listed.length).toBe(n);
    stop();
  });
});

describe("a program's own OSC 7501 report (rule 79)", () => {
  afterEach(() => {
    vi.useRealTimers();
    clearAgentStates();
  });
  const blocked: AgentState = { state: "waiting", wait: "permission", reason: "Approve deploy?", by: "report" };

  it("a Claude Code or Codex row: the CLI's own sources decide while they speak; the report fills only their silence", () => {
    // the list says busy, the transcript runs, the screen shows a menu: the report never flips them
    expect(run({ list: { status: "busy" }, report: blocked })).toEqual({ state: "working", by: "list" });
    expect(run({ tail: tail({ turn: "open" }, 1_000), report: blocked })).toEqual({ state: "working", by: "transcript" });
    expect(run({ list: { status: "idle" }, report: blocked })).toEqual({ state: "idle", by: "list" });
    expect(run({ screen: "question", report: blocked })).toEqual({ state: "waiting", wait: "question", by: "screen" });
    expect(run({ list: { status: "waiting", waitingFor: "permission" }, report: { state: "done", by: "report" } })).toEqual({ state: "waiting", wait: "permission", by: "list" });
    // nothing from the CLI: the report says it
    expect(run({ report: blocked })).toEqual({ state: "waiting", wait: "permission", by: "report" });
    expect(run({ working: true, report: { state: "done", by: "report" } })).toEqual({ state: "done", by: "report" });
    expect(run({})).toBeNull();
  });

  it("a row the poll leaves to it shows a report at once; idle or clear takes it back to its output's rule", () => {
    expect(setReport("g", blocked, false)).toBe(true);
    expect(agentStateOf("g")).toEqual(blocked);
    expect(needsYou(agentStateOf("g"))).toBe(true);
    expect(setReport("g", { state: "working", by: "report" }, false)).toBe(true);
    expect(agentStateOf("g")?.state).toBe("working");
    expect(setReport("g", null, false)).toBe(true);
    expect(agentStateOf("g")).toBeUndefined();
    expect(reportOf("g")).toBeUndefined();
  });

  it("a Claude Code row's report waits for the poll, which lets it fill only while the CLI is silent", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(NOW);
    let facts: ShellFacts[] = [{ pty: 7, status: "busy", tail: { turn: "open", changedAt: NOW } }];
    const changes: string[] = [];
    const stop = startAgentStatePoll(
      {
        rows: () => [{ id: "a", pty: 7, agent: "claude" }],
        ask: async () => facts,
        listOk: () => true,
        local: () => ({ working: false }),
        changed: (_, s) => changes.push(s ? `${s.state}:${s.by}` : "-"),
        model: () => undefined,
      },
      1_000,
    );
    await vi.advanceTimersByTimeAsync(1_000);
    expect(changes).toEqual(["working:list"]);
    // a report arrives: kept, not shown over the busy list
    expect(setReport("a", blocked, true)).toBe(false);
    expect(agentStateOf("a")?.state).toBe("working");
    await vi.advanceTimersByTimeAsync(1_000);
    expect(agentStateOf("a")).toMatchObject({ state: "working", by: "list" });
    // the CLI goes silent: the report fills in
    facts = [];
    await vi.advanceTimersByTimeAsync(1_000);
    expect(agentStateOf("a")).toMatchObject({ state: "waiting", wait: "permission", by: "report" });
    stop();
  });
});
