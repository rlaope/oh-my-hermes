import assert from "node:assert/strict";
import { test } from "node:test";
import { gzipSync } from "node:zlib";
import { asMarkdown, snapshot, snapshotLink } from "../apps/omh-desktop/ui/share.js";
import { decodeSnapshot, SnapshotError, toMarkdown } from "../site/share/snapshot.mjs";

const root = "https://omher.app/share/";
const original = {
  title: "데스크톱 디자인 · 🪽",
  messages: [
    { role: "user", text: "Hello — 안녕\n\n第二行" },
    { role: "assistant", text: "<img src=x>\n![demo](https://example.invalid/photo)\n  plain & simple" },
  ],
};
const payload = (bytes, version) =>
  root + "#v" + version + "." + (version === 1 ? gzipSync(bytes) : Buffer.from(bytes)).toString("base64url");
const link = (chat, version = 1) => payload(JSON.stringify(chat), version);

test("both versions round-trip multilingual text, preserving the Markdown source", async () => {
  for (const version of [0, 1]) {
    const href = link(original, version);
    assert.equal(new URL(href).search, "");
    const chat = await decodeSnapshot(href);
    assert.deepEqual(chat, original);
    assert.equal(toMarkdown(chat), "# " + original.title + "\n\n## User\n\n" + original.messages[0].text +
      "\n\n## Assistant\n\n" + original.messages[1].text);
  }
});

test("a Desktop export opens as the exact selected snapshot and copies identical Markdown", async () => {
  const chat = snapshot("Team notes", [
    { role: "user", text: "こんにちは" },
    { role: "tool", text: "tool output" },
    { role: "assistant", text: "Some longer content. ".repeat(100) },
  ]);
  const href = await snapshotLink(chat);
  assert.ok(href.startsWith(root + "#v1."));
  const decoded = await decodeSnapshot(href);
  assert.deepEqual(decoded, chat);
  assert.equal(toMarkdown(decoded), asMarkdown(chat));
  assert.doesNotMatch(toMarkdown(decoded), /tool output/);
});

test("unsupported versions, malformed base64, gzip, UTF-8 and truncated links fail visibly", async () => {
  const badUtf8 = Buffer.concat([Buffer.from('{"title":"'), Buffer.from([255]), Buffer.from('","messages":[{"role":"user","text":"x"}]}')]);
  for (const href of [root, root + "?v0=abc", root + "#v9.abc", root + "#v0.!", root + "#v1.A",
    link(original) + "=", link(original).slice(0, -5), link(original, 0).replace("#v0.", "#v1."),
    payload(badUtf8, 0), payload(badUtf8, 1), payload("not JSON", 1)]) {
    await assert.rejects(decodeSnapshot(href), SnapshotError);
  }
});

test("only chat messages make it to the reader and Markdown", async () => {
  for (const invalid of [null, {}, { title: null, messages: original.messages }, { title: "x", messages: [] },
    ...[null, { role: "tool", text: "private" }, { role: "system", text: "private" },
      { role: "user", text: ["file"] }].map(msg => ({ title: "x", messages: [msg] }))]) {
    await assert.rejects(decodeSnapshot(link(invalid)), SnapshotError);
  }
  const snapshot = await decodeSnapshot(link({
    title: "", workspace: "/private", messages: [{ role: "user", text: "hello", tool: "private" }],
  }));
  assert.deepEqual(snapshot, { title: "Shared conversation", messages: [{ role: "user", text: "hello" }] });
});

test("caps the entire link before decoding and allows at most 2,000 messages", async () => {
  const messages = Array(2000).fill({ role: "assistant", text: "OK" });
  assert.equal((await decodeSnapshot(link({ title: "x", messages }))).messages.length, 2000);
  await assert.rejects(decodeSnapshot(link({ title: "x", messages: [...messages, ...messages.slice(0, 1)] })), /too large/);
  const href = link(original);
  const boundary = href.replace("/#", "/?" + "x".repeat(65536 - href.length - 1) + "#");
  assert.deepEqual(await decodeSnapshot(boundary), original);
  await assert.rejects(decodeSnapshot(boundary.replace("?", "?x")), /too large/);
});

test("gzip budget is based on inflated UTF-8 bytes, including the JSON envelope", async () => {
  const chat = { title: "테스트", messages: [{ role: "user", text: "" }] };
  chat.messages[0].text = "x".repeat(1024 * 1024 - Buffer.byteLength(JSON.stringify(chat)));
  assert.deepEqual(await decodeSnapshot(link(chat)), chat);
  chat.messages[0].text += "y";
  await assert.rejects(decodeSnapshot(link(chat)), /too large/);
  chat.messages[0].text = "x".repeat(4 * 1024 * 1024);
  await assert.rejects(decodeSnapshot(link(chat)), /too large/);
});

// Exercise the shipped module's event handlers. As in site_copy.test.cjs, the
// fixture supplies a document and a denied clipboard without touching the OS.
class Element {
  constructor(tag) {
    this.tag = tag;
    this.dataset = {};
    this.nodes = [];
    this.handlers = {};
    this.attributes = new Map();
  }
  addEventListener(event, handler) { this.handlers[event] = handler; }
  setAttribute(name, value) { this.attributes.set(name, value); }
  getAttribute(name) { return this.attributes.get(name); }
  append(...nodes) { this.nodes.push(...nodes); }
  replaceChildren(...nodes) { this.nodes = nodes; }
  get children() { return this.nodes.filter(node => node instanceof Element); }
  querySelector(tag) { return this.children.find(child => child.tag === tag); }
  get textContent() { return this.nodes.map(node => node.textContent ?? node).join(""); }
  set textContent(text) { this.replaceChildren(text); }
  focus() { this.focused = true; }
  select() { this.selected = true; }
}

test("the reader keeps markup inert and clears the transcript and copy fallback on hash changes", async t => {
  const page = new Element("html");
  const footer = new Element("footer");
  const fields = Object.fromEntries(
    ["title", "status", "copy", "theme", "messages", "clipboard", "markdown", "dismiss"]
      .map(id => [id, new Element(id)]));
  fields.copy.append(new Element("span"));
  const location = new URL(root);
  const calls = [];
  const record = name => () => { calls.push(name); };
  const storage = { setItem: record("storage") };
  const globals = {
    location, window: page, matchMedia: () => ({ matches: false }),
    document: {
      documentElement: page, getElementById: id => fields[id],
      createElement: tag => new Element(tag), querySelector: tag => tag === "footer" ? footer : null,
      set cookie(value) { calls.push("cookie"); },
    },
    navigator: {
      clipboard: { writeText: async () => { throw new Error("Permission denied"); } },
      sendBeacon: record("beacon"),
    },
    fetch: record("fetch"), XMLHttpRequest: class { constructor() { calls.push("xhr"); } },
    localStorage: storage, sessionStorage: storage, indexedDB: { open: record("indexedDB") },
  };
  for (const [key, value] of Object.entries(globals)) {
    const previous = Object.getOwnPropertyDescriptor(globalThis, key);
    Object.defineProperty(globalThis, key, { configurable: true, value });
    t.after(() => {
      if (previous) Object.defineProperty(globalThis, key, previous);
      else delete globalThis[key];
    });
  }
  await import("../site/share/reader.js");
  const navigate = href => {
    location.href = href;
    return page.handlers.hashchange();
  };

  const first = { ...original, title: "<b>Shared notes</b>" };
  await navigate(link(first, 0));
  assert.equal(fields.title.textContent, first.title);
  assert.equal(fields.title.children.length, 0);
  assert.equal(fields.messages.children.length, first.messages.length);
  for (const [index, row] of fields.messages.children.entries()) {
    const message = row.querySelector("p");
    assert.equal(message.textContent, first.messages[index].text);
    assert.equal(message.children.length, 0);
  }
  await fields.copy.handlers.click();
  assert.equal(fields.clipboard.hidden, false);
  assert.equal(fields.markdown.value, asMarkdown(first));

  const second = { title: "Replacement", messages: [{ role: "user", text: "New text" }] };
  await navigate(link(second));
  assert.equal(fields.title.textContent, second.title);
  assert.equal(fields.messages.children.length, 1);
  assert.equal(fields.messages.children[0].querySelector("p").textContent, "New text");
  assert.equal(fields.clipboard.hidden, true);
  assert.equal(fields.markdown.value, "");

  await fields.copy.handlers.click();
  await navigate(root + "#v1.broken");
  assert.equal(fields.messages.textContent, "");
  assert.notEqual(fields.title.textContent, second.title);
  assert.match(fields.status.textContent, /incomplete|unsupported/);
  assert.equal(fields.copy.hidden, true);
  assert.equal(fields.clipboard.hidden, true);
  assert.equal(fields.markdown.value, "");

  // An older gzip read must not repopulate an already cleared link.
  const pending = navigate(link(first));
  await navigate(root);
  await pending;
  assert.equal(fields.messages.textContent, "");
  assert.equal(fields.copy.hidden, true);
  assert.deepEqual(calls, []);
});
