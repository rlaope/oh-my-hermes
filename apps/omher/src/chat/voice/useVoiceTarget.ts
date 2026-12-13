import { useSyncExternalStore } from "react";
import { useServerMode } from "../../app/remote";
import type { Bot } from "../../lib/protocol";
import { usePeer } from "../../peers/links";
import { getStore } from "../../state/store";
import { voiceDestination } from "./voice";

const bridgeOpen = () => getStore().getState().conn === "open";

export function useVoiceTarget(bot?: Bot) {
  const server = useServerMode();
  const peerId = server.mode === "remote" ? bot?.host?.peer : undefined;
  const peer = usePeer(peerId);
  const primaryOpen = useSyncExternalStore(getStore().subscribe, bridgeOpen, bridgeOpen);
  const destination = voiceDestination(bot, server);
  const linkDown = server.mode === "remote" && (peerId ? peer?.state !== "connected" : !primaryOpen);
  return { ...destination, linkDown };
}
