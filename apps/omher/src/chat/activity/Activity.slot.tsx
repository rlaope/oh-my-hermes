// One activity disclosure per turn. Keep the answer visible and the log inline.
// Local choices belong to this turn, including while its details are unmounted.
import { useId, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore, type KeyboardEvent, type ReactNode } from "react";
import type { SlotProps } from "../../features";
import { isStalled, liveWorkStatus, openAskKind } from "../../state/workStatus";
import { ERRORS_KEPT, getStore, liveLabel, subagentEnded, THINKING, WAIT_LABEL, WORKING, type Step } from "../../state/store";
import { maskSecrets } from "../../lib/secrets";
import { ChevronRight, OmhBookIcon, SearchIcon, TerminalIcon } from "../../ui";
import { elapsed } from "../../app/time";
import { useClock } from "../../app/clock";
import { t, t as tr, tx, type Key } from "../../i18n";
import { FanoutCard, linkFrom, rowMs } from "./Subagents";
import { DiffView, PlanList, ThinkingText } from "./Work";
import { COMPUTER_TOOL, computerLine } from "./computerSteps";
import { browserLine, isBrowserSentence } from "./browserSteps";
import { Lightbox } from "../parts/Media";
import { ERROR_OPEN_CAP, ERROR_SHOWN, StepText } from "./StepText";
import { liveVerb, stepVerb } from "./verbs";
import { parseOmhRecallStatus } from "./recallStatus";
import { compactAgents } from "./subagentView";
import { activeStepIndex, commandRows, completedAction, failedSteps, fileLabels, groupMs, groupSteps, groupTitle, headline, liveAction, recentActions, recovery, showsClippedCommand, stepMs, totalSteps, whyLine, type FileLabel } from "./groups";
import { SkillBundle } from "./SkillBundle";
import "./activity.css";

/** A fan-out still counts as running this long after its last event, though its turn ended (background). */
const FANOUT_QUIET_MS = 10 * 60_000;

export const slot = "activity";

/** A computer_use step reads as one sentence of its action and app (computerSteps.ts), never what the bot typed; a
 *  browser step as its label or action (browserSteps.ts), and `browser_cdp` as its verb and its method, never its
 *  params. Every other tool's verb comes from verbs.ts, the one table the running line uses too. */
const DAG_STATUS: Record<string, Key> = { failed: "act.dag.failed", working: "act.dag.working", stopped: "act.dag.stopped", returned: "act.dag.returned" };
/** Code-like details (commands, paths, URLs) render in mono; prose (a subagent's goal) stays text. */
const isCode = (name: string) => !["delegate_task", "web_search"].includes(name);

/** Step duration in the current language: "0.4s" / "0.4초" under a second (never "0.0"), else "38s" / "2m 41s". */
function stepTime(ms: number): string {
  return ms < 1000 ? tr("unit.s", { n: Math.max(0.1, ms / 1000).toFixed(1) }) : elapsed(ms);
}

interface Label {
  verb: string;
  code?: string;
}

/** A tooltip and its accessible description should add something to the
 *  visible heading. A read path or step number does, a repeated status doesn't. */
function extraDetail(label: Label, word: string): Label | null {
  if (label.verb === WORKING || label.verb === THINKING) return null;
  const plain = (s: string) => (parseOmhRecallStatus(s)?.text ?? s).trim().replace(/\s+/g, " ").replace(/(?:…|\.{3})$/, "").trimEnd();
  const detail = plain(label.code ? `${label.verb} ${label.code}` : label.verb);
  return detail && detail !== plain(word) ? label : null;
}

function LabelView({ label }: { label: Label }) {
  const recall = !label.code ? parseOmhRecallStatus(label.verb) : null;
  if (recall) {
    return (
      <span className="omh-recall-status" data-testid="omh-recall-status">
        <OmhBookIcon size={13} className="omh-recall-ic" />
        <span className="omh-recall-t">{recall.text}</span>
      </span>
    );
  }
  return (
    <>
      {label.verb}
      {label.code && (
        <>
          {" "}
          <code>{label.code}</code>
        </>
      )}
    </>
  );
}

/** "Assigned `t8-site` to a subagent · working": one plain line per dag part a delegate_task handed out. The
 *  status is read-only (nothing here reassigns); the run link opens the Runs tab on that run. */
function DagRows({ step, live, chat }: { step: Step; live: boolean; chat?: string }) {
  const running = step.endedAt === undefined;
  const status = step.stopped ? "stopped" : step.ok === false ? "failed" : running ? (live ? "working" : "stopped") : "returned";
  return (
    <>
      {step.dag!.map((d) => (
        <div key={`${d.run}/${d.node}`} className={`act-step act-dag${!step.stopped && step.ok === false ? " fail" : ""}`} tabIndex={-1} data-testid="activity-dag">
          <span className="v prose">
            {tx("act.assigned", { node: <code>{d.node}</code> })}
          </span>
          <span className={`act-dag-st ${status}`} data-testid="activity-dag-status">
            {tr(DAG_STATUS[status])}
          </span>
          <button
            type="button"
            className="act-dag-open"
            onClick={() => getStore().actions.openRun(d.run, chat ? linkFrom(getStore().getState(), chat) : undefined)}
            data-testid="activity-dag-open"
            title={t("plans.open", { name: d.run })}
          >
            {d.run}
          </button>
        </div>
      ))}
    </>
  );
}

/** A stopped step's time: how long it had run at Stop, or, when the agent later said it finished, that it kept
 *  running and how long the command ran in all (from its own start, by the agent's count). */
function stoppedTime(step: Step, ms: number): string {
  if (!step.late) return stepTime(ms);
  return tr(step.late.ok ? "act.stepLate" : "act.stepLateFailed", { t: stepTime(step.late.ms) });
}

/** The screenshot a browser or computer step captured (rule 53): a small thumbnail that opens the image lightbox. The
 *  lightbox keeps the image it opened with until the person closes it, even when the page's bound (SHOTS_TOTAL) drops
 *  the thumbnail meanwhile; StepRow renders this for every step so it stays mounted then. */
function StepShot({ url, line }: { url?: string; line: string }) {
  const [viewing, setViewing] = useState<string | null>(null);
  const name = tr("act.shot", { step: line });
  return (
    <>
      {url && (
        <button
          type="button"
          className="act-shot"
          data-testid="activity-step-shot"
          aria-label={tr("act.shotOpen", { step: line })}
          title={name}
          onClick={() => setViewing(url)}
        >
          <img src={url} alt="" draggable={false} />
        </button>
      )}
      {viewing && <Lightbox url={viewing} name={name} onClose={() => setViewing(null)} />}
    </>
  );
}

/** The group name and its command preview share a key. Errors and diffs open independently. */
interface Disclosure {
  preview: boolean;
  detail: boolean;
  toggle: (show: boolean, command: boolean, detail: boolean) => void;
}

function ToolIcon({ name }: { name: string }) {
  if (name === "terminal") return <TerminalIcon size={15} />;
  if (name === "search_files" || name === "web_search") return <SearchIcon />;
  if (name === "skill_view" || name === "skill_use") return <OmhBookIcon size={14} />;
  if (name === "read_file" || name === "web_extract" || name === "write_file" || name === "patch" || name === "lsp_rename")
    return (
      <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.3" strokeLinejoin="round" aria-hidden>
        <path d="M3 1.5h6l4 4v9H3zM9 1.5v4h4M5.5 8.5h5m-5 2.5h4" />
      </svg>
    );
  return null;
}

/** The live marker shares the completed tool column. Only name a tool when its
 *  own verb is on screen — a retry or resumed label can override that verb. */
function LiveGlyph({ name = "" }: { name?: string }) {
  const kind = name === "terminal" ? "terminal"
    : name === "read_file" || name === "web_extract" ? "read"
    : name === "search_files" || name === "web_search" ? "search"
    : "working";
  return (
    <span key={kind} className="act-glyph" data-testid="activity-glyph" data-kind={kind} aria-hidden>
      {kind === "terminal" ? (
        <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round">
          <rect x="1.5" y="2" width="13" height="12" rx="2.5" />
          <path d="m4.5 6 2 2-2 2" />
          <path className="act-cursor" d="M8.5 10h3" />
        </svg>
      ) : kind === "working" ? (
        <svg viewBox="0 0 16 16" fill="currentColor">
          <circle cx="3" cy="8" r="1.35" />
          <circle cx="8" cy="8" r="1.35" />
          <circle cx="13" cy="8" r="1.35" />
        </svg>
      ) : <ToolIcon name={name} />}
    </span>
  );
}

/** One step row. `io` (a read-only session view, `src/harness/AgentChat`): the call's full input and result, shown
 *  under the row when it is opened, the way a file edit opens to its diff. `shot`: the step's screenshot (rule 53).
 *  A terminal step with a `# comment` label reads as that label, and opens to its command (already visible in an open group).
 *  A failed step has a red edge and, under it, the first line of why it failed ("no output" without a reason) and
 *  `recover`'s soft note; when its end said why (rule 57) it opens to that text: its first ERROR_SHOWN lines, "+N
 *  lines" for the rest. Each opened block copies, renders colour codes, and shows Raw. */
export function StepRow({
  step,
  chat,
  live,
  now,
  io,
  shot,
  recover,
  grouped,
  file,
  disclosure,
}: {
  step: Step;
  /** The key of the chat the step is in, for its run links; absent, they are of the conversation on screen. */
  chat?: string;
  live: boolean;
  now: number;
  io?: { input: string; result: string };
  shot?: string;
  recover?: "carried" | "unrecovered" | null;
  grouped?: boolean;
  file?: FileLabel;
  disclosure?: Disclosure;
}) {
  // a file edit that carries its change opens to it (closed by default: a long change never moves the chat)
  const [localOpen, setLocalOpen] = useState(false);
  if (step.name === "delegate_task" && step.dag?.length) return <DagRows step={step} live={live} chat={chat} />;
  const stopped = !!step.stopped;
  const failed = step.ok === false && !stopped;
  const running = step.endedAt === undefined;
  const ms = stepMs(step, now);
  const diff = step.diff?.length ? step.diff : null;
  const error = failed && step.error ? step.error : null;
  // its text was dropped for newer failures (ERRORS_KEPT): it still opens, to say so
  const dropped = failed && !error && !!step.errorDropped;
  // a labelled command: the label is the title, the command itself is what the row opens to
  const labelled = !!step.label && step.name === "terminal" && !grouped;
  // Only a bridge that saw the original newline can distinguish a header from a
  // one-line comment. Never strip text based on the label alone or an unchecked offset.
  let preview = step.detail;
  if (step.name === "terminal" && step.label && step.commandAt && Number.isInteger(step.commandAt)) {
    const chars = Array.from(preview);
    const at = step.commandAt;
    if (at > 0 && at < chars.length && chars[at - 1] === " " && chars[0] === "#" &&
        chars.slice(0, at).join("").replace(/^#+/, "").trim() === step.label) {
      preview = chars.slice(at).join("");
    }
  }
  const command = labelled && preview ? preview : null;
  const why = failed && !dropped && !step.untimed ? (error ? whyLine(error) : "") || tr("act.noOutput") : null;
  const hasContent = !!diff || !!io || !!error || dropped;
  const pathOnly = !!file && !hasContent;
  const hasDetail = !!file || hasContent;
  const opens = hasDetail || !!command;
  const diffOpen = disclosure ? (hasDetail ? disclosure.detail : disclosure.preview) : localOpen;
  const toggle = () => {
    if (disclosure) disclosure.toggle(!diffOpen, !!command, hasDetail);
    else setLocalOpen(!diffOpen);
  };
  const cu =
    step.name === COMPUTER_TOOL
      ? computerLine(step.action, step.detail, false)
      : isBrowserSentence(step.name)
        ? browserLine(step.name, step.action, step.detail, false)
        : null;
  const pic = <StepShot url={shot} line={cu ?? (labelled ? step.label! : step.detail ? `${stepVerb(step.name)} ${step.detail}` : stepVerb(step.name))} />;
  const row = (
    <div
      className={`act-step${step.name === "skill_view" || step.name === "skill_use" ? " act-step-skill" : ""}${failed ? " fail" : ""}${stopped ? " stopped" : ""}${opens ? " has-diff" : ""}${diffOpen ? " open" : ""}`}
      data-testid="activity-step"
      data-tool={step.name}
      data-step-id={step.id}
      title={file && step.detail}
      aria-description={file && step.detail}
      tabIndex={opens ? 0 : failed ? -1 : undefined}
      data-ok={stopped ? "stopped" : failed ? "false" : running ? "running" : step.untimed && step.ok === undefined ? "unknown" : "true"}
      {...(step.late ? { "data-late": step.late.ok ? "done" : "failed" } : {})}
      {...(opens
        ? {
            role: "button",
            "aria-expanded": diffOpen,
            onClick: toggle,
            onKeyDown: (e: KeyboardEvent<HTMLDivElement>) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                e.currentTarget.click();
              }
            },
          }
        : {})}
    >
      {opens && !labelled && !pathOnly && <span className="act-chev" aria-hidden><ChevronRight size={12} /></span>}
      {failed && <span className="act-failure" role="img" aria-label={tr("act.stepFailed")}>!</span>}
      {!grouped && !failed && !stopped && !running && !io && (!opens || labelled || pathOnly) && <ToolIcon name={step.name} />}
      {stopped && <span className="act-ic interrupted" aria-hidden>■</span>}
      {running && live && !stopped && <span className="act-pulse" data-testid="activity-step-now" aria-hidden />}
      {(!grouped || !step.detail) && <span className="k">{stopped ? tr("act.stoppedVerb") : labelled ? step.label : (cu ?? stepVerb(step.name))}</span>}
      {opens && labelled && <span className="act-chev" aria-hidden><ChevronRight size={12} /></span>}
      {cu !== null
        ? stopped && <span className="v prose">{cu}</span>
        : labelled
          ? stopped && <span className="v prose">{step.label}</span>
          : step.detail &&
        (file ? (
          <code className="v act-file">
            {file.name}
            {file.folder && <span className="act-folder"> {file.folder}</span>}
          </code>
        ) : isCode(step.name) ? (
          <code className="v" data-testid={grouped && step.label ? "activity-step-raw" : undefined} title={preview}>
            {preview}
          </code>
        ) : (
          <span className="v prose" title={step.detail}>
            {step.detail}
          </span>
        ))}
      {pathOnly && <span className="act-file-cue" aria-hidden><ChevronRight size={12} /></span>}
      {!opens && pic}
      <span className="s" data-testid="activity-step-time">
        {ms === undefined ? "" : running && live ? "…" : stopped ? stoppedTime(step, ms) : stepTime(ms)}
      </span>
    </div>
  );
  // Expanding all previews does not open any error, diff or transcript input/output.
  const under = (
    <>
      {file && diffOpen && <code className="act-raw act-path">{step.detail}</code>}
      {command && (disclosure?.preview ?? diffOpen) && (
        <code className="act-raw" data-testid="activity-step-raw" title={command}>
          {command}
        </code>
      )}
      {why !== null && (
        <span className="act-why" data-testid="activity-step-why" title={why}>
          {why}
        </span>
      )}
      {failed && recover && (
        <span className={`act-rec ${recover}`} data-testid="activity-step-recovery">
          {tr(recover === "carried" ? "act.carried" : "act.unrecovered")}
        </span>
      )}
    </>
  );
  if (!opens)
    return (
      <>
        {row}
        {under}
      </>
    );
  return (
    <>
      {row}
      {under}
      {pic}
      {diffOpen && diff && <DiffView files={diff} />}
      {diffOpen && error && (
        <div className="act-io" data-testid="activity-step-error">
          <StepText
            text={error}
            kind="error"
            label={tr("act.error")}
            testId="activity-step-error-block"
            fold={{ shown: ERROR_SHOWN, cap: ERROR_OPEN_CAP }}
            note={step.errorCut ? tr("act.errorCut") : undefined}
          />
        </div>
      )}
      {diffOpen && dropped && (
        <div className="act-io" data-testid="activity-step-error">
          <div className="act-tx error" data-testid="activity-step-error-block">
            <div className="act-tx-h">
              <span className="act-tx-l">{tr("act.error")}</span>
            </div>
            <div className="act-tx-note" data-testid="activity-step-error-dropped">
              {tr("act.errorDropped", { n: ERRORS_KEPT })}
            </div>
          </div>
        </div>
      )}
      {diffOpen && io && (
        <div className="act-io" data-testid="activity-step-io">
          {io.input && <StepText text={io.input} kind="in" label={tr("act.input")} testId="activity-step-input" />}
          {io.result && <StepText text={io.result} kind={failed ? "error" : "out"} label={tr(failed ? "act.error" : "act.result")} testId="activity-step-result" />}
        </div>
      )}
    </>
  );
}

function GroupRow({ steps, chat, label, live, now, disclosureFor, shotOf, files }: {
  steps: Step[];
  chat: string;
  label?: string;
  live: boolean;
  now: number;
  disclosureFor: (step: Step, defaultOpen?: boolean) => Disclosure;
  shotOf: (id: string) => string | undefined;
  files?: ReadonlyMap<Step, FileLabel>;
}) {
  const first = steps[0];
  const skillGroup = first.name === "skill_view" || first.name === "skill_use";
  const disclosure = disclosureFor(first, skillGroup);
  const shown = disclosure.preview;
  const ms = groupMs(steps, now);
  return (
    <>
      <button
        type="button"
        className="act-step act-grp"
        data-testid="activity-group"
        data-step-id={first.id}
        data-n={steps.length}
        aria-expanded={shown}
        onClick={() => disclosure.toggle(!shown, true, false)}
      >
        <ToolIcon name={first.name} />
        <span className="k">{groupTitle(first.name, label)}</span>
        <span className="act-chev" aria-hidden><ChevronRight size={12} /></span>
        {ms !== undefined && <span className="s" data-testid="activity-group-time">{stepTime(ms)}</span>}
      </button>
      {shown && (
        <div className={`act-grp-in${skillGroup ? " act-grp-skills" : ""}`} data-testid="activity-group-steps">
          {steps.map((s) => (
            <StepRow
              key={s.id} step={s} chat={chat} live={live} now={now} grouped
              shot={s.untimed ? undefined : shotOf(s.id)}
              file={files?.get(s)}
              disclosure={files?.has(s) ? disclosureFor(s) : undefined}
            />
          ))}
        </div>
      )}
    </>
  );
}

/** Names are optional. For an unnamed bot child use the tool verb, never
 *  the task prompt or the arguments of its current command. */
function AgentSummary({ group, expanded, toggle }: {
  group: NonNullable<ReturnType<typeof compactAgents>>;
  expanded: boolean;
  toggle: () => void;
}) {
  const names = group.subs.map((s) => headline(s.name && maskSecrets(s.name)) || (!subagentEnded(s) && s.tool ? liveVerb(s.tool) : "")).filter(Boolean);
  const labels = [...new Set(names)].slice(0, 3);
  const status = tr(group.running ? "act.agentsRunning" : "act.agentsDone");
  return (
    <button type="button" className="act-agents" aria-expanded={expanded} onClick={toggle} data-testid="activity-agents">
      <span className="act-marks" aria-hidden>
        {group.subs.slice(0, 3).map((_, i) => (
          <svg key={i} width="16" height="16" viewBox="0 0 16 16" fill="currentColor">
            <path d="M8 1a6.5 6.5 0 0 1 6.5 6.5v5.9a1 1 0 0 1-1.6.8L11 12.8l-2.4 1.9a1 1 0 0 1-1.2 0L5 12.8l-1.9 1.4a1 1 0 0 1-1.6-.8V7.5A6.5 6.5 0 0 1 8 1Z" />
            <path d="M6 6.5v1.4m4-1.4v1.4" stroke="var(--bg)" strokeWidth="1.5" strokeLinecap="round" />
          </svg>
        ))}
      </span>
      {labels.length > 0 && <span className="act-agent-names">{labels.join(" · ")}</span>}
      <span>{status}</span>
      <span className="act-chev" aria-hidden><ChevronRight size={12} /></span>
    </button>
  );
}

const noUpdates = () => () => {};

export default function Activity({ bot, item, live, botChat, approvalAdjacent, receipts }: SlotProps["activity"]) {
  const t = item.turn;
  const [open, setOpen] = useState(false);
  const [agentsOpen, setAgentsOpen] = useState(false);
  const [previews, setPreviews] = useState<ReadonlyMap<string, boolean>>(() => new Map());
  const [details, setDetails] = useState<ReadonlyMap<string, boolean>>(() => new Map());
  const log = useRef<HTMLDivElement>(null);
  const jump = useRef(false);
  // A finishing step can become part of another group. Keep keyboard focus on
  // its new button, but never pull focus back from the composer or the header.
  const focused = useRef<HTMLElement | null>(null);
  const focusFailure = () => {
    const row = log.current?.querySelector<HTMLElement>(".act-step.fail");
    row?.focus({ preventScroll: true });
    row?.scrollIntoView({ block: "center" });
  };
  useLayoutEffect(() => {
    if (!open) focused.current = null;
    if (open && jump.current) {
      jump.current = false;
      focusFailure();
      return;
    }
    const before = focused.current;
    if (!before || before.isConnected) return;
    focused.current = null;
    if (document.activeElement !== document.body || !before.dataset.stepId) return;
    const group = groupSteps(t.steps).find((e) => e.kind === "group" && e.steps.some((s) => s.id === before.dataset.stepId));
    if (group?.kind !== "group") return;
    const target = Array.from(log.current?.querySelectorAll<HTMLElement>(".act-grp") ?? []).find((el) => el.dataset.stepId === group.steps[0].id);
    target?.focus({ preventScroll: true });
  }, [open, t.steps]);
  // the app's one clock: the elapsed time here and a subagent row's time below read the same instant
  const now = useClock(live);
  const total = elapsed((t.endedAt ?? now) - t.startedAt, t.endedAt === undefined);
  // while the line names a subagent that is still out ("Asking `Count lines of b.txt`"), its time is that subagent's,
  // the number its row in the card shows; otherwise the turn's
  const last = t.steps[t.steps.length - 1];
  const named = live && last?.name === "delegate_task" && last.endedAt === undefined && liveLabel(t).code === last.detail;
  const sub = named ? t.fanouts?.flatMap((f) => f.subs).find((x) => x.id === last.id && !subagentEnded(x)) : undefined;
  const shownTime = sub ? elapsed(rowMs(sub, now), true) : total;
  // what the details show: a delegate_task that handed out dag parts is one row per part
  const n = totalSteps(t.steps);
  const state = live ? "live" : t.outcome === "interrupted" || t.outcome === "ended" || t.outcome === "error" ? t.outcome : "done";
  const canOpen = n > 0;
  // Collapsed, finished steps have everything in the row. Opening reads current screenshots.
  // A background subagent may still update after the parent turn finishes.
  const store = getStore();
  const tracking = live || open || !!t.fanouts?.length;
  const read = () => tracking ? store.getState().chats[bot] : undefined;
  const chat = useSyncExternalStore(tracking ? store.subscribeView : noUpdates, read, read);
  const entries = open ? groupSteps(t.steps) : [];
  const files = useMemo(() => open && botChat ? fileLabels(t.steps) : undefined, [open, botChat, t.steps]);
  const commands = commandRows(entries);
  const allShown = commands.every((id) => previews.get(id));
  const toggleCommands = () => {
    const next = new Map(previews);
    for (const id of commands) next.set(id, !allShown);
    setPreviews(next);
  };
  const disclosure = (s: Step, defaultOpen = false): Disclosure => ({
    preview: previews.get(s.id) ?? defaultOpen,
    detail: details.get(s.id) ?? false,
    toggle: (show, preview, detail) => {
      if (preview) setPreviews((prev) => new Map(prev).set(s.id, show));
      if (detail) setDetails((prev) => new Map(prev).set(s.id, show));
    },
  });
  const shotOf = (id: string) => chat?.shots?.find((x) => x.id === id)?.url;
  const waiting = live && chat ? openAskKind(chat) : null;
  const besideCard = approvalAdjacent && waiting === "approval";
  const agents = botChat && !waiting && t.fanouts?.length ? compactAgents(t.fanouts, live, now) : null;
  const showAgents = !!agents && (live || !canOpen || agentsOpen);
  const showCards = !agents || (showAgents ? agentsOpen : open);
  const failed = failedSteps(t.steps);
  const warn = state === "done" && failed > 0;
  const tipId = useId();
  const action = live ? liveWorkStatus(t) : WORKING;
  const word = waiting
    ? tr(WAIT_LABEL[waiting])
    : action === WORKING ? tr("ui.working") : action === THINKING ? tr("row.thinking") : action;
  const recent = botChat && live && !waiting ? recentActions(t.steps, word, showAgents ? 1 : 2) : [];
  const scan = botChat && live && !waiting && !isStalled(chat, now) && !parseOmhRecallStatus(word);
  const active = scan ? t.steps[activeStepIndex(t.steps)] : undefined;
  const tip = live && !open && !waiting && !(t.toolStatus && last?.endedAt !== undefined)
    ? extraDetail(liveLabel(t), word) : null;
  const title = state === "done" && !warn ? completedAction(t.steps) : null;
  // a finished turn that ran no step has no line (the Timeline drops its row unless thinking shows under it)
  const bare = (state === "done" || besideCard) && n === 0 && !t.skills.length;
  let summary: ReactNode = "";
  if (warn) {
    const fail = <span className="act-fail-n">{tr("act.nFailed", { k: failed, n })}</span>;
    summary = t.resumed || t.steps.some((s) => s.untimed) ? fail : tx("act.workedFailed", { t: total, fail });
  }
  else if (state === "done" || besideCard) summary = title ?? tr("act.history");
  else if (state === "interrupted") summary = t.resumed ? tr("act.stoppedVerb") : tr("act.stopped", { t: total });
  else if (state === "ended") summary = t.resumed ? tr("ss.ended") : tr("act.ended", { t: total });
  else if (state === "error") summary = `${t.resumed ? tr("act.failed") : tr("act.failedAfter", { t: total })}${t.error ? ` · ${t.error}` : ""}`;

  return (
    <div
      className={open ? "act open" : "act"}
      data-testid="activity"
      data-state={state}
      data-failed={failed || undefined}
      onFocusCapture={(e) => {
        // Don't collapse a background worker's conversation under the reader
        // as the final child returns or a second child arrives.
        if (botChat && !agents && e.target.closest(".sa-card")) setAgentsOpen(true);
      }}
    >
      {recent.map(({ id, name, title }) => (
        <div key={id} className="act-recent" data-testid="activity-recent">
          <ToolIcon name={name} />
          <span>{title}</span>
        </div>
      ))}
      {showAgents && <AgentSummary group={agents} expanded={agentsOpen} toggle={() => setAgentsOpen((v) => !v)} />}
      {!bare && (
        <div className="act-head">
          <button
            type="button"
            className="act-h"
            data-testid="activity-toggle"
            aria-expanded={canOpen ? open : undefined}
            aria-describedby={tip ? tipId : undefined}
            disabled={!canOpen}
            onClick={() => setOpen((o) => !o)}
          >
            {scan ? (
              <LiveGlyph name={active && action === liveAction(t.steps) ? active.name : undefined} />
            ) : waiting && !besideCard ? (
              <span className="act-ic waiting" data-testid="activity-waiting" aria-hidden />
            ) : live || (state === "done" && !warn) ? null : (
              <span className={`act-ic ${warn ? "warn" : state}`} data-testid="activity-icon" aria-hidden>
                {warn || state === "error" ? "!" : "■"}
              </span>
            )}
            {live && !besideCard ? (
              <span className="act-live" data-testid="activity-text">
                {scan ? <span className="act-scan">{word}</span> : <LabelView label={{ verb: word }} />}
              </span>
            ) : (
              <span className={`act-sum${state === "error" || warn ? " wrap" : ""}`} data-testid="activity-text">
                {summary}
              </span>
            )}
            {live && !besideCard && (!t.resumed || sub) && (
              <span className="act-el" data-testid="activity-elapsed">
                {shownTime}
              </span>
            )}
            {canOpen && (
              <span className="act-chev" aria-hidden>
                <ChevronRight size={12} />
              </span>
            )}
          </button>
          {failed > 0 && (
            <button
              type="button"
              className="act-jump"
              data-testid="activity-jump-failure"
              data-timeline-anchor=""
              onClick={() => {
                if (open) focusFailure();
                else {
                  jump.current = true;
                  setOpen(true);
                }
              }}
            >
              {tr("act.jumpFailure")}
            </button>
          )}
          {t.skills.length > 0 && <SkillBundle bot={bot} names={t.skills} />}
        </div>
      )}
      {/* what the bot does now: shown while the face's ring or the line is hovered, or the
          line has focus (activity.css, chat.css) */}
      {tip && (
        <span className="act-now" id={tipId} role="tooltip" data-testid="activity-now">
          <span className="act-now-t" data-testid="activity-now-text">
            <LabelView label={tip} />
          </span>
        </span>
      )}
      {t.thinking && <ThinkingText text={t.thinking} />}
      {showCards && t.fanouts?.map((f) => (
        <FanoutCard key={f.key} fan={f} live={live || now - f.updatedAt < FANOUT_QUIET_MS} bot={bot} />
      ))}
      {open && canOpen && (
        <div
          ref={log}
          className="act-det"
          data-testid="activity-details"
          onFocusCapture={(e) => { focused.current = e.target.closest("[data-step-id]"); }}
          onBlurCapture={(e) => { if (e.relatedTarget) focused.current = null; }}
        >
          {commands.length > 1 && (
            <button type="button" className="act-raw-tog" data-testid="activity-raw-toggle" aria-pressed={allShown} onClick={toggleCommands}>
              {tr(allShown ? "act.rawHide" : "act.rawShow")}
            </button>
          )}
          {entries.map((e) =>
            e.kind === "group" ? (
              <GroupRow
                key={e.steps[0].id}
                steps={e.steps}
                chat={bot}
                label={e.label}
                live={live}
                now={now}
                disclosureFor={disclosure}
                shotOf={shotOf}
                files={files}
              />
            ) : (
              <StepRow
                key={e.step.id}
                step={e.step}
                chat={bot}
                file={files?.get(e.step)}
                live={live}
                now={now}
                shot={e.step.untimed ? undefined : shotOf(e.step.id)}
                recover={recovery(t.steps, t.steps.indexOf(e.step), live)}
                disclosure={disclosure(e.step)}
              />
            ),
          )}
          {showsClippedCommand(entries, previews) && <div className="act-tools">{tr("act.preview")}</div>}
          {receipts}
        </div>
      )}
      {/* the agent's todo list: under the step rows, so a click on the line opens the steps right below it */}
      {t.plan && t.plan.length > 0 && <PlanList items={t.plan} />}
    </div>
  );
}
