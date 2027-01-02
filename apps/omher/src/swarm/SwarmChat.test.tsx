import { renderToStaticMarkup } from "react-dom/server";
import { expect, it, vi } from "vitest";
import { appendTextToDraft, getDraft, setDraft, swarmDraftKey } from "../app/drafts";
import { t } from "../i18n";
import { initialRun, MAX_TEXT } from "./model";
import { SwarmChat } from "./SwarmChat";
import type { SwarmRun, SwarmTicket } from "./types";

const one: SwarmTicket = { id: "a", role: "work", title: "Inventory", depends: [], bot: "alpha",
  attempt: 1, status: "done", result: "First reply\n\nEvidence: private checks" };
const two: SwarmTicket = { ...one, id: "b", bot: "beta", title: "Shipment", result: "Second reply" };
const run: SwarmRun = { id: "active", status: "working", goal: "Check order", updated: 1,
  tickets: [one, two], bots: ["alpha", "beta"], messages: [
    { text: "Original instruction" },
    { text: "Update order", completed: ["a"], delivery: "sent", targets: ["b"] },
    { text: "Scoped edit", ticket: "b", delivery: "unconfirmed" },
    { text: "Add summary", delivery: "saved" },
  ] };

it("opens a new draft after closed work and preserves an active run when there is no draft", () => {
  const done = { ...run, id: "past", status: "done" as const };
  expect(initialRun([done, { ...run, status: "cancelled" }], "")).toBe("");
  expect(initialRun([done, run], "")).toBe("active");
  expect(initialRun([run], "unfinished draft")).toBe("");
});

it("appends an entire source once or leaves the Swarm draft intact", () => {
  const key = swarmDraftKey();
  const before = "x".repeat(MAX_TEXT - 5);
  try {
    setDraft(key, before);
    expect(appendTextToDraft(key, "long", MAX_TEXT)).toBeNull();
    expect(getDraft(key)).toBe(before);
    const result = before + "\n\nrow";
    expect(appendTextToDraft(key, "row", MAX_TEXT)).toBe(result);
    expect(appendTextToDraft(key, "row", MAX_TEXT)).toBe(result);
    expect(getDraft(key)).toBe(result);
  } finally {
    setDraft(key, "");
  }
});

it("interleaves observed replies with team updates without leaking ticket messages or evidence", () => {
  const html = renderToStaticMarkup(<SwarmChat run={run} bots={[]} pick={vi.fn()}/>);
  expect(html).toContain("Original instruction");
  expect(html).toContain("First reply");
  expect(html).toContain("Second reply");
  expect(html.indexOf("First reply")).toBeLessThan(html.indexOf("Update order"));
  expect(html.indexOf("Update order")).toBeLessThan(html.indexOf("Second reply"));
  expect(html).toContain(t("swarm.queuedLive", { name: "Shipment" }));
  expect(html).toContain(t("swarm.savedNext"));
  expect(html).not.toMatch(/private checks|Scoped edit|unconfirmed/);
});

it("distinguishes a ticket's uncertain receipt from accepted team instructions", () => {
  const html = renderToStaticMarkup(<SwarmChat run={run} ticket={two} bots={[]} pick={vi.fn()}/>);
  expect(html).toContain("Scoped edit");
  expect(html).toContain(t("swarm.uncertain"));
  expect(html).not.toMatch(/First reply|Update order|Add summary/);
});
