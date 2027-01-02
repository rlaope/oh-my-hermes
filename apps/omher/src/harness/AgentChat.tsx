// 서브에이전트 및 터미널 CLI 세션의 구조화된 작업 기록(`runs.node_session`)을 채팅 형태로 렌더링한다.
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Bubble } from "../chat/parts/Bubble";
import { StepRow } from "../chat/activity/Activity.slot";
import { SubagentLine } from "../chat/activity/Subagents";
import { AV, Avatar, ChevronRight, CloseIcon, Spinner } from "../ui";
import { elapsed } from "../app/time";
import { useClock } from "../app/clock";
import { useNarrow } from "../app/narrow";
import { t, type Key } from "../i18n";
import { countsOf, type AgentRun } from "../lib/runs";
import type { Bot } from "../lib/protocol";
import { modelName } from "../runs/format";
import { nodeSession, subscribeNodeSession, type NodeSessionTarget } from "./client";
import { HarnessFace, HarnessMark } from "./HarnessMark";
import { harness, harnessOf, phoneAgentLabel, type HarnessId } from "./registry";
import { applyConversationDelta, chatPieces, lastTurn, type ChatPiece, type NodeSession, type NodeSessionResult, type SessionItem } from "./session";
import "./harness.css";

const POLL_MS = 3000;
const FAST_POLL_MS = 500;

interface Crumb {
  label: string;
  target: NodeSessionTarget;
  /** 이 브레드크럼 에이전트의 하네스 및 모델 정보. */
  facts?: { kind?: string; executor?: string; model?: string; provider?: string };
}

export type LiveProgress =
  | { kind: "parallel"; text: string; detail: string }
  | { kind: "sub"; text: string; detail?: undefined }
  | { kind: "tool"; text: string; detail?: undefined }
  | { kind: "thinking"; text: string; detail?: undefined };

const TOOL_LABEL_KEY: Record<string, Key> = {
  Bash: "ac.tool.terminal",
  bash: "ac.tool.terminal",
  shell: "ac.tool.terminal",
  exec_command: "ac.tool.terminal",
  exec: "ac.tool.terminal",
  local_shell: "ac.tool.terminal",
  local_shell_call: "ac.tool.terminal",
  terminal: "ac.tool.terminal",
  run_command: "ac.tool.terminal",
  Read: "ac.tool.read",
  read: "ac.tool.read",
  read_file: "ac.tool.read",
  Edit: "ac.tool.edit",
  MultiEdit: "ac.tool.edit",
  patch: "ac.tool.edit",
  apply_patch: "ac.tool.edit",
  edit_file: "ac.tool.edit",
  replace_file_content: "ac.tool.edit",
  multi_replace_file_content: "ac.tool.edit",
  Write: "ac.tool.writeFile",
  write_file: "ac.tool.writeFile",
  write_to_file: "ac.tool.writeFile",
  Grep: "ac.tool.search",
  Glob: "ac.tool.search",
  search_files: "ac.tool.search",
  grep_search: "ac.tool.search",
  find_by_name: "ac.tool.search",
  WebSearch: "ac.tool.webSearch",
  web_search: "ac.tool.webSearch",
  search_web: "ac.tool.webSearch",
  WebFetch: "ac.tool.webFetch",
  web_extract: "ac.tool.webFetch",
  read_url_content: "ac.tool.webFetch",
  Agent: "ac.tool.subagent",
  Task: "ac.tool.subagent",
  spawn_agent: "ac.tool.subagent",
  delegate_task: "ac.tool.subagent",
  skill_view: "ac.tool.skill",
  skill_use: "ac.tool.skill",
  computer_use: "ac.tool.computer",
};

export function toolLabel(tool: string): string {
  if (TOOL_LABEL_KEY[tool]) return t(TOOL_LABEL_KEY[tool]);
  if (tool.startsWith("browser_")) return t("ac.tool.browser");
  if (tool.startsWith("mcp__")) {
    const parts = tool.slice(5).split("__").filter(Boolean);
    return parts.length >= 2 ? `MCP · ${parts[0]}/${parts.slice(1).join("_")}` : `MCP · ${tool.slice(5)}`;
  }
  return tool.replace(/_/g, " ");
}

const TERMINAL_TURN_STATUS = new Set(["interrupted", "api_error", "compacted", "background", "background_quiet"]);

export function resolveLiveProgress({
  session,
  busy,
  planRun,
  hasPendingUser = false,
}: {
  session: NodeSession;
  busy: boolean;
  planRun?: AgentRun | null;
  hasPendingUser?: boolean;
}): LiveProgress | null {
  const nodes = planRun?.nodes ?? [];
  const activeNodes = nodes.filter((n) => n.state === "running");
  if (activeNodes.length >= 2) {
    const done = nodes.filter((n) => n.state === "done").length;
    return {
      kind: "parallel",
      text: t("ac.parallelWorking", { done, total: nodes.length }),
      detail: activeNodes.map((n) => n.label).join(", "),
    };
  }
  if (activeNodes.length === 1) {
    return {
      kind: "sub",
      text: t("ac.subWorking", { name: activeNodes[0]!.label }),
    };
  }

  const items = session.items ?? [];
  const { lastUserIdx } = lastTurn(items, (it) => ({
    kind: it.type,
    text: it.type === "user" || it.type === "assistant" ? it.text : "",
  }));

  if (!hasPendingUser) {
    const scope = lastUserIdx >= 0 ? items.slice(lastUserIdx + 1) : items;
    const runningChild =
      [...scope].reverse().find((it): it is Extract<SessionItem, { type: "child" }> => it.type === "child" && it.state === "running") ??
      [...items].reverse().find((it): it is Extract<SessionItem, { type: "child" }> => it.type === "child" && it.state === "running");
    if (runningChild) {
      return {
        kind: "sub",
        text: t("ac.subWorking", { name: runningChild.goal || runningChild.kind }),
      };
    }

    if (busy || session.state !== "done") {
      let tailStart = 0;
      for (let i = scope.length - 1; i >= 0; i--) {
        const it = scope[i]!;
        if (it.type === "assistant" || (it.type === "status" && TERMINAL_TURN_STATUS.has(it.code))) {
          tailStart = i + 1;
          break;
        }
      }
      const tail = scope.slice(tailStart);
      const pendingStep = [...tail].reverse().find((it): it is Extract<SessionItem, { type: "step" }> => it.type === "step");
      if (pendingStep && !pendingStep.result && pendingStep.ok !== false) {
        return {
          kind: "tool",
          text: t("ac.toolWorking", { tool: toolLabel(pendingStep.tool) }),
        };
      }
    }
  }

  if (busy) {
    return { kind: "thinking", text: t("ac.thinking") };
  }
  return null;
}

/** 브리지 소켓이 끊어졌을 때 잠시 후 다시 읽는다. */
const RETRY_MS = 250;

const EMPTY_SESSION: NodeSession = {
  kind: "",
  prompt: "",
  steps: [],
  answer: "",
  children: [],
  items: [],
};

function useStableTarget(target: NodeSessionTarget): NodeSessionTarget {
  const tRef = "ref" in target ? target.ref : "";
  const tRun = "run" in target ? target.run : "";
  const tNode = "node" in target ? target.node : "";
  const tGoal = "goal" in target ? target.goal : "";
  const tSince = "goal" in target ? target.since : undefined;
  return useMemo<NodeSessionTarget>(() => {
    if (tRef) return { ref: tRef };
    if (tRun || tNode) return { run: tRun, node: tNode };
    return tSince === undefined ? { goal: tGoal } : { goal: tGoal, since: tSince };
  }, [tRef, tRun, tNode, tGoal, tSince]);
}

export interface SyncSessionMeta {
  model?: string;
  effort?: string;
}

function useNodeSession(
  bot: string,
  target: NodeSessionTarget,
  running: boolean,
  read: typeof nodeSession,
  own: boolean,
  fastPoll: boolean,
  onSync?: (items: readonly SessionItem[], meta?: SyncSessionMeta) => void,
) {
  const [res, setRes] = useState<NodeSessionResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const stableTarget = useStableTarget(target);
  const key = JSON.stringify(stableTarget);
  const scope = `${own ? "" : bot}\n${key}`;
  const [shown, setShown] = useState(scope);
  if (shown !== scope) {
    setShown(scope);
    setRes(null);
    setError(null);
  }
  const onSyncRef = useRef(onSync);
  const pollFast = useRef(fastPoll);
  // A push subscription stays active while the agent changes between working and idle.
  const wakeReader = !(own && read === nodeSession && running) && fastPoll;

  useEffect(() => {
    onSyncRef.current = onSync;
    pollFast.current = fastPoll;
  }, [onSync, fastPoll]);

  useEffect(() => {
    let live = true;
    let timer: ReturnType<typeof setTimeout> | null = null;
    let unsub: (() => void) | null = null;
    const pollMs = () => (pollFast.current ? FAST_POLL_MS : POLL_MS);

    if ("ref" in stableTarget && typeof stableTarget.ref === "string" && stableTarget.ref.endsWith(":pending")) {
      setError(null);
      setRes({ session: null });
      onSyncRef.current?.([], undefined);
      return () => {
        live = false;
      };
    }

    const emitSync = (sess: NodeSessionResult["session"] | null | undefined) => {
      const sAny = sess as (NonNullable<NodeSessionResult["session"]> & { effort?: string }) | null | undefined;
      onSyncRef.current?.(sess?.items ?? [], sAny ? { model: sAny.model || undefined, effort: sAny.effort || undefined } : undefined);
    };

    const load = () =>
      read(own ? "" : bot, stableTarget).then(
        (r) => {
          if (!live) return;
          setError(null);
          setRes(r);
          emitSync(r.session);
          const still = running || pollFast.current || r.session?.state === "running";
          if (still) timer = setTimeout(load, r.why === "linked" ? POLL_MS : pollMs());
        },
        (e) => {
          if (!live) return;
          if ((e as { code?: string })?.code === "disconnected") {
            timer = setTimeout(load, RETRY_MS);
            return;
          }
          if ((e as { code?: string })?.code === "linked") {
            setError(null);
            setRes({ session: null, why: "linked" });
            emitSync(null);
            if (running || pollFast.current) timer = setTimeout(load, POLL_MS);
            return;
          }
          if (own && (e as { code?: string })?.code === "not_found") {
            setError(null);
            setRes({ session: null });
            emitSync(null);
            if (running || pollFast.current) timer = setTimeout(load, pollMs());
            return;
          }
          setError(String((e as { message?: string })?.message ?? e));
        },
      );

    if (read === nodeSession && own) {
      let snapshot: NodeSessionResult = { session: null };
      const publish = (next: NodeSessionResult) => {
        if (!live) return;
        snapshot = next;
        setError(null);
        setRes(next);
        emitSync(next.session);
      };
      unsub = subscribeNodeSession(
        "",
        stableTarget,
        delta => publish({ ...snapshot, why: undefined, session: applyConversationDelta(snapshot.session, delta) }),
        {
          includeThinking: true,
          onSnapshot: publish,
          onFallback: () => {
            if (live) void load();
          },
        },
      );
    } else {
      void load();
    }

    return () => {
      live = false;
      if (timer) clearTimeout(timer);
      unsub?.();
    };
  }, [bot, stableTarget, running, read, own, wakeReader]);
  return { res, error };
}

function chatAgentLabel(id: HarnessId, narrow: boolean): string {
  const { label } = harness(id);
  return narrow ? phoneAgentLabel(id, label) : label;
}

export function emptySessionNotice({
  res,
  own,
  narrow,
  rootName,
  hasOverlay,
}: {
  res: NodeSessionResult | null;
  own: boolean;
  narrow: boolean;
  rootName?: string;
  hasOverlay: boolean;
}): { text: string; why: string } | null {
  if (!res || res.session) return null;
  if (res.why === "linked") return { text: t("tchat.linked"), why: "linked" };
  if (hasOverlay) return null;
  if (res.why === "no_cli_session") {
    return {
      text: t("harness.noCli", { agent: rootName ?? chatAgentLabel(harnessOf({ executor: res.executor }).harness, narrow) }),
      why: "no_cli_session",
    };
  }
  return { text: t(own ? "tchat.empty" : "harness.none"), why: "empty" };
}

export function AgentChat({
  bot,
  botName,
  target,
  title,
  facts,
  running = false,
  full = false,
  onFull,
  read = nodeSession,
  own = false,
  agentName,
  busy = false,
  pendingUser = null,
  planRun = null,
  onOpenPlan,
  onSync,
  speak,
  speakFallback = false,
}: {
  bot: string;
  /** 부모 봇의 표시 이름(오른쪽 말풍선 레이블). */
  botName?: string;
  target: NodeSessionTarget;
  /** 루트 다음 첫 번째 경로 이름(노드 또는 서브에이전트 제목). */
  title: string;
  /** 세션을 읽기 전에 이미 알려진 실행 주체 메타 정보. */
  facts?: Crumb["facts"];
  running?: boolean;
  /** 전체 화면 오버레이("채팅으로 열기"). */
  full?: boolean;
  onFull?: () => void;
  read?: typeof nodeSession;
  /** 터미널에서 직접 진행 중인 대화(Hermes 봇 없음). */
  own?: boolean;
  /** Display name of the launched agent, never inherited by its children. */
  agentName?: string;
  busy?: boolean;
  pendingUser?: { text: string; sentAt: number } | null;
  /** 터미널 세션과 연결된 활성 DAG/팬아웃 실행 요약(선택적). */
  planRun?: AgentRun | null;
  onOpenPlan?: () => void;
  onSync?: (items: readonly SessionItem[], meta?: SyncSessionMeta) => void;
  /** Optional local Hermes bot for server Read-Aloud on assistant replies (TermChat narrow view). */
  speak?: Bot;
  /** Allow browser speechSynthesis fallback for Read-Aloud on assistant replies (TermChat narrow view). */
  speakFallback?: boolean;
}) {
  const fKind = facts?.kind;
  const fExec = facts?.executor;
  const fModel = facts?.model;
  const fProv = facts?.provider;
  const rootTarget = useStableTarget(target);
  const rootFacts = useMemo(
    () => (fKind === undefined && fExec === undefined && fModel === undefined && fProv === undefined ? undefined : { kind: fKind, executor: fExec, model: fModel, provider: fProv }),
    [fKind, fExec, fModel, fProv],
  );
  const [trail, setTrail] = useState<Crumb[]>([{ label: title, target: rootTarget, facts: rootFacts }]);
  const [drawerChild, setDrawerChild] = useState<Crumb | null>(null);
  const rootKey = `${JSON.stringify(rootTarget)}\n${title}`;
  const [trailFor, setTrailFor] = useState(rootKey);
  if (trailFor !== rootKey) {
    setTrailFor(rootKey);
    setTrail([{ label: title, target: rootTarget, facts: rootFacts }]);
    setDrawerChild(null);
  }
  const narrow = useNarrow();
  const cur = trail[trail.length - 1];
  const isRoot = trail.length === 1;
  const activeBusy = isRoot && busy;
  const activePending = isRoot ? pendingUser : null;
  const activePlan = isRoot ? planRun : null;
  const { res, error } = useNodeSession(bot, cur.target, isRoot && running, read, own, activeBusy || !!activePending, isRoot ? onSync : undefined);
  const s = res?.session ?? null;
  const parentName = isRoot ? (s?.parent || botName || bot) : trail[trail.length - 2].label;
  const parentFacts = isRoot ? null : trail[trail.length - 2].facts ?? null;
  const childFacts = { kind: s?.kind ?? cur.facts?.kind, executor: cur.facts?.executor, model: s?.model || cur.facts?.model, provider: s?.provider || cur.facts?.provider };
  const who = harnessOf(childFacts);
  const rootName = narrow && own && isRoot ? agentName : undefined;
  const scroller = useRef<HTMLDivElement>(null);
  const atEnd = useRef(true);
  const planCounts = activePlan ? countsOf(activePlan) : null;
  const hasOverlay = activeBusy || !!activePending || !!activePlan;
  const notice = emptySessionNotice({ res, own, narrow, rootName, hasOverlay });

  useLayoutEffect(() => {
    const el = scroller.current;
    if (own && el && atEnd.current) el.scrollTop = el.scrollHeight;
  }, [own, res, trail.length, activeBusy, activePending?.text, activePlan?.updated]);

  return (
    <div className={`ac${full ? " full" : ""}${own ? " own" : ""}`} data-testid="agent-chat" data-kind={s?.kind ?? ""} data-harness={who.harness}>
      {(!own || trail.length > 1) && (
        <div className="ac-head">
          <nav className="ac-crumbs" aria-label={t("harness.trail")} data-testid="agent-chat-trail">
            {!own && (
              <span className="ac-crumb root">
                <Avatar bot={bot} size={AV.xs} />
                {botName || bot}
              </span>
            )}
            {trail.map((c, i) => (
              <span key={i} className="ac-crumb-w">
                {(i > 0 || !own) && <ChevronRight size={9} />}
                {i < trail.length - 1 ? (
                  <button type="button" className="ac-crumb" onClick={() => setTrail(trail.slice(0, i + 1))} data-testid="agent-chat-crumb">
                    {c.label}
                  </button>
                ) : (
                  <span className="ac-crumb cur" data-testid="agent-chat-crumb-current">
                    {c.label}
                  </span>
                )}
              </span>
            ))}
          </nav>
          <span className="ac-who" data-testid="agent-chat-who">
            <HarnessMark id={who.harness} size={12} />
            {rootName ?? chatAgentLabel(who.harness, narrow)}
            {childFacts.model ? ` · ${modelName(childFacts.model)}` : ""}
          </span>
          {onFull && (
            <button type="button" className="ac-full" onClick={onFull} data-testid="agent-chat-full">
              {full ? t("harness.closeChat") : t("harness.openChat")}
            </button>
          )}
        </div>
      )}
      <div
        className="ac-body"
        ref={scroller}
        data-testid="agent-chat-body"
        data-bubbles="open"
        onScroll={(e) => {
          const el = e.currentTarget;
          atEnd.current = el.scrollHeight - el.scrollTop - el.clientHeight < 48;
        }}
      >
        {activePlan && planCounts && (
          <div className="ac-plan-card" data-testid="agent-chat-plan-card" data-state={activePlan.state}>
            <span className={`ac-plan-dot ${activePlan.state}`} aria-hidden="true" />
            <span className="ac-plan-title" title={activePlan.goal || activePlan.title}>
              {activePlan.title || activePlan.goal || activePlan.id}
            </span>
            <span className="ac-plan-prog">
              {planCounts.done}/{planCounts.nodes}
            </span>
            {onOpenPlan && (
              <button type="button" className="ac-plan-open" data-testid="agent-chat-open-plan" onClick={onOpenPlan}>
                {t("ac.openPlan")}
              </button>
            )}
          </div>
        )}
        {!res && !error && !hasOverlay && (
          <div className="ac-none">
            <Spinner size={10} label={t("harness.loading")} /> {t("harness.loading")}
          </div>
        )}
        {error && !hasOverlay && <div className="ac-none bad" data-testid="agent-chat-error">{t("harness.error", { error })}</div>}
        {notice && (
          <div className="ac-none" data-testid="agent-chat-none" data-why={notice.why}>
            {notice.text}
          </div>
        )}
        {(s || hasOverlay) && (
          <AgentChatTimeline
            s={s ?? EMPTY_SESSION}
            bot={bot}
            parentName={parentName}
            parentFacts={parentFacts}
            childFacts={childFacts}
            agentName={rootName}
            plainUser={own && trail.length === 1}
            busy={activeBusy}
            pendingUser={activePending}
            planRun={activePlan}
            onOpenPlan={isRoot && !(activePlan && planCounts) ? onOpenPlan : undefined}
            collapsibleSteps={own}
            speak={speak}
            speakFallback={speakFallback}
            onChild={(c) => {
              const crumb: Crumb = { label: c.label, target: { ref: c.ref }, facts: { kind: c.kind, model: c.model, provider: c.provider } };
              if (own && narrow) {
                setDrawerChild(crumb);
              } else {
                setTrail([...trail, crumb]);
              }
            }}
          />
        )}
      </div>
      {own && narrow && drawerChild && (
        <section
          className="ac-sub-drawer"
          role="dialog"
          aria-label={t("ac.subDrawerTitle")}
          data-testid="subagent-drawer"
        >
          <div className="ac-sub-drawer-head">
            <span className="ac-sub-drawer-title">{drawerChild.label}</span>
            <button
              type="button"
              className="ac-sub-drawer-full"
              data-testid="subagent-drawer-open-full"
              onClick={() => {
                setTrail([...trail, drawerChild]);
                setDrawerChild(null);
              }}
            >
              {t("ac.subDrawerOpenFull")}
            </button>
            <button
              type="button"
              className="ac-sub-drawer-close"
              aria-label={t("ac.subDrawerClose")}
              data-testid="subagent-drawer-close"
              onClick={() => setDrawerChild(null)}
            >
              <CloseIcon />
            </button>
          </div>
          <div className="ac-sub-drawer-body">
            <SubagentDrawerContent bot={bot} crumb={drawerChild} read={read} />
          </div>
        </section>
      )}
    </div>
  );
}

function SubagentDrawerContent({ bot, crumb, read }: { bot: string; crumb: Crumb; read: typeof nodeSession }) {
  const { res, error } = useNodeSession(bot, crumb.target, false, read, true, false);
  const s = res?.session ?? null;
  if (!res && !error) {
    return (
      <div className="ac-none">
        <Spinner size={10} label={t("harness.loading")} /> {t("harness.loading")}
      </div>
    );
  }
  if (error) return <div className="ac-none bad">{t("harness.error", { error })}</div>;
  if (!s) return <div className="ac-none" data-why={res?.why ?? "empty"}>{res?.why === "linked" ? t("tchat.linked") : t("harness.none")}</div>;
  return (
    <AgentChatTimeline
      s={s}
      bot={bot}
      parentName={crumb.label}
      parentFacts={null}
      childFacts={{ kind: s.kind || crumb.facts?.kind, model: s.model || crumb.facts?.model, provider: s.provider || crumb.facts?.provider }}
      plainUser
      busy={s.state === "running"}
      pendingUser={null}
      collapsibleSteps={false}
      onChild={() => {
        /* nested grandchild opens via full view */
      }}
    />
  );
}

function CollapsibleThinking({ text }: { text: string }) {
  const [open, setOpen] = useState(false);
  return (
    <div className={`ac-think${open ? " open" : ""}`} data-testid="agent-chat-thinking" data-open={open ? "true" : "false"}>
      <button
        type="button"
        className="act-h ac-think-toggle"
        data-testid="agent-chat-thinking-toggle"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
      >
        <span className="act-chev" aria-hidden>
          <ChevronRight size={10} />
        </span>
        <span className="act-sum">{t("ac.thinkingFold")}</span>
      </button>
      {open && (
        <div className="ac-think-body" data-testid="agent-chat-thinking-body">
          {text}
        </div>
      )}
    </div>
  );
}

function CollapsibleSteps({ steps, live, now }: { steps: Extract<ChatPiece, { kind: "steps" }>["steps"]; live: boolean; now: number }) {
  const [open, setOpen] = useState(false);
  return (
    <div className={`act ac-steps${open ? " open" : ""}`} data-testid="agent-chat-steps" data-open={open ? "true" : "false"}>
      <button
        type="button"
        className="act-h ac-steps-toggle"
        data-testid="agent-chat-steps-toggle"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
      >
        <span className="act-chev" aria-hidden>
          <ChevronRight size={10} />
        </span>
        <span className="act-sum">{t("ac.stepsFold", { n: steps.length })}</span>
      </button>
      {open && (
        <div className="act-det" data-testid="agent-chat-steps-details">
          {steps.map((st) => (
            <StepRow key={st.id} step={st} live={live} now={now} io={{ input: st.input, result: st.result }} />
          ))}
        </div>
      )}
    </div>
  );
}

export function AgentChatTimeline({
  s,
  bot,
  parentName,
  parentFacts,
  childFacts,
  agentName,
  plainUser,
  busy,
  pendingUser,
  planRun = null,
  onOpenPlan,
  collapsibleSteps = false,
  speak,
  speakFallback = false,
  onChild,
}: {
  s: NodeSession;
  bot: string;
  parentName: string;
  parentFacts: Crumb["facts"] | null;
  childFacts: NonNullable<Crumb["facts"]>;
  agentName?: string;
  /** 사용자의 직접 입력 말풍선 여부(발신자 이름 생략). */
  plainUser: boolean;
  busy: boolean;
  pendingUser: { text: string; sentAt: number } | null;
  planRun?: AgentRun | null;
  onOpenPlan?: () => void;
  collapsibleSteps?: boolean;
  speak?: Bot;
  speakFallback?: boolean;
  onChild: (c: { ref: string; label: string; kind: string; model?: string; provider?: string }) => void;
}) {
  const pieces = chatPieces(s);
  const { lastUserIdx } = lastTurn(pieces, (p) => ({ kind: p.kind }));
  const showPendingUser = !!pendingUser;
  const progress = resolveLiveProgress({
    session: s,
    busy,
    planRun,
    hasPendingUser: showPendingUser,
  });

  const running = busy || s.state === "running" || !!progress;
  const ticking = !!progress;
  const clockNow = useClock(ticking);
  const [busySince, setBusySince] = useState<number | null>(null);
  useEffect(() => {
    if (!ticking) {
      setBusySince(null);
      return;
    }
    setBusySince((prev) => prev ?? pendingUser?.sentAt ?? (s.started ? s.started * 1000 : Date.now()));
  }, [ticking, pendingUser?.sentAt, s.started]);
  const now = ticking ? clockNow : Date.now();
  const liveSince = pendingUser?.sentAt ?? busySince ?? (s.started ? s.started * 1000 : clockNow);

  const from = (
    <>
      {parentFacts ? <HarnessFace facts={parentFacts} size={12} /> : <Avatar bot={bot} size={AV.xs} />}
      <span data-testid="bubble-from-name">{parentName}</span>
    </>
  );
  const narrow = useNarrow();
  const face = <HarnessFace facts={childFacts} size={narrow ? 18 : 28} />;
  const botLabel = agentName ?? chatAgentLabel(harnessOf(childFacts).harness, narrow);

  let lastWasBot = false;
  let turnIdx = -1;
  return (
    <div className="ac-tl" data-testid="agent-chat-timeline">
      {pieces.map((p, i) => {
        if (p.kind === "user") {
          lastWasBot = false;
          turnIdx += 1;
          return (
            <Bubble key={p.key} turnIndex={turnIdx} item={{ kind: "user", text: p.text }} from={plainUser ? undefined : from} />
          );
        }
        if (p.kind === "assistant") {
          const first = !lastWasBot;
          lastWasBot = true;
          turnIdx += 1;
          return (
            <div key={p.key} data-testid={p.last ? "agent-chat-answer" : "agent-chat-said"} data-turn-idx={turnIdx}>
              <Bubble
                item={{ kind: "assistant", text: p.text }}
                bot={bot}
                author={botLabel}
                face={first}
                faceEl={face}
                speak={speak}
                speakFallback={speakFallback}
              />
            </div>
          );
        }
        lastWasBot = false;
        if (p.kind === "thinking") {
          return <CollapsibleThinking key={p.key} text={p.text} />;
        }
        if (p.kind === "status")
          return p.body ? (
            <details key={p.key} className="ac-status ac-injected" data-testid="agent-chat-status" data-code={p.code}>
              <summary>{p.text}</summary>
              <pre className="ac-injected-body">{p.body}</pre>
            </details>
          ) : (
            <div key={p.key} className="ac-status" data-testid="agent-chat-status" data-code={p.code} title={p.text}>
              {p.text}
            </div>
          );
        if (p.kind === "steps") {
          const isLastTurn = !showPendingUser && i > lastUserIdx;
          if (collapsibleSteps) {
            return <CollapsibleSteps key={p.key} steps={p.steps} live={running && isLastTurn} now={now} />;
          }
          return (
            <div key={p.key} className="act ac-steps" data-testid="agent-chat-steps">
              <div className="act-det">
                {p.steps.map((st) => (
                  <StepRow key={st.id} step={st} live={running && isLastTurn} now={now} io={{ input: st.input, result: st.result }} />
                ))}
              </div>
            </div>
          );
        }
        const label = p.sub.goal || t("sub.untitled", { n: p.sub.index + 1 });
        const open = () => onChild({ ref: p.ref, label, kind: p.childKind, model: p.sub.model, provider: p.provider });
        return (
          <div
            key={p.key}
            role="button"
            tabIndex={0}
            className="ac-child sa-card"
            data-testid="agent-chat-child"
            data-ref={p.ref}
            onClickCapture={(e) => {
              e.preventDefault();
              e.stopPropagation();
              open();
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                open();
              }
            }}
            title={t("harness.openChild", { name: label })}
          >
            <SubagentLine sub={p.sub} now={now} live={running} />
          </div>
        );
      })}
      {showPendingUser && (
        <Bubble key="pending-user" item={{ kind: "user", text: pendingUser.text }} from={plainUser ? undefined : from} />
      )}
      {progress && (
        <div className="act ac-live-bar" data-state="live" data-kind={progress.kind}>
          <div
            className={narrow && progress.kind === "thinking" ? "ac-thinking-line" : "act-h"}
            data-testid="term-live-activity"
            title={progress.detail ? `${progress.text} · ${progress.detail}` : progress.text}
          >
            <div className="ac-live-top">
              <span className="act-ic">
                <Spinner size={11} label={t("ui.working")} />
              </span>
              <span className="act-live">
                <span className="act-tick">
                  <span className="act-tick-t">{progress.text}</span>
                </span>
              </span>
              {planRun && onOpenPlan && (
                <button type="button" className="ac-live-plan" data-testid="agent-chat-live-open-plan" onClick={onOpenPlan}>
                  {t("ac.openPlan")}
                </button>
              )}
              <span className="act-el ac-live-elapsed">{elapsed(Math.max(0, clockNow - liveSince), true)}</span>
            </div>
            {progress.kind === "parallel" && progress.detail && (
              <div className="ac-live-detail" title={progress.detail}>
                {progress.detail}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
