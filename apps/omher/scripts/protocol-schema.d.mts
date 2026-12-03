// Types for protocol-schema.mjs, so src/lib/protocol.contract.test.ts can import it under `tsc --noEmit`.
export interface Field { optional: boolean; type: string }
export interface Schema {
  version: number;
  ops: Record<string, { params: Record<string, Field>; result: string }>;
  events: Record<string, { fields: Record<string, Field> }>;
  frames: Record<string, unknown>;
}
export interface Surface {
  version: number;
  ops: Record<string, { params: Record<string, "required" | "optional"> }>;
  events: string[];
}
export const APP: string;
export const PATHS: { source: string; schema: string; released: string; doc: string };
export const BLOCK_START: string;
export const BLOCK_END: string;
export const BLESS_HINT: string;
export function formatJson(value: unknown): string;
export function buildSchema(sourceText: string): Schema;
export function surfaceOf(schema: Schema): Surface;
export function contractBreaks(released: Surface, current: Surface): string[];
export function renderOpsBlock(schema: Schema): string;
export function withOpsBlock(doc: string, block: string): string;
