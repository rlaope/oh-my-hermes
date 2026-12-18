import { beforeEach, expect, it, vi } from "vitest";
import { closeKanbanClient, kanbanShow } from "./client";

const request = vi.hoisted(() => vi.fn());
vi.mock("../lib/bridge", () => ({
  BridgeClient: class {
    connect = async () => {};
    request = request;
    close() {}
  },
}));
beforeEach(() => {
  closeKanbanClient();
  request.mockReset();
});

it("requires both board and task identity, including with an older bridge", async () => {
  const task = { id: "t_abcdef12" };
  for (const answer of [{ task }, { task, board: "other" }, { task: { id: "t_aaaaaaaa" }, board: "work" }]) {
    request.mockResolvedValueOnce(answer);
    await expect(kanbanShow("alice", task.id, "work")).rejects.toThrow("kanban_scope_mismatch");
  }
  request.mockResolvedValueOnce({ task, board: "work" });
  await expect(kanbanShow("alice", task.id, "work")).resolves.toEqual(task);
  expect(request).toHaveBeenCalledTimes(4);
  for (const args of request.mock.calls) expect(args).toEqual(["kanban.show", { bot: "alice", task: task.id, board: "work" }]);
});

it("leaves an ordinary Items read unscoped", async () => {
  const task = { id: "t_abcdef12" };
  request.mockResolvedValueOnce({ task });
  await expect(kanbanShow("alice", task.id)).resolves.toEqual(task);
  expect(request).toHaveBeenCalledWith("kanban.show", { bot: "alice", task: task.id });
});
