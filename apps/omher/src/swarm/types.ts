import type { SwarmParams } from "../lib/protocol";

export type { SwarmParams };

export interface SwarmSummary {
  id: string;
  goal: string;
  status: "planning" | "working" | "reviewing" | "synthesizing" | "blocked" | "done" | "cancelled";
  updated: number;
  paused?: boolean;
  activity?: SwarmActivityTicket[];
}

export type SwarmActivityTicket = Pick<SwarmTicket, "id" | "role" | "title" | "bot" | "status">;
export type SwarmTarget = { run: string; ticket?: string; nonce: number };

export interface SwarmTicket {
  id: string;
  title: string;
  description?: string;
  bot: string;
  role: "plan" | "work" | "review" | "synthesis";
  status: "pending" | "running" | "blocked" | "done" | "cancelled";
  depends: string[];
  attempt: number;
  /** Unix seconds for the current attempt, only while the coordinator is running it. */
  started?: number;
  history?: { attempt: number; bot: string; thread?: string; error?: string; result?: string }[];
  thread?: string;
  result?: string;
  error?: string;
}

export interface SwarmRun extends SwarmSummary {
  bots: string[];
  tickets: SwarmTicket[];
  messages: SwarmMessage[];
  result?: string;
  error?: string;
}

export interface SwarmMessage {
  ticket?: string;
  text: string;
  delivery?: "sent" | "saved" | "unconfirmed";
  targets?: string[];
  completed?: string[];
}
