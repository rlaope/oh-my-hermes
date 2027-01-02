import { draftRevision, getDraft, setDraft, swarmDraftKey } from "../app/drafts";
import type { SwarmRun } from "./types";
import type { Mutate } from "./Flow";

/** Send what is typed for the team, or for one ticket. Text typed while it was on its way stays in the composer,
 *  and the answer is then false: there is still something to send. */
export async function sendDraft(run: SwarmRun, ticket: string | undefined, mutate: Mutate): Promise<boolean> {
  const scope = swarmDraftKey(run.id, ticket);
  const text = getDraft(scope).trim();
  if (!text) return false;
  const revision = draftRevision(scope);
  const sent = await mutate({ action: "message", run: run.id, ...(ticket ? { ticket } : {}), text });
  if (sent && revision === draftRevision(scope)) setDraft(scope, "");
  return sent && !getDraft(scope).trim();
}

/** What one Retry for everything must do first, so no bot runs again without a correction that is already typed:
 *  open the ticket that holds one, or send the team's. */
export function beforeRetry(run: SwarmRun, tickets: readonly { id: string }[]): { open?: string; send?: true } {
  const held = tickets.find(ticket => getDraft(swarmDraftKey(run.id, ticket.id)).trim());
  if (held) return { open: held.id };
  return getDraft(swarmDraftKey(run.id)).trim() ? { send: true } : {};
}
