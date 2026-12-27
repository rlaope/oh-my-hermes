// In place of the side panel's preview. A phone has no side panel: a file the bot sent says where it opens, and a web
// link never gets here (phone/links.ts).
import type { ChatPreview } from "../../preview/chatPreview";
import { say } from "../PhoneNotice";

export function showChatPreview(target: ChatPreview): boolean {
  if (target.kind !== "file") return false;
  say("phone.fileOnComputer");
  return true;
}
export const websiteUrl = (_: string): string | null => null;
