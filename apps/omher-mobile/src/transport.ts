import { BridgeClient, type BridgeOptions } from "../../omher/src/lib/bridge";
import { noteServerMode } from "../../omher/src/app/remote";
import type { Op, OpParams, OpResult } from "../../omher/src/lib/protocol";
import { forwardedUrl, type Forward } from "./tunnel";

const FIELDS = {
  "bots.list": [],
  "chat.open": ["bot", "existing_only"],
  "chat.send": ["bot", "text", "auto_thread", "voice_turn", "surface", "voice_context", "interrupted"],
  "chat.interrupt": ["bot"],
  "approval.respond": ["bot", "choice", "request_id"],
  "clarify.respond": ["bot", "answer", "answers", "request_id"],
  "voice.info": ["bot"],
  "voice.transcribe": ["bot", "data_base64", "mime"],
  "voice.speak": ["bot", "text", "part"],
  "voice.live_status": ["bot"],
  "voice.live_session": ["bot", "sdp", "history"],
  "voice.lease": ["bot", "kind", "lease", "active"],
  "voice.set_mode": ["bot", "mode"],
  "voice.stt.start": ["bot", "sample_rate"],
  "voice.stt.chunk": ["bot", "stream_id", "data_base64"],
  "voice.stt.stop": ["bot", "stream_id"],
  "voice.stt.cancel": ["bot", "stream_id"],
  "voice.tts.start": ["bot"],
  "voice.tts.feed": ["bot", "stream_id", "text"],
  "voice.tts.finish": ["bot", "stream_id"],
  "voice.tts.stop": ["bot", "stream_id"],
} satisfies Partial<Record<Op, readonly string[]>>;

export type MobileOp = keyof typeof FIELDS;

export function isMainBotName(name: unknown): name is string {
  return typeof name === "string" && !!name && !name.includes(":") && !Object.hasOwn(Object.prototype, name);
}

export class MobileBridge {
  readonly #client: BridgeClient;

  constructor(forward: Forward, WebSocketImpl?: BridgeOptions["WebSocketImpl"]) {
    // Set only the shared transport guard. Individual destinations live on
    // MobileBridge instances and never come from the desktop mode singleton.
    noteServerMode({ mode: "remote" });
    this.#client = new BridgeClient({ url: forwardedUrl(forward), WebSocketImpl });
  }

  connect() { return this.#client.connect(); }
  close() { this.#client.close(); }
  onStatus(handler: Parameters<BridgeClient["onStatus"]>[0]) { return this.#client.onStatus(handler); }
  onAny(handler: Parameters<BridgeClient["onAny"]>[0]) { return this.#client.onAny(handler); }

  request<K extends MobileOp>(op: K, params: OpParams<K>, timeout = 30_000): Promise<OpResult<K>> {
    const fields: readonly string[] | undefined = Object.hasOwn(FIELDS, op) ? FIELDS[op] : undefined;
    const envelope = params as Record<string, unknown>;
    if (!fields ||
        Object.keys(envelope).some((key) => !fields.includes(key)) ||
        (fields.includes("bot") && !isMainBotName(envelope.bot)) ||
        (op === "chat.send" && envelope.auto_thread !== false)) {
      return Promise.reject({ code: "mobile_scope", message: "This operation is outside mobile main chat", sent: false });
    }
    return this.#client.request(op, params, timeout);
  }
}
