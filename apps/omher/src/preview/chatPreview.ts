import { botNames, chatTarget, getStore } from "../state/store";

export type FileTarget = {
  kind: "file";
  bot: string;
  /** Original MEDIA line for bridge authorization, canonical name for Finder and Git. */
  source: string;
  path: string;
  name: string;
  size: number;
  tooBig: boolean;
};

export type ChatPreview = FileTarget | { kind: "web"; url: string; back?: FileTarget };

export function showChatPreview(target: ChatPreview): boolean {
  const store = getStore();
  const state = store.getState();
  const { ui, selectedBot } = state;
  if (target.kind === "file" && target.bot.startsWith("fold:")) {
    const { bot, session } = chatTarget(target.bot, botNames(state));
    if (session !== ui.thread) return false;
    target = { ...target, bot };
  }
  if (ui.view !== "chat" || !selectedBot || (target.kind === "file" && target.bot !== selectedBot)) return false;
  const back = ui.chatPreview?.kind === "file" ? ui.chatPreview : ui.chatPreview?.back;
  store.dispatch({ type: "ui.chatPreview", target: target.kind === "web" ? { ...target, back } : target });
  return true;
}

/** The localhost preview has its own explicit opt-in. Never route it through the website pane. */
export function websiteUrl(input: string): string | null {
  try {
    const u = new URL(input);
    const host = u.hostname.toLowerCase().replace(/\.$/, "");
    if (!["http:", "https:"].includes(u.protocol) || u.username || u.password ||
      !host.includes(".") || host.endsWith(".localhost") || host.endsWith(".local") ||
      /^(?:127|0|10|169\.254|192\.168|172\.(?:1[6-9]|2\d|3[01]))\./.test(host)) return null;
    return u.href;
  } catch {
    return null;
  }
}
