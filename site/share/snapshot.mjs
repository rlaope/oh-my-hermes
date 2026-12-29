// The entire snapshot travels in the URL fragment. Only a version and unpadded
// base64url are accepted, so a truncated or rewritten link fails visibly.
const MAX_LINK = 64 * 1024;
const MAX_JSON = 1024 * 1024;
const MAX_MESSAGES = 2000;

export class SnapshotError extends Error {}

function invalid() {
  throw new SnapshotError("The link is incomplete or unsupported. Ask the sender for a new copy.");
}

function tooLarge() {
  throw new SnapshotError("This snapshot is too large. Ask the sender to share a shorter conversation.");
}

async function gunzip(bytes, signal) {
  if (typeof DecompressionStream !== "function") {
    throw new SnapshotError("Open this compressed link in a browser that supports gzip decompression.");
  }
  // Feed a bounded amount of compressed data per pull. A single large write
  // could expand far past the limit before the consumer gets its first read.
  let offset = 0;
  const input = new ReadableStream({
    pull(controller) {
      const chunk = bytes.subarray(offset, offset + 512);
      controller.enqueue(chunk);
      offset += chunk.length;
      if (offset === bytes.length) controller.close();
    },
  });
  const reader = input.pipeThrough(new DecompressionStream("gzip"), { signal }).getReader();
  const decoder = new TextDecoder("utf-8", { fatal: true });
  let total = 0;
  const parts = [];
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      total += value.byteLength;
      if (total > MAX_JSON) tooLarge();
      parts.push(decoder.decode(value, { stream: true }));
    }
    parts.push(decoder.decode());
    return parts.join("");
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}

export async function decodeSnapshot(href, signal) {
  if (href.length > MAX_LINK) tooLarge();
  const match = /^#v([01])\.([\w-]+)$/.exec(new URL(href).hash);
  if (!match) invalid();
  try {
    const encoded = match[2].replaceAll("-", "+").replaceAll("_", "/");
    const binary = atob(encoded);
    if (btoa(binary).replace(/=+$/, "") !== encoded) invalid();
    const bytes = Uint8Array.from(binary, c => c.charCodeAt(0));
    const text = match[1] === "1"
      ? await gunzip(bytes, signal)
      : new TextDecoder("utf-8", { fatal: true }).decode(bytes);
    const chat = JSON.parse(text);
    if (typeof chat?.title !== "string" || !Array.isArray(chat.messages) || !chat.messages.length) invalid();
    if (chat.messages.length > MAX_MESSAGES) tooLarge();
    const messages = chat.messages.map(message => {
      if (typeof message?.text !== "string" || !["user", "assistant"].includes(message.role)) invalid();
      return { role: message.role, text: message.text };
    });
    return { title: chat.title.trim() || "Shared conversation", messages };
  } catch (error) {
    if (error instanceof SnapshotError || signal?.aborted) throw error;
    invalid();
  }
}

export function toMarkdown(chat) {
  const blocks = ["# " + chat.title];
  for (const { role, text } of chat.messages) {
    blocks.push((role === "user" ? "## User" : "## Assistant") + "\n\n" + text);
  }
  return blocks.join("\n\n");
}
