import { agentLabel, folderName } from "../sessions/agents";
import { getSessions } from "../sessions/sessions";
import { clipTitle } from "../sessions/titles";
import { getTermPanel, leafName } from "../terminal/state";
import { paneForChannel } from "../terminal/terms";

// Session ids are strings, panel pane keys are numbers. Neither is a host PTY id.
export type NoticeTarget = { key: string | number; name: string };
export type Targets = readonly (NoticeTarget | undefined)[];

export function addTarget(prev: Targets, target?: NoticeTarget): Targets {
  // Keep the first warning for each terminal and one generic warning on overflow.
  if (prev.some(t => t?.key === target?.key)) return prev;
  if (prev.length >= 128) return prev.includes(undefined) ? prev : [...prev, undefined];
  return [...prev, target];
}

const shortName = (s: string) => clipTitle(s.slice(0, 128).replace(/[\p{Cc}\p{Cf}\s]+/gu, " ").trim(), 28);

/** Snapshot at receipt, using only local labels. Never use the active tab, program output or a prompt-derived title. */
export function noticeTarget(detail: unknown): NoticeTarget | undefined {
  if (!detail || typeof detail !== "object") return;
  const sessions = getSessions();
  let session: string | undefined, pane: number | undefined;
  if ("id" in detail && "channel" in detail && typeof detail.id === "number" && typeof detail.channel === "number") {
    session = sessions.sessionForChannel(detail.id, detail.channel);
    if (!session) pane = paneForChannel(detail.id, detail.channel);
  } else if ("session" in detail && typeof detail.session === "string") {
    session = detail.session;
  } else if ("pane" in detail && typeof detail.pane === "number") {
    pane = detail.pane;
  }
  if (session && /^s\d{1,9}$/.test(session)) {
    const { list, agents } = sessions.getState();
    const row = list.find(r => r.id === session);
    const name = row ? row.title || [folderName(row.cwd), agentLabel(row.agent, agents)].filter(Boolean).join(" · ") : "";
    return { key: session, name: shortName(name) };
  }
  if (pane !== undefined && Number.isSafeInteger(pane) && pane > 0) {
    const shell = getTermPanel().tabs.flatMap(tab => tab.panes).find(p => p.id === pane);
    return { key: pane, name: shell ? shortName(leafName(shell.cwd ?? shell.want)) : "" };
  }
}
