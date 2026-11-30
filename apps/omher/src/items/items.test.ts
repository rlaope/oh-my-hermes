import { describe, expect, it } from "vitest";
import { doneMeans, grouped, groupOf, kanbanVersionOk, markOf, poolWaitText, prLabel, waitingLine, type KanbanTask } from "./items";

const base: KanbanTask = { id: "t_00000001", title: "x", status: "todo", assignee: "kami", body: "", result: "", created_at: 100, started_at: null, completed_at: null, session_id: null, error: null, pr: null, waiting: null };
const task = (over: Partial<KanbanTask>): KanbanTask => ({ ...base, ...over });

describe("Kanban items", () => {
  it("groups by status in the list's order, blocked and scheduled together, archived left out", () => {
    const tasks = [
      task({ id: "t_00000001", status: "done", completed_at: 5 }),
      task({ id: "t_00000002", status: "running", started_at: 9 }),
      task({ id: "t_00000003", status: "blocked" }),
      task({ id: "t_00000004", status: "scheduled" }),
      task({ id: "t_00000005", status: "ready" }),
      task({ id: "t_00000006", status: "triage" }),
      task({ id: "t_00000007", status: "review" }),
      task({ id: "t_00000008", status: "archived" }),
      task({ id: "t_00000009", status: "done", completed_at: 50 }),
    ];
    const g = grouped(tasks);
    expect(g.map((x) => x.group)).toEqual(["running", "blocked", "review", "todo", "done"]);
    expect(g.find((x) => x.group === "blocked")!.tasks.map((t) => t.status).sort()).toEqual(["blocked", "scheduled"]);
    expect(g.find((x) => x.group === "done")!.tasks.map((t) => t.id)).toEqual(["t_00000009", "t_00000001"]); // newest first
    expect(groupOf("archived")).toBeNull();
    expect(g.flatMap((x) => x.tasks).length).toBe(8);
  });

  it("marks: amber spinner running, green check done, x canceled", () => {
    expect(markOf("running")).toBe("spin");
    expect(markOf("done")).toBe("check");
    expect(markOf("archived")).toBe("x");
    expect(markOf("blocked")).toBe("you");
    expect(markOf("scheduled")).toBe("wait");
    expect(markOf("todo")).toBe("dot");
  });

  it("Done means is the task body, without a leading 'Done means:'", () => {
    expect(doneMeans({ body: "Done means: CI on #3292 is green." })).toBe("CI on #3292 is green.");
    expect(doneMeans({ body: "  done means :  x" })).toBe("x");
    expect(doneMeans({ body: "Ship it\nwith tests" })).toBe("Ship it\nwith tests");
    expect(doneMeans({ body: "" })).toBe("");
  });

  it("the PR chip names owner/repo#n", () => {
    expect(prLabel({ url: "https://github.com/rlaope/oh-my-hermes/pull/3292", repo: "rlaope/oh-my-hermes", number: 3292 })).toBe("rlaope/oh-my-hermes#3292");
  });

  it("the waiting line: Hermes' block reason, the pool's word for a running item, nothing else", () => {
    expect(waitingLine(task({ status: "blocked", waiting: "CI on #3292" }), "kami")).toBe("CI on #3292");
    expect(waitingLine(task({ status: "scheduled", waiting: "after the 18:00 quota reset" }), "kami")).toBe("after the 18:00 quota reset");
    expect(waitingLine(task({ status: "blocked", waiting: null }), "kami")).toBeNull();
    expect(waitingLine(task({ status: "running" }), "kami")).toBeNull(); // poolWaitText is not wired yet
    expect(poolWaitText("kami")).toBeNull();
    const pool = (b: string) => (b === "kami" ? "waiting on usage limit · back at 18:00" : null);
    expect(waitingLine(task({ status: "running" }), "kami", pool)).toBe("waiting on usage limit · back at 18:00");
    expect(waitingLine(task({ status: "running" }), "friren", pool)).toBeNull();
    expect(waitingLine(task({ status: "todo", waiting: "x" }), "kami", pool)).toBeNull();
  });

  it("needs Hermes 0.23.5; an unknown version is let through", () => {
    expect(kanbanVersionOk("0.23.3")).toBe(false);
    expect(kanbanVersionOk("0.23.4")).toBe(false);
    expect(kanbanVersionOk("0.22.9")).toBe(false);
    expect(kanbanVersionOk("0.23.5")).toBe(true);
    expect(kanbanVersionOk("0.24.0")).toBe(true);
    expect(kanbanVersionOk("1.0.0")).toBe(true);
    expect(kanbanVersionOk("0.0.0")).toBe(true);
    expect(kanbanVersionOk("mock")).toBe(true);
    expect(kanbanVersionOk(undefined)).toBe(true);
  });
});
