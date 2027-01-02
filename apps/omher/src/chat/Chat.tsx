import "./chat.css";
import "./phone.css";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { approvalModeKey, askingIn, selectAsks, useStore, type MessageItem } from "../state/store";
import { Header } from "./parts/Header";
import { Timeline, type TimelineUpdates } from "./parts/Timeline";
import { Composer } from "./parts/Composer";
import { usePersistentChat } from "./parts/PersistentLine";
import { OmhPromptLine } from "../onboarding/OmhPromptLine";
import { ConnectBlock } from "./connect/ConnectBlock";
import { LostTurnBlock } from "./parts/LostTurnBlock";
import { ComputerLine } from "./computer/ComputerLine";
import { latestAnswer } from "./computer/needsScreen";
import { t } from "../i18n";
import { slots } from "../features";
import { Pill } from "../ui";
import { reasoningPill } from "./model/levels";
import { ThreadChat } from "../threads/ThreadChat";
import { ApprovalMode } from "./parts/ApprovalMode";
import { phonePage, useServerMode } from "../app/remote";
import { useNarrow } from "../app/narrow";
import { getDraft, MAX_LEN, setDraft } from "../app/drafts";
import { TurnFilesSummary } from "../elsewhere/TurnFilesSummary";
import { buildSideAnswer, SideQuestions, type SideQuestionItem } from "./parts/SideQuestions";
import "../sidebar/telemetry.css";

/** How long the chat pane stays blank waiting for the first bot list before it says where things stand. */
export const BOTS_GRACE_MS = 1000;

/** The selected bot's one main chat: header, timeline, composer. */
export function Chat({ botName, role, Updates }: { botName?: string; role?: "lead" | "peek"; Updates?: TimelineUpdates } = {}) {
  const s = useStore();
  // on a server (rule 47) a file of this computer is never sent: no +, drop or paste, one quiet line instead
  const remote = useServerMode().mode === "remote";
  const narrow = useNarrow();
  const [sideQuestions, setSideQuestions] = useState<SideQuestionItem[]>([]);
  const btwSeqRef = useRef(0);
  // The bot list is late: past this the pane says where things stand again (a bridge that never opens, a hello or a
  // bots.list that failed or never answers), so a launch that goes wrong is never a blank pane.
  const [late, setLate] = useState(false);
  useEffect(() => {
    if (s.botsRead) return;
    const h = setTimeout(() => setLate(true), BOTS_GRACE_MS);
    return () => clearTimeout(h);
  }, [s.botsRead]);
  const bot = s.bots.find((b) => b.name === (botName ?? s.selectedBot)) ?? null;
  const chat = bot ? s.chats[bot.name] : undefined;
  const asking = !!bot && selectAsks(s).some((a) => a.bot === bot.name);
  const persistent = usePersistentChat(
    !remote && (role === "lead" || (!s.ui.thread && s.ui.view === "chat")) && s.conn === "open" && bot && bot.status !== "offline" && !bot.name.includes(":") ? bot.name : null,
    chat, asking, s.persistent,
  );
  const latest = latestAnswer(chat?.items)?.id;
  const running = !!chat?.turn;
  useEffect(() => {
    setSideQuestions([]);
  }, [bot?.name]);
  const botTurns = useMemo<{ text: string }[]>(() => {
    const out: { text: string }[] = [];
    for (const it of chat?.items ?? []) {
      if (it.kind === "user" || it.kind === "assistant") out.push({ text: it.text });
    }
    return out;
  }, [chat?.items]);
  const openBotSideQuestion = useCallback(
    (question: string) => {
      if (!bot) return;
      const lastTurn = botTurns[botTurns.length - 1];
      const answer = buildSideAnswer(question, {
        sessionTitle: bot.display_name,
        turnCount: botTurns.length,
        recentExcerpt: lastTurn?.text.slice(0, 140),
      });
      setSideQuestions((cur) => [
        ...cur.map((it) => ({ ...it, collapsed: true })),
        { id: ++btwSeqRef.current, question, answer, createdAt: Date.now(), collapsed: false },
      ]);
    },
    [bot, botTurns],
  );
  const afterAnswer = useCallback(
    (it: MessageItem) => bot && latest === it.id && <ComputerLine bot={bot} answer={it} running={running} />,
    [bot, latest, running],
  );
  // Stable, so a streamed answer does not re-render the transcript. The pinned Lead and the open chat are both mounted:
  // focus the composer of this pane, never the first one in the window.
  const pane = useRef<HTMLDivElement>(null);
  const starterBot = bot?.name;
  const onStarter = useCallback((text: string) => {
    if (!starterBot) return;
    const cur = getDraft(starterBot);
    const next = cur.trim() === "" ? text : cur.includes(text) ? cur : `${cur}\n${text}`;
    if (next !== cur && next.length <= MAX_LEN) setDraft(starterBot, next);
    pane.current?.querySelector<HTMLTextAreaElement>('[data-testid="composer"]')?.focus();
  }, [starterBot]);
  if (!bot) {
    // The bot list is still out (`bots.list`): nothing here for a moment. Every line this pane can show would be
    // wrong for the frames before the list is back: "Hermes has no bot yet" while the bots are on their way,
    // "Connecting to Hermes…" after the bridge is already open. A launch that failed (lastError) or a list later than
    // BOTS_GRACE_MS gets its line back.
    if (!s.botsRead && !s.lastError && !late) return null;
    // no bot at all: one line that says Hermes has none yet and where to connect one (the + menu), no command
    const none = s.conn === "open" && s.bots.length === 0;
    return (
      <div className="chat-empty" data-testid="chat-empty">
        {none ? (
          <span>{t(narrow ? "chat.noBotsHintPhone" : "chat.noBotsHint")}</span>
        ) : s.conn === "open" ? (
          t("chat.pick")
        ) : (
          t("chat.connecting")
        )}
      </div>
    );
  }
  // a thread of this bot (sidebar tree): the same parts, fed by the thread's chat
  if (role !== "lead" && s.ui.thread) return <ThreadChat bot={bot} thread={s.ui.thread} peek={role === "peek"} />;
  // the bridge is away (it reconnects by itself): the composer says so and waits, like a bot that is offline
  const away = s.conn !== "open";
  const approvalKey = approvalModeKey(s, bot.name);
  const Picker = slots.modelPicker;
  const fallbackModel = chat?.model || bot.model;
  const fallbackReasoning = reasoningPill(chat?.reasoning ?? "", chat?.reasoningWire);
  const modelControl = Picker ? (
    <Picker bot={bot} chat={chat} />
  ) : (
    <Pill as="span" className="model-pill">
      <span data-testid="model-label" title={fallbackModel}>
        {fallbackModel}
      </span>
      {fallbackReasoning && (
        <>
          <span className="sep" />
          <span className="eff">{fallbackReasoning}</span>
        </>
      )}
    </Pill>
  );
  return (
    <>
      <Header bot={bot} />
      <div className="pane" data-pane={bot.name} ref={pane}>
        <Timeline
          Updates={Updates}
          bot={bot}
          onStarter={away || (bot.status === "offline" && !bot.host) ? undefined : onStarter}
          speak={bot}
          genuiBot={!remote && !bot.host && !phonePage() ? bot.name : undefined}
          // the bot's latest answer said it needed this computer's screen: one quiet line under it (rule 52)
          afterAnswer={afterAnswer}
        />
        {/* Hermes says the bot cannot answer (no AI account): one quiet block above the composer, so a long chat
            that loses its account still shows it without scrolling */}
        <ConnectBlock bot={bot} />
        {/* Hermes lost a turn of this chat when it stopped mid-turn: the chat is paused until the person discards it */}
        <LostTurnBlock bot={bot.name} name={bot.display_name} chat={chat} offline={bot.status === "offline"} />
        <OmhPromptLine bot={bot} />
        {persistent.line}
        {narrow && (
          <TurnFilesSummary botName={bot.name} running={running} turnSignal={botTurns.length} />
        )}
        {narrow && (
          <SideQuestions
            items={sideQuestions}
            onFollowUp={openBotSideQuestion}
            onToggleCollapse={(id) =>
              setSideQuestions((cur) => cur.map((it) => (it.id === id ? { ...it, collapsed: !it.collapsed } : it)))
            }
            onDismiss={(id) => setSideQuestions((cur) => cur.filter((it) => it.id !== id))}
            onAddToDraft={(excerpt) => {
              const cur = getDraft(bot.name);
              setDraft(bot.name, cur ? `${cur}\n${excerpt}` : excerpt);
            }}
          />
        )}
        <Composer
          key={bot.name}
          bot={role ? { ...bot, display_name: `${t(role === "lead" ? "lead.title" : "lead.peek")} (@${bot.name})` } : bot}
          voice={bot}
          voiceFallback={narrow}
          voiceDefaultTidy={narrow}
          running={!!chat?.turn}
          asking={askingIn(s, bot.name)}
          offline={bot.status === "offline" || away}
          mayType={away || !!bot.host} // the link is coming back: the words wait in the box
          offlineText={away ? t("chat.connecting") : undefined}
          skills
          plugins
          modelControl={<>
            {modelControl}
            {approvalKey && !remote && !bot.host && bot.status === "online" && chat?.sessionId &&
              <ApprovalMode key={approvalKey} scope={approvalKey} bot={bot.name} session={chat.sessionId}
                running={!!chat.turn} request={s.approvalMode} />}
          </>}
          onBtw={narrow ? openBotSideQuestion : undefined}
          onSend={(text) => void s.send(text, undefined, bot.name)}
          onDirectSend={persistent.input}
          onQueue={(text) => void s.send(text, { queue: true }, bot.name)}
          onVoiceSend={(text, opts) => s.send(text, opts, bot.name)}
          onSendFiles={remote ? undefined : (text, files) => s.sendWithFiles(text, files, bot.name)}
          foot={
            remote ? (
              <div className="cmp-held" role="note" data-testid="composer-no-files">
                {t("remote.noFiles")}
              </div>
            ) : undefined
          }
          onStop={() => void s.interrupt(bot.name)}
          reply={s.replyTo[bot.name] ?? null}
          onClearReply={() => s.setReplyTo(null, bot.name)}
          messageReply={!phonePage()}
          onNewThread={bot.status === "offline" ? undefined : (first) => s.newThreadWith(bot.name, first)}
        />
      </div>
    </>
  );
}
