// A bot template the person chose for a new bot that could not apply it yet (it had no oh-my-hermes skills before
// `omh apply --profile <name>` or the next `omh update`). Kept as the bot's pending `template` step in this computer's
// storage for the app (`omher.pendingSteps`, src/bots/spec.ts; New bot's older `omher.pendingTemplates` is moved there
// once) so the bot's page can offer Apply template later; a convenience only, an empty or unreadable store offers nothing.
import { getStore } from "../state/store";
import { withBridge } from "./bots";
import { APPLY_SKILL, applyMessage } from "./templates";
import { addPendingStep, clearPendingStep, pendingSteps } from "../bots/spec";

export function pendingTemplate(bot: string): string | null {
  const step = pendingSteps(bot).find((s) => s.id === "template");
  return step?.id === "template" ? step.template : null;
}

export function setPendingTemplate(bot: string, template: string): void {
  addPendingStep(bot, { id: "template", template });
}

export function clearPendingTemplate(bot: string): void {
  clearPendingStep(bot, "template");
}

/** Whether the bot's own skill folders hold the template skill (rule 19's read, `skills.list`). */
export async function hasApplySkill(bot: string): Promise<boolean> {
  const { skills } = await withBridge((b) => b.request("skills.list", { bot }));
  return skills.some((s) => s.name === APPLY_SKILL);
}

/**
 * Send the one apply message to `bot`'s main chat, only once the bot has the template skill. Returns false (and sends
 * nothing) while it does not; the template then stays pending for the bot's page. `rest` (New bot's role and style,
 * `roleMessage`) follows the apply line in the same message, so a new bot gets one first message.
 */
export async function applyTemplate(bot: string, template: string, rest = ""): Promise<boolean> {
  if (!(await hasApplySkill(bot).catch(() => false))) {
    setPendingTemplate(bot, template);
    return false;
  }
  const text = [applyMessage(template), rest].filter(Boolean).join(" ");
  if (!(await sendOnce(bot, text))) {
    // it did not go out: it stays pending, and the page offers Apply template again
    setPendingTemplate(bot, template);
    return false;
  }
  clearPendingTemplate(bot);
  return true;
}

/** Send `text` to `bot`'s main chat; false when it did not go out. The one send of the whole Add bot code. */
export async function sendOnce(bot: string, text: string): Promise<boolean> {
  const store = getStore();
  try {
    await store.actions.sendTo(bot, text);
    // `send` keeps a failed send in the chat with its error rather than throwing
    const items = store.getState().chats[bot]?.items ?? [];
    const mine = [...items].reverse().find((i) => i.kind === "user" && i.text === text);
    return !(mine && "error" in mine && mine.error);
  } catch {
    return false;
  }
}
