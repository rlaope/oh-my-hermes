// In place of peers/links.ts, which attaches the computers connected over SSH: omher on the computer does that, and a phone
// is not told their links' state. Their bots are in the bridge's own list, with their name and whether they are online.
import type { PeerStatus } from "../../peers/host";

export const usePeer = (_id: string | undefined): PeerStatus | undefined => undefined;
