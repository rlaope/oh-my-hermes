/** The app's regions: each one stops alone when something in it throws while it draws (Region.tsx). */
export type RegionName = "sidebar" | "main" | "panel";

const PART: Record<RegionName, string> = { sidebar: "the sidebar", main: "the page", panel: "the panel" };
const FRAMES = 12;
const LINK = String.raw`\b([a-z][a-z0-9+.-]*:\/\/)`;

/** What a link or a long opaque string could carry that the person did not mean to hand over. */
function scrub(text: string): string {
  return (
    text
      // a link's user and password
      .replace(new RegExp(LINK + String.raw`[^\s/@]+@`, "gi"), "$1")
      // a link's query and fragment, whatever its scheme (the relay's and the bridge's are ws:// with ?token=)
      .replace(new RegExp(LINK + String.raw`([^\s?#)]*)[?#][^\s)]*`, "gi"), "$1$2")
      // the value after a word that names a secret: "Bearer x", "token x", "password: x", "key=x"
      .replace(/\b(bearer|token)(\s*[=:]\s*|\s+)[^\s&"')]+/gi, "$1$2…")
      .replace(/\b(key|secret|password|passwd|auth|authorization)(\s*[=:]\s*)[^\s&"')]+/gi, "$1$2…")
      // anything long and opaque, one path segment at a time (a word of letters alone is a name)
      .replace(/[A-Za-z0-9+_=-]{24,}/g, (s) => (/^[a-z]+$/i.test(s) ? s : "…"))
  );
}

/** What a stopped region says: the error's one line (`head`), and the text Copy details puts on the clipboard — which
 *  part stopped, the error, and where in the tree it was thrown. */
export function crashDetails(region: RegionName, error: unknown, componentStack: string): { head: string; text: string } {
  const head = scrub(error instanceof Error ? `${error.name}: ${error.message}` : String(error));
  const frames = componentStack
    .split("\n")
    .map((l) => l.trim())
    .filter(Boolean)
    .slice(0, FRAMES);
  return { head, text: scrub([`omher: ${PART[region]} stopped`, head, ...frames].join("\n")) };
}
