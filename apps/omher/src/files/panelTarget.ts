import { serverMode } from "../app/remote";
import type { Bot } from "../lib/protocol";
import { isShell, isTerminalRec } from "../sessions/agents";
import { RTERM } from "../sessions/rterm";
import { getSessions } from "../sessions/sessions";
import { termActs } from "../sessions/termActivity";
import { convChatRef, termDraftKey } from "../sessions/termConv";
import { getStore } from "../state/store";
import { threadKey } from "../threads/types";

export interface PanelSelection {
  bot?: Bot;
  cwd?: string;
  sessionId?: string;
}

/** Resolve again on a tap. A stale panel cannot select a different chat or use a remote terminal's folder locally. */
export function panelTarget({ bot, cwd, sessionId }: PanelSelection) {
  const { ui, selectedBot, bots, chats, hello } = getStore().getState();
  const server = serverMode();
  const host = [server.mode, server.host, hello?.bridge, hello?.hermes.home];
  const recoveryScope = server.mode === "local" && hello?.bridge && hello.hermes.home ? JSON.stringify(host) : null;
  if (sessionId) {
    if (ui.view !== "session" || ui.session !== sessionId || !cwd || bot) return null;
    const sessions = getSessions();
    const { agents, list } = sessions.getState();
    const rec = list.find(r => r.id === sessionId);
    if (!rec || cwd !== (isShell(rec.agent) ? termActs.get(rec.id).cwd ?? rec.cwd : rec.cwd)) return null;
    const remote = !!rec.on || rec.agent === RTERM;
    const draftKey = isTerminalRec(agents, rec)
      ? convChatRef(rec, cwd) ? termDraftKey(rec) : null
      : sessions.chatKey(rec.id);
    return {
      key: JSON.stringify([...host, "session", sessionId, rec.linkId, rec.startedAt, rec.on, cwd, draftKey]),
      recoveryScope: remote ? null : recoveryScope,
      draftKey,
      remote,
    };
  }
  if (!bot || cwd || ui.view !== "chat" || selectedBot !== bot.name) return null;
  const current = bots.find(b => b.name === selectedBot);
  if (!current || current.host?.peer !== bot.host?.peer || current.host?.host !== bot.host?.host) return null;
  const draftKey = ui.thread ? threadKey(bot.name, ui.thread) : bot.name;
  return {
    key: JSON.stringify([...host, "bot", bot.host?.peer, bot.host?.host, bot.name, ui.thread, chats[draftKey]?.sessionId]),
    recoveryScope: bot.host ? null : recoveryScope,
    draftKey,
    remote: !!bot.host,
  };
}

export function panelDraftKey(selection: PanelSelection): string | null {
  return panelTarget(selection)?.draftKey ?? null;
}
