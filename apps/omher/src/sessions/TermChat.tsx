// Structured conversational chat view for a TERMINALS row: pairs the `runs.node_session` timeline with `termShare` delivery.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AgentChat, type SyncSessionMeta } from "../harness/AgentChat";
import { fetchAgentsCatalog } from "../harness/client";
import { Composer } from "../chat/parts/Composer";
import { TurnFilesSummary } from "../elsewhere/TurnFilesSummary";
import { TermAskActs } from "../sidebar/Needs";
import { lang, t } from "../i18n";
import { useNarrow } from "../app/narrow";
import { getDraft, setDraft } from "../app/drafts";
import { ChevronDown, CloseIcon, SearchIcon } from "../ui";
import { TerminalPeek } from "./term/TerminalPeek";
import type { Bot } from "../lib/protocol";
import { countsOf, type AgentRun } from "../lib/runs";
import { useStore, type OutFile } from "../state/store";
import { buildVoicePromptHint } from "../chat/voice/tidy";
import { resolveLocalVoiceBot } from "../chat/voice/browserVoice";
import { lastTurn, normText, type SessionItem } from "../harness/session";
import { agentLabel, termFallbackName, type SessionRec } from "./agents";
import { useAgentState } from "./agentState";
import { getSessions, useSessions } from "./sessions";
import { flowing, useTermFace } from "./termActivity";
import { TermShareCards } from "./TermShareCard";
import { useTermAsks } from "./termAsks";
import { getTermShare } from "./termShare";
import { convChatRef, termDraftKey } from "./termConv";
import { pickTitle } from "./titles";
import { bytesOf, wireText } from "./attach";
import {
  classifyCommandOutcome,
  earlierSessionsFor,
  effortName,
  effortSwitchCommand,
  isResumePickerCommand,
  leadingSlashName,
  modelSwitchCommand,
  prettyModelName,
  resumeCommandFor,
  termEffortPresets,
  termModelPresets,
  termSlashCatalog,
  type CommandOutcome,
  type EarlierSessionOption,
  type TermModelPreset,
} from "./termSlash";
import { buildSideAnswer, SideQuestions, type SideQuestionItem } from "../chat/parts/SideQuestions";
import { ChatMinimap, type MinimapTurn } from "../chat/parts/ChatMinimap";
import { ContextRing, estimateContextUsage } from "../chat/parts/ContextRing";
import { BackgroundTasksPill, type BackgroundTaskItem } from "../chat/parts/BackgroundTasksPill";
import type { AgentCommand } from "../chat/parts/commands";
import "../chat/parts/wave5.css";
import "../sidebar/telemetry.css";
import { identityOf, notSentWhy, useTermQueue } from "./termQueueView";

const QUIET_SETTLE_MS = 1800;
const NO_ITEMS: readonly SessionItem[] = [];

interface PendingTurn {
  text: string;
  sentAt: number;
  after: number;
}

interface TermChatProps {
  rec: SessionRec;
  conv: NonNullable<ReturnType<typeof convChatRef>>;
  planRun?: AgentRun | null;
  onOpenPlan?: () => void;
}

export function TermChat(props: TermChatProps) {
  const identity = identityOf(props.rec);
  return <TermChatView key={JSON.stringify([termDraftKey(props.rec), identity ?? props.conv.ref])} {...props} identity={identity} />;
}

function TermChatView({ rec, conv, planRun, onOpenPlan, identity }: TermChatProps & { identity: string | null }) {
  const ss = useSessions();
  const asks = useTermAsks().filter((a) => a.session === rec.id);
  const { act, now } = useTermFace(rec.id, rec.startedAt, true);
  const agentSt = useAgentState(rec.id);
  const narrow = useNarrow();
  const label = agentLabel(conv.agent, ss.agents, narrow);
  const title = pickTitle(rec, termFallbackName(rec, ss.agents, narrow)).title;
  const key = termDraftKey(rec);

  const [pending, setPending] = useState<PendingTurn | null>(null);
  const [turnCount, setTurnCount] = useState(0);
  const [peekOpen, setPeekOpen] = useState(false);
  const [transcript, setTranscript] = useState<readonly SessionItem[] | null>(null);
  const syncedItems = transcript ?? NO_ITEMS;
  const after = transcript?.length ?? Infinity;
  const [resumeOpen, setResumeOpen] = useState(false);
  const [outcome, setOutcome] = useState<(CommandOutcome & { request: string; after: number }) | null>(null);
  const [sideQuestions, setSideQuestions] = useState<SideQuestionItem[]>([]);
  const [searchOpen, setSearchOpen] = useState(false);
  const [modelSheetOpen, setModelSheetOpen] = useState(false);
  const [selectedModel, setSelectedModel] = useState<string>(rec.model ?? "");
  const [selectedEffort, setSelectedEffort] = useState<string>(rec.effort ?? "");
  const [liveModels, setLiveModels] = useState<readonly TermModelPreset[] | null>(null);
  const [liveEfforts, setLiveEfforts] = useState<readonly string[] | null>(null);
  const [modelSource, setModelSource] = useState<string>("");
  const store = useStore();
  const { filesSearch } = store;
  const [hintFiles, setHintFiles] = useState<string[]>([]);
  const paneRef = useRef<HTMLDivElement>(null);
  const lastActivityAtRef = useRef<number>(0);
  const seqRef = useRef(0);

  useEffect(() => {
    if (!narrow || !rec.cwd || rec.remote || store.conn !== "open") {
      setHintFiles([]);
      return;
    }
    let alive = true;
    filesSearch({ cwd: rec.cwd, query: "", limit: 16 })
      .then((res) => {
        if (alive) setHintFiles(res.entries.map((e) => e.name));
      })
      .catch(() => {
        if (alive) setHintFiles([]);
      });
    return () => {
      alive = false;
    };
  }, [narrow, rec.cwd, rec.remote, store.conn, filesSearch]);

  useEffect(() => {
    setSelectedModel(rec.model ?? "");
    setSelectedEffort(rec.effort ?? "");
  }, [rec.id, conv.ref, rec.model, rec.effort]);

  // Load real local CLI model & reasoning catalog from bridge (zero hardcoded stale versions)
  useEffect(() => {
    setLiveModels([]);
    setLiveEfforts([]);
    setModelSource("");
    if (!narrow || store.conn !== "open") return;
    let alive = true;
    fetchAgentsCatalog(false)
      .then((res) => {
        if (!alive) return;
        const entry = (res.agents ?? []).find((a) => a.id === conv.agent);
        if (!entry) return;
        setLiveModels(entry.models ?? []);
        setLiveEfforts(entry.efforts ?? []);
        setModelSource(entry.model_source ?? "");
        if (entry.current_model) setSelectedModel((cur) => cur || entry.current_model!);
        if (entry.current_effort) setSelectedEffort((cur) => cur || entry.current_effort!);
      })
      .catch(() => {
        /* fallback presets stay active when catalog is unavailable */
      });
    return () => {
      alive = false;
    };
  }, [narrow, conv.agent, store.conn]);

  const liveWorking = rec.status === "running" && !rec.paused && (agentSt?.state === "working" || flowing(act, now));
  const busy = rec.status === "running" && !rec.paused && (liveWorking || !!pending);

  useEffect(() => {
    if (liveWorking) lastActivityAtRef.current = Date.now();
  }, [liveWorking, act.lastOut, act.progress]);

  const onSync = useCallback((items: readonly SessionItem[], meta?: SyncSessionMeta) => {
    setTranscript(meta ? items : null);
    if (meta?.model) setSelectedModel(meta.model);
    if (meta?.effort) setSelectedEffort(meta.effort);
  }, []);

  // The transcript can arrive before the send promise returns. A previous identical prompt cannot
  // acknowledge this send, even if its answer is still growing.
  const turn = useMemo(() => lastTurn(syncedItems, (item) => ({
    kind: item.type,
    text: item.type === "user" || item.type === "assistant" ? item.text : "",
  })), [syncedItems]);
  const echoed = !!pending && turn.lastUserIdx >= pending.after && normText(turn.lastUserText) === normText(pending.text);
  useEffect(() => {
    if (!turn.lastAssistantText.trim()) return;
    setTurnCount(syncedItems.length);
    if (echoed) setPending(null);
    if (outcome?.kind === "accepted" && turn.lastUserIdx >= outcome.after &&
        normText(turn.lastUserText) === normText(outcome.request)) {
      setOutcome({ ...outcome, kind: "result-observed" });
    }
  }, [turn, syncedItems.length, echoed, outcome]);

  useEffect(() => {
    if (!pending) return;
    if (asks.length > 0) {
      setPending(null);
      return;
    }
    if (liveWorking) return;
    const waitMs = Math.max(0, QUIET_SETTLE_MS - (Date.now() - Math.max(pending.sentAt, lastActivityAtRef.current)));
    const timer = setTimeout(() => setPending(null), waitMs);
    return () => clearTimeout(timer);
  }, [pending, liveWorking, asks.length]);

  const bot: Bot = useMemo(
    () => ({
      name: key,
      display_name: label,
      is_default: false,
      model: "",
      provider: "",
      description: "",
      status: rec.status === "running" ? "online" : "offline",
      running: busy,
    }),
    [key, label, rec.status, busy],
  );

  const live = rec.status === "running" && !rec.paused && getSessions().canType(rec.id);
  const connOpen = store.conn === "open";
  const sent = (text: string) => {
    const sentAt = Date.now();
    lastActivityAtRef.current = sentAt;
    setPending({ text, sentAt, after });
  };
  const queue = useTermQueue({ rec, identity, draftKey: key, narrow, connected: connOpen, busy, onSent: sent });
  const offlineText = rec.paused
    ? t("ss.isPaused", { agent: label })
    : rec.status === "failed"
      ? t("ss.agentCouldNotStart", { agent: label })
      : rec.status === "starting"
        ? t("ss.startingAgent", { agent: label })
        : t("ss.hasEnded", { agent: label });

  const locale = lang();
  const slashCommands = useMemo(() => termSlashCatalog(conv.agent), [conv.agent, locale]);
  const modelPresets = useMemo(
    () => (liveModels && liveModels.length > 0 ? liveModels : termModelPresets(conv.agent)),
    [liveModels, conv.agent],
  );
  const effortPresets = useMemo(
    () => (liveEfforts && liveEfforts.length > 0 ? liveEfforts : termEffortPresets(conv.agent)),
    [liveEfforts, conv.agent],
  );
  const activeModelLabel = useMemo(() => {
    if (!selectedModel) return t("tchat.modelChip");
    const match = modelPresets.find((m) => m.id === selectedModel);
    return prettyModelName(selectedModel, match?.label, "toolbar");
  }, [selectedModel, modelPresets]);
  const localVoiceBot = useMemo(() => resolveLocalVoiceBot(store.bots), [store.bots]);
  const voicePromptHint = useMemo(
    () =>
      buildVoicePromptHint({
        lang: lang(),
        files: hintFiles,
        commands: slashCommands.map((c) => `${c.prefix}${c.name}`),
      }),
    [hintFiles, slashCommands],
  );

  const history = useMemo(
    () =>
      syncedItems
        .filter((it): it is Extract<SessionItem, { type: "user" }> => it.type === "user" && it.text.trim().length > 0)
        .map((it) => it.text),
    [syncedItems],
  );

  const minimapTurns = useMemo<MinimapTurn[]>(() => {
    const out: MinimapTurn[] = [];
    for (let i = 0; i < syncedItems.length; i++) {
      const it = syncedItems[i];
      if (it.type === "user" || it.type === "assistant") {
        out.push({ id: `${it.type}-${i}`, role: it.type, text: it.text });
      }
    }
    return out;
  }, [syncedItems]);

  const contextEst = useMemo(() => {
    let chars = 0;
    for (const it of syncedItems) {
      if (it.type === "user" || it.type === "assistant") chars += it.text.length;
      else if (it.type === "step") chars += it.input.length + it.result.length;
    }
    return estimateContextUsage(chars);
  }, [syncedItems]);

  const backgroundTasks = useMemo<BackgroundTaskItem[]>(() => {
    const tasks: BackgroundTaskItem[] = [];
    for (const it of syncedItems) {
      if (it.type === "child" && it.state === "running") {
        tasks.push({ id: it.ref, label: it.goal || it.kind, kind: "subagent", state: it.state });
      } else if (it.type === "status" && it.code === "background" && (it.n ?? 0) > 0) {
        tasks.push({ id: `bg-${it.ts ?? tasks.length}`, label: t("bg.running", { n: it.n ?? 1 }), kind: "command", state: "running" });
      }
    }
    if (planRun) {
      for (const n of planRun.nodes ?? []) {
        if (n.state === "running") {
          tasks.push({ id: `plan-${n.id}`, label: n.label, kind: "subagent", state: "running" });
        }
      }
    }
    return tasks;
  }, [syncedItems, planRun]);

  const planProgress = useMemo(() => {
    if (!planRun) return null;
    const c = countsOf(planRun);
    return c.nodes > 0 ? { done: c.done, total: c.nodes } : null;
  }, [planRun]);

  const earlierSessions = useMemo(
    () => earlierSessionsFor(ss.list ?? [], rec, (r) => pickTitle(r, termFallbackName(r, ss.agents)).title),
    [ss.list, ss.agents, rec],
  );

  const openSideQuestion = useCallback(
    (question: string) => {
      const latestTurn = minimapTurns[minimapTurns.length - 1];
      const answer = buildSideAnswer(question, {
        sessionTitle: title,
        turnCount: minimapTurns.length,
        recentExcerpt: latestTurn?.text.slice(0, 140),
      });
      setSideQuestions((cur) => {
        const folded = cur.map((it) => ({ ...it, collapsed: true }));
        return [...folded, { id: ++seqRef.current, question, answer, createdAt: Date.now(), collapsed: false }];
      });
    },
    [minimapTurns, title],
  );

  const addExcerptToDraft = useCallback(
    (excerpt: string) => {
      const cur = getDraft(key);
      const next = cur.trim() ? `${cur}\n\n${excerpt}` : excerpt;
      setDraft(key, next);
    },
    [key],
  );

  const handleSend = async (text: string) => {
    if (narrow && queue.working.current) return t("tq.failed");
    if (narrow && isResumePickerCommand(text)) {
      setResumeOpen(true);
      return null;
    }
    const isSlash = narrow && leadingSlashName(text) !== null;
    if (narrow && !connOpen) return queue.add(text);
    const st = await getTermShare().send(rec.id, text, narrow ? queue.deliveryGuard() : undefined, narrow && !isSlash ? "steer" : "idle");
    if (isSlash) {
      setOutcome({
        id: ++seqRef.current,
        command: text.trim().split(/\s+/)[0] ?? text.trim(),
        kind: classifyCommandOutcome(text, st),
        at: Date.now(),
        request: text,
        after,
      });
    }
    const why = notSentWhy(st);
    if (!why) queue.reportSent(text, st);
    return why;
  };

  const handleSendFiles = async (text: string, files: OutFile[]) => {
    if (!connOpen || queue.working.current) throw new Error(t("oob.files"));
    const isCurrent = queue.deliveryGuard();
    if (!isCurrent()) throw new Error(t("tq.target"));
    const sessionsApi = getSessions();
    const payload = files.map((f) => ({
      name: f.name,
      read: async () => bytesOf(await f.read()),
    }));
    const savedPaths = await sessionsApi.saveFilesForTerminal(rec.id, payload);
    if (!isCurrent()) throw new Error(t("tq.target"));
    const msg = wireText(text, savedPaths);
    const st = await getTermShare().send(rec.id, msg, isCurrent, "steer");
    const why = notSentWhy(st);
    if (why !== null) throw new Error(why);
    queue.reportSent(msg, st);
  };

  const handlePickCommand = useCallback(
    (cmd: AgentCommand) => {
      if (cmd.prefix === "/" && cmd.name === "resume") {
        setResumeOpen(true);
        return true;
      }
      if (cmd.prefix === "/" && cmd.name === "btw") {
        setDraft(key, "/btw ");
        return false;
      }
      return false;
    },
    [key],
  );

  const runChoice = async (command: string) => {
    if (!connOpen) return queue.setError(t("tq.target"));
    const why = await handleSend(command);
    if (why) queue.setError(why);
  };

  const handleResumePick = (option: EarlierSessionOption) => {
    setResumeOpen(false);
    if (option.current) return;
    const api = getSessions();
    const { list } = api.getState();
    const here = list.find(r => r.id === rec.id);
    const next = here && earlierSessionsFor(list, here, r => r.id).find(o => o.id === option.id);
    if (!here || here.termDraft !== rec.termDraft || !next || next.action !== option.action ||
      next.binding !== option.binding || next.agentSession !== option.agentSession ||
      next.startedAt !== option.startedAt || next.cwd !== option.cwd) {
      return queue.setError(t("tq.target"));
    }
    if (next.action === "resume") void runChoice(resumeCommandFor(next));
    else store.openSession(next.id);
  };

  const handleModelPick = (modelId: string) => {
    setModelSheetOpen(false);
    void runChoice(modelSwitchCommand(conv.agent, modelId));
  };

  const handleEffortPick = (level: string) => {
    setModelSheetOpen(false);
    void runChoice(effortSwitchCommand(conv.agent, level));
  };

  const jumpToTurn = useCallback((turnIndex: number) => {
    const el = paneRef.current?.querySelector<HTMLElement>(`[data-turn-idx="${turnIndex}"]`);
    el?.scrollIntoView({ block: "center", behavior: "smooth" });
  }, []);

  const handleStop = useCallback(() => {
    setPending(null);
    getSessions().pressKey(rec.id, { kind: "text", text: "c", ctrl: true });
  }, [rec.id]);

  return (
    <div
      ref={paneRef}
      className="pane ss-chat ss-termchat"
      data-pane={key}
      data-testid="term-chat"
      data-session={rec.id}
      data-agent={conv.agent}
    >
      {narrow && (
        <div className="term-util-bar" data-testid="term-util-bar">
          <BackgroundTasksPill tasks={backgroundTasks} planProgress={planProgress} onOpenPlan={onOpenPlan} />
          <button
            type="button"
            className="term-model-chip"
            aria-expanded={modelSheetOpen}
            onClick={() => setModelSheetOpen((v) => !v)}
            data-testid="term-model-chip"
          >
            <span>{activeModelLabel}</span>
            <ChevronDown />
          </button>
          <span className="term-util-spacer" />
          <ContextRing
            usedTokens={contextEst.usedTokens}
            limitTokens={contextEst.limitTokens}
            turns={minimapTurns.length}
            onPreview={rec.status === "running" && !rec.paused ? () => setPeekOpen(true) : undefined}
          />
          <button
            type="button"
            className="term-util-btn"
            aria-label={t("mmap.search")}
            aria-pressed={searchOpen}
            onClick={() => setSearchOpen((v) => !v)}
            data-testid="chat-search-toggle"
          >
            <SearchIcon />
          </button>
        </div>
      )}
      {narrow && (
        <ChatMinimap
          turns={minimapTurns}
          searchOpen={searchOpen}
          onSearchOpenChange={setSearchOpen}
          onJumpToTurn={(idx) => jumpToTurn(idx)}
        />
      )}
      <AgentChat
        own
        agentName={label}
        bot={key}
        target={{ ref: conv.ref }}
        title={title}
        facts={{ executor: conv.agent }}
        running={rec.status === "running"}
        busy={busy}
        pendingUser={pending && !echoed ? pending : null}
        planRun={planRun}
        onOpenPlan={onOpenPlan}
        onSync={onSync}
        speak={narrow ? localVoiceBot : undefined}
        speakFallback={narrow}
      />
      {asks.map((a) => (
        <div key={a.id} className="card ss-termask" role="alertdialog" aria-label={a.title} data-testid="term-chat-ask" data-kind={a.kind}>
          <div className="card-title">{a.title}</div>
          {a.menu ? <TermAskActs x={a} /> : <span className="card-note">{t("tchat.askInTerminal")}</span>}
        </div>
      ))}
      <TermShareCards sessionId={rec.id} title={title} />
      {narrow && outcome && (
        <div
          className={`tchat-outcome ${outcome.kind}`}
          role="status"
          data-testid="term-command-outcome"
          data-outcome={outcome.kind}
        >
          <span className="tchat-outcome-cmd">{outcome.command}</span>
          <span className="tchat-outcome-label">
            {t(
              outcome.kind === "accepted"
                ? "tchat.outcome.accepted"
                : outcome.kind === "result-observed"
                  ? "tchat.outcome.resultObserved"
                  : "tchat.outcome.terminalRequired",
            )}
          </span>
          {outcome.kind === "terminal-required" && narrow && rec.status === "running" && !rec.paused && (
            <button
              type="button"
              className="tchat-outcome-act"
              onClick={() => setPeekOpen(true)}
              data-testid="term-outcome-peek"
            >
              {t("tchat.outcome.openPeek")}
            </button>
          )}
          <button
            type="button"
            className="tchat-outcome-x"
            aria-label={t("tchat.outcome.dismiss")}
            onClick={() => setOutcome(null)}
            data-testid="term-outcome-dismiss"
          >
            <CloseIcon />
          </button>
        </div>
      )}
      {narrow && modelSheetOpen && (
        <section className="tchat-model-sheet" aria-label={t("tchat.modelSheetTitle")} data-testid="term-model-sheet">
          <div className="tchat-resume-head">
            <span>{t("tchat.modelSheetTitle")}</span>
            <button
              type="button"
              className="tchat-outcome-x"
              aria-label={t("page.close")}
              onClick={() => setModelSheetOpen(false)}
              data-testid="term-model-sheet-close"
            >
              <CloseIcon />
            </button>
          </div>
          {modelSource && (
            <div className="tchat-model-source" data-testid="term-model-source">
              {modelSource}
            </div>
          )}
          <div className="tchat-model-group">
            <div className="tchat-model-label">{t("tchat.modelSection")}</div>
            <div className="tchat-model-pills">
              {modelPresets.map((m) => (
                <button
                  key={m.id}
                  type="button"
                  className={`tchat-model-pill${selectedModel === m.id ? " on" : ""}`}
                  onClick={() => handleModelPick(m.id)}
                  data-testid={`term-model-opt-${m.id}`}
                >
                  {prettyModelName(m.id, m.label)}
                </button>
              ))}
            </div>
          </div>
          <div className="tchat-model-group">
            <div className="tchat-model-label">{t("tchat.effortSection")}</div>
            <div className="tchat-model-pills">
              {effortPresets.map((lvl) => (
                <button
                  key={lvl}
                  type="button"
                  className={`tchat-model-pill${selectedEffort === lvl ? " on" : ""}`}
                  onClick={() => handleEffortPick(lvl)}
                  data-testid={`term-effort-opt-${lvl}`}
                >
                  {effortName(lvl)}
                </button>
              ))}
            </div>
          </div>
        </section>
      )}
      {narrow && resumeOpen && (
        <section className="tchat-resume-sheet" aria-label={t("tchat.resumeTitle")} data-testid="term-resume-picker">
          <div className="tchat-resume-head">
            <span>{t("tchat.resumeTitle")}</span>
            <button
              type="button"
              className="tchat-outcome-x"
              aria-label={t("page.close")}
              onClick={() => setResumeOpen(false)}
              data-testid="term-resume-close"
            >
              <CloseIcon />
            </button>
          </div>
          {earlierSessions.length === 0 ? (
            <div className="tchat-resume-empty">{t("tchat.resumeEmpty")}</div>
          ) : (
            earlierSessions.map((opt) => (
              <button
                key={opt.id}
                type="button"
                className="tchat-resume-row"
                onClick={() => handleResumePick(opt)}
                data-testid={`term-resume-opt-${opt.id}`}
              >
                <span className="tchat-resume-meta">
                  <span className="tchat-resume-name">{opt.title}</span>
                  <span className="tchat-resume-cwd">{opt.cwd}</span>
                </span>
                <span className="tchat-resume-tag">{t(opt.current ? "tchat.resumeCurrent" : opt.action === "open" ? "tchat.resumeOpen" : "tchat.resumePick")}</span>
              </button>
            ))
          )}
        </section>
      )}
      {narrow && (
        <SideQuestions
          items={sideQuestions}
          onFollowUp={openSideQuestion}
          onToggleCollapse={(id) =>
            setSideQuestions((cur) => cur.map((it) => (it.id === id ? { ...it, collapsed: !it.collapsed } : it)))
          }
          onDismiss={(id) => setSideQuestions((cur) => cur.filter((it) => it.id !== id))}
          onAddToDraft={addExcerptToDraft}
        />
      )}
      <TurnFilesSummary cwd={rec.cwd} running={busy} turnSignal={turnCount} />
      {queue.panel}
      <Composer
        key={key}
        bot={bot}
        voice={narrow ? localVoiceBot : undefined}
        voiceFallback={narrow}
        voicePromptHint={narrow ? voicePromptHint : undefined}
        voiceDefaultTidy={narrow}
        running={busy}
        onStop={handleStop}
        asking={asks.length > 0}
        offline={narrow ? (connOpen && !live) : !live}
        offlineText={offlineText}
        onSend={handleSend}
        onScheduleInput={narrow ? queue.onScheduleInput : undefined}
        onSchedule={narrow ? queue.openSchedule : undefined}
        transferKey={key}
        terminalDraft={rec.id}
        onSendFiles={narrow && !rec.remote ? handleSendFiles : undefined}
        commands={narrow ? slashCommands : undefined}
        onPickCommand={narrow ? handlePickCommand : undefined}
        onBtw={narrow ? openSideQuestion : undefined}
        history={narrow ? history : undefined}
        fileTarget={{ cwd: rec.cwd }}
      />
      {narrow && peekOpen && <TerminalPeek sessionId={rec.id} title={title} onClose={() => setPeekOpen(false)} />}
    </div>
  );
}
