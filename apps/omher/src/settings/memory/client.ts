// Typed bridge client for the OMH memory RPC ops (`memory.summary`, `memory.list`, `memory.lineage`,
// `memory.approve`, `memory.reject`, `memory.pin`, `memory.reflect`, `memory.export_wiki`,
// `memory.export_icons`, `memory.sync_discord_emoji`).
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

export interface MemoryRuleItem {
  id: string;
  state: "record" | "candidate";
  record_type: string;
  summary: string;
  subject: string;
  tags: string[];
  scope_kind: string;
  scope_ref: string;
  pinned: boolean;
  created_at: string;
  updated_at: string;
  recall_count: number;
  last_served_at: string;
}

export interface MemoryListResult {
  bot: string;
  records: MemoryRuleItem[];
  candidates: MemoryRuleItem[];
  counts: {
    approved: number;
    pending: number;
    pinned: number;
  };
  truncated: boolean;
}

export interface MemoryLineageNode {
  record_id: string;
  summary: string;
  record_type: string;
  subject: string;
  created_at: string;
  hop: number;
}

export interface MemoryLineageResult {
  bot: string;
  found: boolean;
  record_id: string;
  record: MemoryLineageNode | null;
  ancestors: MemoryLineageNode[];
  descendants: MemoryLineageNode[];
  unresolved_refs: { ref: string; from: string }[];
  claim_boundary: string;
}

export interface MemoryApproveResult {
  ok: boolean;
  candidate_id: string;
  record_id: string;
}

export interface MemoryRejectResult {
  ok: boolean;
  candidate_id: string;
}

export interface MemoryPinResult {
  ok: boolean;
  record_id: string;
  pinned: boolean;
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

export interface RoomMemoryApi {
  list(bot?: string, opts?: { query?: string; limit?: number }): Promise<MemoryListResult>;
  lineage(recordId: string, bot?: string): Promise<MemoryLineageResult>;
  approve(candidateId: string, bot?: string): Promise<MemoryApproveResult>;
  reject(candidateId: string, reason?: string, bot?: string): Promise<MemoryRejectResult>;
  pin(recordId: string, pinned: boolean, bot?: string): Promise<MemoryPinResult>;
}

type RequestFn = (op: string, params: Record<string, unknown>) => Promise<unknown>;

let client: BridgeClient | null = null;

async function request(op: string, params: Record<string, unknown>): Promise<unknown> {
  if (!client) client = new BridgeClient();
  await client.connect();
  return (client.request.bind(client) as unknown as RequestFn)(op, params);
}

const botParam = (bot?: string): Record<string, unknown> => (bot ? { bot } : {});

export const memoryApi: MemoryApi & RoomMemoryApi = {
  summary: (bot) => request("memory.summary", botParam(bot)) as Promise<MemorySummary>,
  list: (bot, opts) =>
    request("memory.list", {
      ...botParam(bot),
      ...(opts?.query ? { query: opts.query } : {}),
      ...(typeof opts?.limit === "number" ? { limit: opts.limit } : {}),
    }) as Promise<MemoryListResult>,
  lineage: (recordId, bot) =>
    request("memory.lineage", { ...botParam(bot), record_id: recordId }) as Promise<MemoryLineageResult>,
  approve: (candidateId, bot) =>
    request("memory.approve", { ...botParam(bot), candidate_id: candidateId }) as Promise<MemoryApproveResult>,
  reject: (candidateId, reason = "", bot) =>
    request("memory.reject", { ...botParam(bot), candidate_id: candidateId, reason }) as Promise<MemoryRejectResult>,
  pin: (recordId, pinned, bot) =>
    request("memory.pin", { ...botParam(bot), record_id: recordId, pinned }) as Promise<MemoryPinResult>,
  reflect: (bot) => request("memory.reflect", botParam(bot)) as Promise<MemoryReflectResult>,
  exportWiki: (outputDir, includeDrawers = true, bot) =>
    request("memory.export_wiki", { ...botParam(bot), output_dir: outputDir, include_drawers: includeDrawers }) as Promise<MemoryWikiExportResult>,
  exportIcons: (outputDir, bot) =>
    request("memory.export_icons", { ...botParam(bot), output_dir: outputDir }) as Promise<MemoryIconExportResult>,
  syncDiscordEmoji: (bot) => request("memory.sync_discord_emoji", botParam(bot)) as Promise<MemoryDiscordSyncResult>,
};
