import { clippedTitle } from "../ui/clippedTitle";
// A thread of a bot in the main column: the bot's own header, timeline and composer, fed by the thread's chat
// (`fold:<bot>:<thread>`). Same Chat parts as the main chat; only where the words go differs. The composer's bottom
// bar holds the thread's own model control (chat/model/ModelPicker.slot.tsx with `thread`).
import { useCallback, useEffect, useMemo } from "react";
import { approvalModeKey, askingIn, useStore, type MessageItem } from "../state/store";
import type { Bot } from "../lib/protocol";
import { Timeline } from "../chat/parts/Timeline";
import { Composer } from "../chat/parts/Composer";
import { PanelButton } from "../chat/parts/PanelButton";
import { LostTurnBlock } from "../chat/parts/LostTurnBlock";
import { ComputerLine } from "../chat/computer/ComputerLine";
import { latestAnswer } from "../chat/computer/needsScreen";
import { AV, Avatar } from "../ui";
import { slots } from "../features";
import { t } from "../i18n";
import { useHandover } from "./ThreadHandover";
import { threadKey } from "./types";
import { rowStatus } from "./ThreadTree";
import { StatusGlyph } from "./StatusGlyph";
import { ThreadPrCard, useThreadPrs } from "./ThreadPrs";
import { namedPrs, withState } from "./prs";
import { ApprovalMode } from "../chat/parts/ApprovalMode";
import { phonePage, useServerMode } from "../app/remote";
import { MoveToProjectButton } from "../spaces/MoveToProjectMenu";
import { canMoveThread } from "../spaces/spaceModel";

export function ThreadChat({ bot, thread, peek }: { bot: Bot; thread: string; peek?: boolean }) {
  const s = useStore();
  // on a server (rule 47) a file of this computer is never sent: no +, drop or paste, as in the main chat
  const serverMode = useServerMode().mode === "remote";
  const key = threadKey(bot.name, thread);
  const chat = s.chats[key];
  const row = (s.threads[bot.name] ?? []).find((r) => r.thread === thread);
  const title = row?.title || t("thread.untitled");
  const away = s.conn !== "open";
  const approvalKey = approvalModeKey(s, key);
  // the thread's chat stands in for a bot in the timeline and composer (its key, the bot's own picture and model)
  const running = !!chat?.turn;
  const model = chat?.model || bot.model;
  const as = useMemo<Bot>(() => ({ ...bot, name: key, model, running }), [bot, key, model, running]);
  const face = useMemo(() => <Avatar bot={bot.name} size={AV.md} />, [bot.name]);
  // the pull requests its bot named (rule 40): read when the thread opens; a card under the answer that last named each
  const prs = useThreadPrs();
  useEffect(() => prs.read(bot.name, thread, "open"), [prs, bot.name, thread]);
  // A delta replaces the activity row but preserves chat.messages. A changed answer (including
  // a preview being confirmed) rebuilds that projection. Read items for the preview-only flag.
  const named = useMemo(() => namedPrs(chat?.items ?? []), [key, chat?.messages]);
  const read = prs.get(bot.name, thread)?.prs;
  const cards = useMemo(() => withState(named, read), [named, read]);
  const remote = !!bot.host;
  const busy = prs.busy(bot.name, thread);
  const latest = latestAnswer(chat?.items)?.id;
  const afterAnswer = useCallback((it: MessageItem) => (
    <>
      {cards
        .filter((c) => c.at === it.id)
        .map((c) => <ThreadPrCard key={c.url} pr={c} remote={remote} busy={busy} onRefresh={() => prs.read(bot.name, thread, "refresh")} />)}
      {/* the thread's latest answer needed the screen: the same line as the main chat, for the bot itself */}
      {latest === it.id && <ComputerLine bot={bot} answer={it} running={running} />}
    </>
  ), [cards, remote, busy, prs, bot, thread, latest, running]);
  // the thread's own model control: it starts on the bot's model, and a pick here changes this thread only
  const Picker = slots.modelPicker;
  const handover = useHandover(bot.name, thread, row?.cwd ?? "", !remote && !serverMode && !phonePage());
  return (
    <>
      <header className="head th-head" data-testid="thread-header">
        <button type="button" className="who-btn" onClick={() => void s.openThread(bot.name, null)} data-testid="thread-back">
          <Avatar bot={bot.name} size={AV.md} />
          <span className="head-title th-head-bot" onPointerEnter={clippedTitle}>{bot.display_name}</span>
        </button>
        <span className="th-head-sep" aria-hidden="true">
          /
        </span>
        {row && <StatusGlyph status={rowStatus(s, bot.name, row)} />}
        <span className="head-title th-head-title" data-testid="thread-title" onPointerEnter={clippedTitle}>
          {title}
        </span>
        <div className="head-right" data-testid="thread-head-right">
          {canMoveThread(bot, serverMode) && (
            <MoveToProjectButton bot={bot.name} thread={thread} currentCwd={row?.cwd} />
          )}
          {/* the bot's right panel (Details, Plans), as in its main chat: a thread's work runs under the same bot */}
          <PanelButton bot={bot} />
        </div>
      </header>
      <div className="pane" data-pane={key} data-testid="thread-chat" data-thread={thread}>
        <Timeline
          bot={as}
          face={face}
          connectionNotice={false}
          speak={bot}
          messageReply
          genuiBot={!serverMode && !bot.host && !phonePage() ? bot.name : undefined}
          afterAnswer={afterAnswer}
          emptyHint={
            !chat?.turn && (
              <div className="th-empty" data-testid="thread-empty">
                {t("thread.newHint", { name: bot.display_name })}
              </div>
            )
          }
        />
        <LostTurnBlock bot={bot.name} session={thread} name={bot.display_name} chat={chat} offline={bot.status === "offline"} />
        {handover.receipts}
        <Composer
          onHandover={handover.send}
          key={key}
          bot={peek ? { ...as, display_name: `@${bot.name} · ${title}` } : as}
          voice={bot}
          messageReply={!phonePage()}
          running={!!chat?.turn}
          asking={askingIn(s, key)}
          // `$skill` and `/command` menus, as in the bot's main chat: they are the bot's, listed under its own name
          skills
          skillsOf={bot.name}
          // one control per thread: a request still out for another thread never holds or notes on this one
          modelControl={<>
            {Picker && <Picker key={thread} bot={bot} chat={chat} thread={thread} />}
            {approvalKey && !remote && !bot.host && bot.status === "online" && !serverMode && !row?.pending && chat?.sessionId === thread &&
              <ApprovalMode key={approvalKey} scope={approvalKey} bot={bot.name} session={chat.sessionId}
                thread running={!!chat.turn} request={s.approvalMode} />}
          </>}
          // a thread still being created, or a link that is coming back, takes text and no message yet
          offline={bot.status === "offline" || away || !!row?.pending}
          mayType={away || !!row?.pending || !!bot.host}
          offlineText={row?.pending ? t("thread.starting") : away ? t("chat.connecting") : undefined}
          onSend={(text) => void s.threadSend(bot.name, thread, text)}
          onQueue={(text) => void s.threadSend(bot.name, thread, text, { queue: true })}
          onVoiceSend={async (text, opts) => {
            await s.threadSend(bot.name, thread, text, opts);
          }}
          onSendFiles={serverMode ? undefined : (text, files) => s.threadSendWithFiles(bot.name, thread, text, files)}
          onStop={() => void s.threadInterrupt(bot.name, thread)}
          // `./thread` here opens a sibling thread under the same bot, as it does in the bot's main chat
          onNewThread={bot.status === "offline" ? undefined : (first) => s.newThreadWith(bot.name, first)}
        />
      </div>
    </>
  );
}
