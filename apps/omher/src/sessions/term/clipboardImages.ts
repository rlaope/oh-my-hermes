// The Paste image key on a phone's key row (TermKeys.tsx): the images `navigator.clipboard.read()` holds, as files the
// terminal takes the way it takes a picked one (sessions.ts `dropOnTerminal`: saved in the session's folder, the saved
// path typed at the prompt). TermKeys.tsx makes the one read on the person's press (rule 97); this only sorts its result
// and never reads the clipboard itself.

export interface TermFile {
  name: string;
  read: () => Promise<Uint8Array>;
}

/** What `navigator.clipboard.read()` resolves to, as far as this looks at it. */
export type ClipboardRead = Promise<readonly { types: readonly string[]; getType(type: string): Promise<Blob> }[]>;

export type ClipboardImages =
  /** the browser has no clipboard read, or refused it (permission, an insecure page, a page without focus) */
  | { kind: "unavailable" }
  /** read, and no item on it holds an image */
  | { kind: "empty" }
  | { kind: "files"; files: TermFile[] };

/** Each clipboard item that holds an image, as `clipboard-<n>.<subtype>` (the subtype's letters and digits only). */
export async function clipboardImages(read: ClipboardRead | undefined): Promise<ClipboardImages> {
  if (!read) return { kind: "unavailable" };
  try {
    const files: TermFile[] = [];
    for (const item of await read) {
      const type = item.types.find((mt) => mt.startsWith("image/"));
      if (!type) continue;
      const blob = await item.getType(type);
      const ext = type.split("/")[1]?.replace(/[^a-z0-9]/gi, "") || "png";
      files.push({ name: `clipboard-${files.length + 1}.${ext}`, read: async () => new Uint8Array(await blob.arrayBuffer()) });
    }
    return files.length ? { kind: "files", files } : { kind: "empty" };
  } catch {
    return { kind: "unavailable" };
  }
}
