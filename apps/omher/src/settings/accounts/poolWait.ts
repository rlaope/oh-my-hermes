// The last `accounts.pool` read per bot (BOUNDARY rule 73), kept so Tasks › Items (rule 74) can say that a running
// item waits on a spent subscription. Subscriptions your bots use notes each read it makes, and so does the Items view
// when it lists a running item. Only the parsed rows the bridge sends are kept, never a key. Nothing here talks to the
// bridge.
import { poolWaitWords, type PoolRead } from "./pool";

const reads = new Map<string, PoolRead>();

/** Keep a bot's latest read. */
export function notePool(read: PoolRead): void {
  reads.set(read.bot, read);
}

/** The waiting line for a bot's running item, from its last kept read; null when there is none. */
export const poolWaitFor = (bot: string, now: number = Date.now() / 1000): string | null => poolWaitWords(reads.get(bot), now);

/** Tests: forget every read. */
export function clearPoolReads(): void {
  reads.clear();
}
