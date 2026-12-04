// A thread of a bot in the main column: the bot's own header, timeline and composer, fed by the thread's chat
// (`fold:<bot>:<thread>`). Same Chat parts as the main chat; only where the words go differs. The header's right
// end holds the thread's own model control (chat/model/ModelPicker.slot.tsx with `thread`).
import { useEffect } from "react";
import { selectAsks, useStore } from "../state/store";
import type { Bot } from "../lib/protocol";
import { Timeline } from "../chat/parts/Timeline";
import { Composer } from "../chat/parts/Composer";
import { PanelButton } from "../chat/parts/PanelButton";
import { LostTurnBlock } from "../chat/parts/LostTurnBlock";
import { ComputerLine } from "../chat/computer/ComputerLine";
import { latestAnswer } from "../chat/computer/needsScreen";
import { promptsOf } from "../chat/parts/promptHistory";
import { Avatar } from "../ui";
import { slots } from "../features";
import { t } from "../i18n";
import { threadKey } from "./types";
import { rowStatus } from "./ThreadTree";
import { StatusGlyph } from "./StatusGlyph";
import { ThreadPrCard, useThreadPrs } from "./ThreadPrs";
import { namedPrs, withState } from "./prs";
import { useServerMode } from "../app/remote";

export function ThreadChat({ bot, thread }: { bot: Bot; thread: string }) {
  const s = useStore();
  // on a server (rule 47) a file of this computer is never sent: no +, drop or paste, as in the main chat
  const serverMode = useServerMode().mode === "remote";
  const key = threadKey(bot.name, thread);
  const chat = s.chats[key];
  const row = (s.threads[bot.name] ?? []).find((r) => r.thread === thread);
  const title = row?.title || t("thread.untitled");
  const away = s.conn !== "open";
  // the thread's chat stands in for a bot in the timeline and composer (its key, the bot's own picture and model)
  const as: Bot = { ...bot, name: key, model: chat?.model || bot.model, running: !!chat?.turn };
  // the pull requests its bot named (rule 40): read when the thread opens; a card under the answer that last named each
  const prs = useThreadPrs();
  useEffect(() => prs.read(bot.name, thread, "open"), [prs, bot.name, thread]);
  const cards = withState(namedPrs(chat?.items ?? []), prs.get(bot.name, thread)?.prs);
  const remote = !!bot.host;
  const busy = prs.busy(bot.name, thread);
  // the thread's own model control: it starts on the bot's model, and a pick here changes this thread only
  const Picker = slots.modelPicker;
  return (
    <>
      <header className="head th-head" data-testid="thread-header">
        <button type="button" className="who-btn" onClick={() => void s.openThread(bot.name, null)} title={bot.display_name} data-testid="thread-back">
          <Avatar bot={bot.name} size={26} />
          <span className="head-title th-head-bot">{bot.display_name}</span>
        </button>
        <span className="th-head-sep" aria-hidden="true">
          /
        </span>
        {row && <StatusGlyph status={rowStatus(s, bot.name, row)} />}
        <span className="head-title th-head-title" data-testid="thread-title" title={title}>
          {title}
        </span>
        <div className="head-right" data-testid="thread-head-right">
          {/* one control per thread: a request still out for another thread never holds or notes on this one */}
          {Picker && <Picker key={thread} bot={bot} chat={chat} thread={thread} />}
          {/* the bot's right panel (Details, Plans), as in its main chat: a thread's work runs under the same bot */}
          <PanelButton bot={bot} />
        </div>
      </header>
      <div className="pane" data-pane={key} data-testid="thread-chat" data-thread={thread}>
        <Timeline
          bot={as}
          face={<Avatar bot={bot.name} size={28} />}
          connectionNotice={false}
          speak={bot}
          afterAnswer={(it) => (
            <>
              {cards
                .filter((c) => c.at === it.id)
                .map((c) => <ThreadPrCard key={c.url} pr={c} remote={remote} busy={busy} onRefresh={() => prs.read(bot.name, thread, "refresh")} />)}
              {/* the thread's latest answer needed the screen: the same line as the main chat, for the bot itself */}
              {latestAnswer(chat?.items)?.id === it.id && <ComputerLine bot={bot} answer={it} running={!!chat?.turn} />}
            </>
          )}
          emptyHint={
            !chat?.turn && (
              <div className="th-empty" data-testid="thread-empty">
                {t("thread.newHint", { name: bot.display_name })}
              </div>
            )
          }
        />
        <LostTurnBlock bot={bot.name} session={thread} name={bot.display_name} chat={chat} offline={bot.status === "offline"} />
        <Composer
          key={key}
          bot={as}
          voice={bot}
          running={!!chat?.turn}
          asking={selectAsks(s).some((a) => a.bot === key)}
          // `$skill` and `/command` menus, as in the bot's main chat: they are the bot's, listed under its own name
          skills
          skillsOf={bot.name}
          history={promptsOf(chat?.items)}
          offline={bot.status === "offline" || away}
          offlineText={away ? t("chat.connecting") : undefined}
          onSend={(text) => void s.threadSend(bot.name, thread, text)}
          onSendFiles={serverMode ? undefined : (text, files) => s.threadSendWithFiles(bot.name, thread, text, files)}
          onStop={() => void s.threadInterrupt(bot.name, thread)}
          // `./thread` here opens a sibling thread under the same bot, as it does in the bot's main chat
          onNewThread={bot.status === "offline" ? undefined : (first) => s.newThreadWith(bot.name, first)}
        />
      </div>
    </>
  );
}
