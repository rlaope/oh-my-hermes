import { afterEach, expect, it, vi } from "vitest";
import { getDraft, setDraft, swarmDraftKey } from "../app/drafts";
import { beforeRetry, sendDraft } from "./send";
import type { SwarmRun } from "./types";

const run = { id: "r1", goal: "Count", status: "blocked", bots: ["lead", "check"], updated: 1, messages: [], tickets: [] } as SwarmRun;
const stuck = [{ id: "t1" }, { id: "t2" }];
afterEach(() => { for (const id of [undefined, "t1", "t2", "t3"]) setDraft(swarmDraftKey("r1", id), ""); });

it("never retries past a correction that is typed but not sent", () => {
  expect(beforeRetry(run, stuck)).toEqual({});
  setDraft(swarmDraftKey("r1", "t3"), "For a ticket that did not stop");
  setDraft(swarmDraftKey("r1"), "  ");
  expect(beforeRetry(run, stuck)).toEqual({});
  setDraft(swarmDraftKey("r1"), "Use boxes");
  expect(beforeRetry(run, stuck)).toEqual({ send: true });
  setDraft(swarmDraftKey("r1", "t2"), "Busan only");
  expect(beforeRetry(run, stuck)).toEqual({ open: "t2" });
});

it("clears a draft only after it was sent, and keeps what was typed meanwhile", async () => {
  const scope = swarmDraftKey("r1", "t1");
  setDraft(scope, " Seoul only ");
  const fails = vi.fn(async () => false);
  expect(await sendDraft(run, "t1", fails)).toBe(false);
  expect(getDraft(scope)).toBe(" Seoul only ");
  expect(await sendDraft(run, "t1", async () => { setDraft(scope, "Seoul only, in boxes"); return true; })).toBe(false);
  expect(getDraft(scope)).toBe("Seoul only, in boxes");
  const sends = vi.fn(async () => true);
  expect(await sendDraft(run, "t1", sends)).toBe(true);
  expect(sends).toHaveBeenCalledWith({ action: "message", run: "r1", ticket: "t1", text: "Seoul only, in boxes" });
  expect(getDraft(scope)).toBe("");
  expect(await sendDraft(run, undefined, sends)).toBe(false);
});
