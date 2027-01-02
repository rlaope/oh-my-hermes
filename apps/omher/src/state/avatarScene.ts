import { answerSoFar, botNames, chatTarget, type AppState, type Ask, type Chat } from "./store";
import { isStalled, lastHeard, runningStep, STALL_MS } from "./workStatus";
import { threadKey } from "../threads/types";

// Re-elect a representative when the current one goes quiet, even if no new event arrives.
export function workWake(work: Map<string, BotWork>, now: number): number | null {
  let next = Infinity;
  for (const { chat } of work.values()) {
    if (!chat || runningStep(chat)) continue;
    const deadline = lastHeard(chat) + STALL_MS;
    if (deadline > now) next = Math.min(next, deadline);
  }
  return Number.isFinite(next) ? next : null;
}

export type Pose = "focus" | "run" | "read" | "write" | "search" | "reply"
  // Not work: what a face says once its work stopped, passed or has not begun. Only a caller that knows picks these.
  | "stuck" | "done" | "hello";
const tools = new Map<string, Pose>([
  ["terminal", "run"], ["execute_code", "run"], ["process_manage", "run"],
  ["read_file", "read"], ["web_extract", "read"], ["skill_view", "read"], ["browser_snapshot", "read"],
  ["write_file", "write"], ["patch", "write"],
  ["search_files", "search"], ["web_search", "search"], ["session_search", "search"], ["browser_navigate", "search"],
  ["browser", "search"], ["verify", "read"],
]);

/** Map an observed tool name (for example from room member_activity) to its built-in working face pose. */
export function poseForTool(tool?: string | null, fallback: Pose = "focus"): Pose {
  if (!tool) return fallback;
  return tools.get(tool.toLowerCase()) ?? fallback;
}

// Never infer work from the user's words, tool arguments or a lingering status line.
export function scene(chat: Chat | undefined, now: number): { pose?: Pose; wake?: number } {
  if (!chat?.turn || chat.stale || chat.stepsUnknown || chat.turn.endedAt != null || isStalled(chat, now)) return {};
  const step = runningStep(chat);
  if (step) {
    const wake = step.startedAt + 250;
    if (now >= wake) return { pose: tools.get(step.name) ?? "focus" };
    // Don't flash back to focus for every short tool overlapping a longer one.
    const steps = chat.turn.steps;
    for (let i = steps.length - 1; i >= 0; i--) {
      const other = steps[i];
      if (other.endedAt === undefined && other.startedAt + 250 <= now) {
        return { pose: tools.get(other.name) ?? "focus", wake };
      }
    }
    return { pose: "focus", wake };
  }
  return { pose: answerSoFar(chat.turn) ? "reply" : "focus", wake: lastHeard(chat) + STALL_MS };
}

export interface BotWork { chat?: Chat; waiting?: boolean }

// Aggregate once for the list, including SSH names containing colons and threads not yet listed.
// A request pauses the parent only; an open conversation still owns its own face.
export function botWork(s: AppState, asks: Ask[], now: number): Map<string, BotWork> {
  const result = new Map<string, BotWork>();
  if (s.conn !== "open") return result;
  const known = botNames(s);
  for (const a of asks) result.set(chatTarget(a.bot, known).bot, { waiting: true });
  for (const [bot, rows] of Object.entries(s.threads)) {
    if (rows.some(row => row.needs && !s.chats[threadKey(bot, row.thread)])) result.set(bot, { waiting: true });
  }
  for (const [key, chat] of Object.entries(s.chats)) {
    if (!chat.turn || chat.stale || chat.stepsUnknown) continue;
    const { bot } = chatTarget(key, known);
    const current = result.get(bot);
    if (current?.waiting) continue;
    const prev = current?.chat;
    if (prev) {
      const quiet = isStalled(chat, now);
      if (quiet !== isStalled(prev, now) ? quiet : lastHeard(chat) <= lastHeard(prev)) continue;
    }
    result.set(bot, { chat });
  }
  return result;
}
