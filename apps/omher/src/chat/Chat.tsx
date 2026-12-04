import "./chat.css";
import { selectAsks, useStore } from "../state/store";
import { Header } from "./parts/Header";
import { Timeline } from "./parts/Timeline";
import { Composer } from "./parts/Composer";
import { promptsOf } from "./parts/promptHistory";
import { OmhPromptLine } from "../onboarding/OmhPromptLine";
import { ConnectBlock } from "./connect/ConnectBlock";
import { LostTurnBlock } from "./parts/LostTurnBlock";
import { ComputerLine } from "./computer/ComputerLine";
import { latestAnswer } from "./computer/needsScreen";
import { t } from "../i18n";
import { ThreadChat } from "../threads/ThreadChat";
import { useServerMode } from "../app/remote";

/** The selected bot's one main chat: header, timeline, composer. */
export function Chat() {
  const s = useStore();
  // on a server (rule 47) a file of this computer is never sent: no +, drop or paste, one quiet line instead
  const remote = useServerMode().mode === "remote";
  const bot = s.bots.find((b) => b.name === s.selectedBot) ?? null;
  if (!bot) {
    // The bot list is still out (`bots.list`): nothing here. Every line this pane can show would be wrong for the
    // frames before the list is back: "Hermes has no bot yet" while the bots are on their way, "Connecting to
    // Hermes…" after the bridge is already open.
    if (!s.botsRead) return null;
    // no bot at all: one line that says Hermes has none yet and where to connect one (the + menu), no command
    const none = s.conn === "open" && s.bots.length === 0;
    return (
      <div className="chat-empty" data-testid="chat-empty">
        {none ? (
          <span>{t("chat.noBotsHint")}</span>
        ) : s.conn === "open" ? (
          t("chat.pick")
        ) : (
          t("chat.connecting")
        )}
      </div>
    );
  }
  // a thread of this bot (sidebar tree): the same parts, fed by the thread's chat
  if (s.ui.thread) return <ThreadChat bot={bot} thread={s.ui.thread} />;
  const chat = s.chats[bot.name];
  const asking = selectAsks(s).some((a) => a.bot === bot.name);
  // the bridge is away (it reconnects by itself): the composer says so and waits, like a bot that is offline
  const away = s.conn !== "open";
  return (
    <>
      <Header bot={bot} chat={chat} />
      <div className="pane" data-pane={bot.name}>
        <Timeline
          bot={bot}
          speak={bot}
          // the bot's latest answer said it needed this computer's screen: one quiet line under it (rule 52)
          afterAnswer={(it) => latestAnswer(chat?.items)?.id === it.id && <ComputerLine bot={bot} answer={it} running={!!chat?.turn} />}
        />
        {/* Hermes says the bot cannot answer (no AI account): one quiet block above the composer, so a long chat
            that loses its account still shows it without scrolling */}
        <ConnectBlock bot={bot} />
        {/* Hermes lost a turn of this chat when it stopped mid-turn: the chat is paused until the person discards it */}
        <LostTurnBlock bot={bot.name} name={bot.display_name} chat={chat} offline={bot.status === "offline"} />
        <OmhPromptLine bot={bot} />
        <Composer
          key={bot.name}
          bot={bot}
          voice={bot}
          running={!!chat?.turn}
          asking={asking}
          offline={bot.status === "offline" || away}
          offlineText={away ? t("chat.connecting") : undefined}
          skills
          plugins
          history={promptsOf(chat?.items)}
          onSend={(text) => void s.send(text)}
          onSendFiles={remote ? undefined : (text, files) => s.sendWithFiles(text, files)}
          foot={
            remote ? (
              <div className="cmp-held" role="note" data-testid="composer-no-files">
                {t("remote.noFiles")}
              </div>
            ) : undefined
          }
          onStop={() => void s.interrupt()}
          reply={s.replyTo[bot.name] ?? null}
          onClearReply={() => s.setReplyTo(null, bot.name)}
          onNewThread={bot.status === "offline" ? undefined : (first) => s.newThreadWith(bot.name, first)}
        />
      </div>
    </>
  );
}
