import { useSyncExternalStore } from "react";
import type { Bot, OpParams } from "../../omher/src/lib/protocol";
import type { Chat } from "../../omher/src/state/store";
import { mobileStore, voiceScope, type MobileStore } from "./model";
import { isMainBotName, type MobileOp } from "./transport";

// The shared voice hooks name a bot by its voice key (MobileStore.voiceKey: server, connection epoch, bot, the bot's
// generation). The hooks read it on hot paths: on every store publish (each streamed delta of any server) and on a
// voice call's 140 ms poll. So a key is parsed once, and each read looks up only that server and that bot; a key from
// an older connection, or of a bot the server no longer lists or listed again after removing it, resolves to nothing,
// as MobileStore.voiceRoute does.
type Parsed = { serverId: string; epoch: number; bot: string; generation: number };
const PARSED_KEPT = 64;

export function createVoiceAdapter(store: Pick<MobileStore, "view" | "subscribe" | "voiceRequest" | "onVoiceEvent" | "botGeneration">) {
  const parsed = new Map<string, Parsed | null>();

  function parse(key: string): Parsed | null {
    const known = parsed.get(key);
    if (known !== undefined) return known;
    let found: Parsed | null = null;
    try {
      const value: unknown = JSON.parse(key);
      if (Array.isArray(value) && value.length === 4) {
        const [serverId, epoch, bot, generation] = value as unknown[];
        if (typeof serverId === "string" && typeof epoch === "number" && isMainBotName(bot) && Number.isInteger(generation)) {
          found = { serverId, epoch, bot, generation: generation as number };
        }
      }
    } catch { /* Not a voice key. */ }
    if (parsed.size >= PARSED_KEPT) parsed.clear();
    parsed.set(key, found);
    return found;
  }

  /** The current server view and bot behind `key`, or undefined for a stale, foreign or malformed key. */
  function route(key: string) {
    const at = parse(key);
    if (!at) return;
    const view = store.view(at.serverId);
    if (!view || view.epoch !== at.epoch || store.botGeneration(at.serverId, at.bot) !== at.generation ||
        !view.turnState.bots.some((b) => b.name === at.bot)) return;
    return { view, bot: at.bot };
  }

  function request<K extends MobileOp>(op: K) {
    return (key: string, fields: Omit<OpParams<K>, "bot">) => store.voiceRequest(key, op, fields);
  }

  const info = request("voice.info"), transcribe = request("voice.transcribe"), speak = request("voice.speak");
  const liveStatus = request("voice.live_status"), liveSession = request("voice.live_session");
  const lease = request("voice.lease"), setMode = request("voice.set_mode");
  const sttStart = request("voice.stt.start"), sttChunk = request("voice.stt.chunk");
  const sttStop = request("voice.stt.stop"), sttCancel = request("voice.stt.cancel");
  const ttsStart = request("voice.tts.start"), ttsFeed = request("voice.tts.feed");
  const ttsFinish = request("voice.tts.finish"), ttsStop = request("voice.tts.stop");

  const actions = {
    voiceInfo: (key: string) => info(key, {}),
    voiceTranscribe: (key: string, data_base64: string, mime: string) => transcribe(key, { data_base64, mime }),
    voiceSpeak: (key: string, text: string, part: number) => speak(key, { text, part }),
    voiceLiveStatus: (key: string) => liveStatus(key, {}),
    voiceLiveSession: (key: string, sdp: string, history?: OpParams<"voice.live_session">["history"]) => liveSession(key, { sdp, history }),
    voiceLease: (key: string, kind: "stt" | "tts", name: string, active: boolean) => lease(key, { kind, lease: name, active }),
    voiceSetMode: (key: string, mode: OpParams<"voice.set_mode">["mode"]) => setMode(key, { mode }),
    voiceSttStart: (key: string, sample_rate: number) => sttStart(key, { sample_rate }),
    voiceSttChunk: (key: string, stream_id: string, data_base64: string) => sttChunk(key, { stream_id, data_base64 }),
    voiceSttStop: (key: string, stream_id: string) => sttStop(key, { stream_id }),
    voiceSttCancel: (key: string, stream_id: string) => sttCancel(key, { stream_id }),
    voiceTtsStart: (key: string) => ttsStart(key, {}),
    voiceTtsFeed: (key: string, stream_id: string, text: string) => ttsFeed(key, { stream_id, text }),
    voiceTtsFinish: (key: string, stream_id: string) => ttsFinish(key, { stream_id }),
    voiceTtsStop: (key: string, stream_id: string) => ttsStop(key, { stream_id }),
    onBridgeEvent: store.onVoiceEvent,
  };

  // `chats[key]` resolves just that key's chat on each read: no map of every server's chats is built per poll.
  const chats: Readonly<Record<string, Chat | undefined>> = new Proxy({}, {
    get: (_target, key) => {
      if (typeof key !== "string") return undefined;
      const at = route(key);
      return at?.view.turnState.chats[at.bot];
    },
  });
  const state = { chats };

  /** Whether `key`'s server is connected on the key's own connection: a reconnect makes an old key read closed. */
  const isOpen = (key: string) => route(key)?.view.status === "online";

  function useVoiceTarget(bot?: Bot) {
    const key = bot?.name ?? "";
    const open = useSyncExternalStore(store.subscribe, () => !!key && isOpen(key), () => !!key && isOpen(key));
    const at = key ? route(key) : undefined;
    return {
      scope: at ? voiceScope({ serverId: at.view.server.id, bot: at.bot }) : "",
      serverName: at?.view.server.label ?? "",
      off: null,
      linkDown: !!bot && !open,
    };
  }

  return {
    actions,
    getStore: () => ({ actions, getState: () => state }),
    useStore: () => actions,
    useVoiceTarget,
    route,
  };
}

const adapter = createVoiceAdapter(mobileStore);

export const useStore = adapter.useStore;
export const getStore = adapter.getStore;
export const useVoiceTarget = adapter.useVoiceTarget;
