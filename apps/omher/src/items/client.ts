// The four ops this lane adds to the bridge protocol (BOUNDARY rule 74): `kanban.list` and `kanban.show` (reads), and
// the person's own `kanban.comment` and `kanban.unblock`. Its own small connection, as src/harness/client.ts keeps one,
// so the Items view never touches the store's client or its events.
import { BridgeClient } from "../lib/bridge";
import type { KanbanDetail, KanbanTask } from "./items";

type Request = (op: string, params: Record<string, unknown>) => Promise<unknown>;

let client: BridgeClient | null = null;

async function request(op: string, params: Record<string, unknown>): Promise<unknown> {
  if (!client) client = new BridgeClient();
  await client.connect();
  return (client.request.bind(client) as unknown as Request)(op, params);
}

export const kanbanList = async (bot: string) => ((await request("kanban.list", { bot })) as { tasks: KanbanTask[] }).tasks;
export const kanbanShow = async (bot: string, task: string) => ((await request("kanban.show", { bot, task })) as { task: KanbanDetail }).task;
/** The person's comment, as typed: one call. */
export const kanbanComment = (bot: string, task: string, text: string) => request("kanban.comment", { bot, task, text });
/** The person's Unblock: one call. */
export const kanbanUnblock = (bot: string, task: string) => request("kanban.unblock", { bot, task });

/** Tests: drop the kept connection. */
export function closeKanbanClient(): void {
  client?.close();
  client = null;
}
