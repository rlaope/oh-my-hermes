// A bot template the person chose for a new bot that could not send its apply message yet.
// Kept as the bot's pending `template` step in this computer's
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

export type TemplateReadiness = "ready" | "missing" | "unreadable";
export type TemplateIssue = Exclude<TemplateReadiness, "ready"> | "sendFailed";

/** Rule 19's read covers both local and registered external skills. It proves only whether the exact skill is listed. */
export async function checkTemplateSkill(bot: string): Promise<TemplateReadiness> {
  try {
    const { skills } = await withBridge((b) => b.request("skills.list", { bot }));
    return skills.some((s) => s.name === APPLY_SKILL) ? "ready" : "missing";
  } catch {
    return "unreadable";
  }
}

/** Send one apply message after a fresh skill read; otherwise leave the template pending with the actual blocker. */
export async function applyTemplate(bot: string, template: string, rest = ""): Promise<"sent" | TemplateIssue> {
  const readiness = await checkTemplateSkill(bot);
  if (readiness !== "ready") {
    setPendingTemplate(bot, template);
    return readiness;
  }
  const text = [applyMessage(template), rest].filter(Boolean).join(" ");
  if (!(await sendOnce(bot, text))) {
    setPendingTemplate(bot, template);
    return "sendFailed";
  }
  clearPendingTemplate(bot);
  return "sent";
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
