// The runners of a bot's steps after Hermes made it (spec.ts): each does one fixed thing through a path omher already
// has, and says whether it went through. A step that did not is written down as pending for the bot's page (Retry /
// Forget); one that did is taken off. Nothing here makes, changes or removes a profile file itself.
import { getStore } from "../state/store";
import { facePicture } from "../addbot/faces";
import { openGatewaySetup } from "../addbot/connectHost";
import { applyTemplate, sendOnce } from "../addbot/pending";
import { roleMessage } from "../addbot/templates";
import { addPendingStep, clearPendingStep, type PendingStep } from "./spec";

/** Run one step for `bot`: true when it went through. Never throws. */
export async function runStep(bot: string, step: PendingStep): Promise<boolean> {
  try {
    switch (step.id) {
      case "picture":
        await getStore().actions.setAvatar(bot, await facePicture(step.face));
        return true;
      case "template":
        // applyTemplate keeps the template pending itself while the bot cannot use it yet
        return (await applyTemplate(bot, step.template)) === "sent";
      case "message": {
        const text = roleMessage(step.role, step.style, step.own);
        return !!text && (await sendOnce(bot, text));
      }
      case "connect":
        return await openGatewaySetup(bot);
    }
  } catch {
    return false;
  }
}

/** Run `step` and keep the pending list in step with what happened. */
export async function runAndRecord(bot: string, step: PendingStep): Promise<boolean> {
  const ok = await runStep(bot, step);
  if (ok) clearPendingStep(bot, step.id);
  else addPendingStep(bot, step);
  return ok;
}
