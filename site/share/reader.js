import { decodeSnapshot, toMarkdown, SnapshotError } from "./snapshot.mjs";

const byId = id => document.getElementById(id);
const heading = byId("title");
const status = byId("status");
const messages = byId("messages");
const footer = document.querySelector("footer");
const copy = byId("copy");
const copyLabel = copy.querySelector("span");
const theme = byId("theme");
const manual = byId("clipboard");
const markdown = byId("markdown");
const emptyTitle = heading.textContent;
const emptyStatus = status.textContent;
let request;
let snapshot;
let resetCopy;

function setTheme(dark) {
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  theme.setAttribute("aria-pressed", String(dark));
}

setTheme(matchMedia("(prefers-color-scheme: dark)").matches);
theme.hidden = false;
theme.addEventListener("click", () => setTheme(theme.getAttribute("aria-pressed") !== "true"));

function closeManual() {
  manual.hidden = true;
  markdown.value = "";
}

byId("dismiss").addEventListener("click", () => {
  closeManual();
  copy.focus();
});

copy.addEventListener("click", async () => {
  const current = snapshot;
  if (!current) return;
  const text = toMarkdown(current);
  clearTimeout(resetCopy);
  closeManual();
  try {
    await navigator.clipboard.writeText(text);
    if (snapshot !== current) return;
    copyLabel.textContent = "Copied";
    resetCopy = setTimeout(() => { copyLabel.textContent = "Copy Markdown"; }, 2200);
  } catch {
    if (snapshot !== current) return;
    copyLabel.textContent = "Copy Markdown";
    markdown.value = text;
    manual.hidden = false;
    markdown.focus();
    markdown.select();
  }
});

function messageNode({ role, text }) {
  const item = document.createElement("li");
  const author = document.createElement("span");
  const body = document.createElement("p");
  item.className = role;
  author.className = "role";
  author.textContent = role === "user" ? "User" : "Assistant";
  body.className = "message";
  body.dir = "auto";
  // Even Markdown links, code and image references are inert, selectable text.
  body.textContent = text;
  item.append(author, body);
  return item;
}

async function showSnapshot() {
  request?.abort();
  request = new AbortController();
  const { signal } = request;
  clearTimeout(resetCopy);
  closeManual();
  copyLabel.textContent = "Copy Markdown";
  snapshot = null;
  footer.hidden = copy.hidden = true;
  messages.replaceChildren();
  heading.textContent = location.hash ? "Opening conversation…" : emptyTitle;
  status.textContent = location.hash ? "" : emptyStatus;
  if (!location.hash) return;
  try {
    const chat = await decodeSnapshot(location.href, signal);
    if (signal.aborted) return;
    const count = chat.messages.length;
    heading.textContent = chat.title;
    status.textContent = `${count} message${count === 1 ? "" : "s"} · Read-only snapshot`;
    messages.replaceChildren(...chat.messages.map(messageNode));
    snapshot = chat;
    footer.hidden = copy.hidden = false;
  } catch (error) {
    if (signal.aborted) return;
    heading.textContent = "Can’t open this conversation";
    status.textContent = error instanceof SnapshotError ? error.message : "Open the complete link in a current browser.";
  }
}

window.addEventListener("hashchange", showSnapshot);
showSnapshot();
