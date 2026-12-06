// Typed bridge client for the five OMH memory RPC ops (`memory.summary`, `memory.reflect`,
// `memory.export_wiki`, `memory.export_icons`, `memory.sync_discord_emoji`).
// Keeps its own small BridgeClient connection, matching `src/items/client.ts`.
import { BridgeClient } from "../../lib/bridge";

export interface MemorySummary {
  bot: string;
  approved_count: number;
  drawer_count: number;
  graph_entities: number;
  graph_edges: number;
  wing_count: number;
  recall_glyphs: Record<string, string>;
  discord_connected: boolean;
  discord_emoji_synced: boolean;
}

export interface MemoryReflectResult {
  ok: boolean;
  entities: number;
  edges: number;
  duplicate_clusters: number;
  contradiction_candidates: number;
}

export interface MemoryWikiExportResult {
  ok: boolean;
  output_dir: string;
  files_written: number;
  record_count: number;
}

export interface MemoryIconExportResult {
  ok: boolean;
  dir: string;
  svg: string;
  png: string;
}

export interface MemoryDiscordSyncResult {
  ok: boolean;
  bot: string;
  emoji_name: string;
  emoji_id: string;
  glyph: string;
  created: boolean;
}

export interface MemoryApi {
  summary(bot?: string): Promise<MemorySummary>;
  reflect(bot?: string): Promise<MemoryReflectResult>;
  exportWiki(outputDir: string, includeDrawers?: boolean, bot?: string): Promise<MemoryWikiExportResult>;
  exportIcons(outputDir: string, bot?: string): Promise<MemoryIconExportResult>;
  syncDiscordEmoji(bot?: string): Promise<MemoryDiscordSyncResult>;
}

type RequestFn = (op: string, params: Record<string, unknown>) => Promise<unknown>;

let client: BridgeClient | null = null;

async function request(op: string, params: Record<string, unknown>): Promise<unknown> {
  if (!client) client = new BridgeClient();
  await client.connect();
  return (client.request.bind(client) as unknown as RequestFn)(op, params);
}

const botParam = (bot?: string): Record<string, unknown> => (bot ? { bot } : {});

export const memoryApi: MemoryApi = {
  summary: (bot) => request("memory.summary", botParam(bot)) as Promise<MemorySummary>,
  reflect: (bot) => request("memory.reflect", botParam(bot)) as Promise<MemoryReflectResult>,
  exportWiki: (outputDir, includeDrawers = true, bot) =>
    request("memory.export_wiki", { ...botParam(bot), output_dir: outputDir, include_drawers: includeDrawers }) as Promise<MemoryWikiExportResult>,
  exportIcons: (outputDir, bot) =>
    request("memory.export_icons", { ...botParam(bot), output_dir: outputDir }) as Promise<MemoryIconExportResult>,
  syncDiscordEmoji: (bot) => request("memory.sync_discord_emoji", botParam(bot)) as Promise<MemoryDiscordSyncResult>,
};

/** Tests: drop the kept connection. */
export function closeMemoryClient(): void {
  client?.close();
  client = null;
}
