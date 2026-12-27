// A link on the phone page. A web link opens in the phone's browser; the desktop opens it in the side panel, which a phone
// does not have. Every other link stays closed, and the page says why.
import { phoneApp } from "../app/remote";
import type { Key } from "../i18n";
import { openInBrowser } from "./appLink";
import { say } from "./PhoneNotice";

/** Why this address does not open from a phone, or null when it does: http and https only. */
export function whyNot(href: string): Key | null {
  let u: URL;
  try {
    u = new URL(href.trim());
  } catch {
    return "phone.webLinksOnly";
  }
  if (u.protocol === "omher:") return "phone.onComputer";
  if (!/^https?:$/.test(u.protocol) || u.username || u.password) return "phone.webLinksOnly";
  // the computer's own address: on a phone it would be the phone
  if (/^(?:(?:.+\.)?localhost\.?|127\.[\d.]+|0\.0\.0\.0|\[::1?\])$/.test(u.hostname)) return "phone.linkOnComputer";
  return null;
}

/** Decides for every link of the page, before the chat's own click handlers. */
export function openLinks(): () => void {
  const click = (e: MouseEvent) => {
    const a = e.target instanceof Element ? e.target.closest<HTMLAnchorElement>("a[href]") : null;
    if (!a) return;
    e.stopPropagation();
    const href = a.getAttribute("href") ?? "";
    const why = whyNot(href);
    if (why) {
      e.preventDefault();
      say(why);
      return;
    }
    if (phoneApp()) {
      e.preventDefault();
      if (!openInBrowser(new URL(href.trim()).href)) say("phone.app.linkFailed");
      return;
    }
    a.href = new URL(href.trim()).href; // what was checked: the browser reads "https:x" against this page
    a.target = "_blank";
    a.rel = "noopener noreferrer";
  };
  document.addEventListener("click", click, true);
  return () => document.removeEventListener("click", click, true);
}
