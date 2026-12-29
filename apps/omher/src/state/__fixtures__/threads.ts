import type { Bot } from "../../lib/protocol";
import type { ThreadRow } from "../../threads/types";

export function threadFixtures(defaultBot: string, cwd: string) {
  function bot(name: string, display_name: string, status: Bot["status"] = "online"): Bot {
    return {
      name,
      display_name,
      is_default: name === defaultBot,
      model: "claude-opus",
      provider: "anthropic",
      description: "",
      status,
      running: false,
    };
  }

  function row(thread: string, title: string, extra: Partial<ThreadRow> = {}): ThreadRow {
    return {
      thread,
      title,
      cwd,
      started_at: 100,
      running: false,
      needs: false,
      message_count: 2,
      last: 200,
      ...extra,
    };
  }

  return { bot, row };
}
