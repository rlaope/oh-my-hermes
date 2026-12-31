import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { applyTemplate, checkTemplateSkill, pendingTemplate, setPendingTemplate } from "./pending";
import { APPLY_SKILL, applyMessage } from "./templates";

const { request, sendTo, items } = vi.hoisted(() => ({
  request: vi.fn(),
  sendTo: vi.fn(),
  items: [] as { kind: "user"; text: string; error?: string }[],
}));

vi.mock("./bots", () => ({
  withBridge: (fn: (bridge: { request: typeof request }) => unknown) => fn({ request }),
}));
vi.mock("../state/store", () => ({
  getStore: () => ({ actions: { sendTo }, getState: () => ({ chats: { kami: { items } } }) }),
}));

describe("pending bot template", () => {
  beforeEach(() => {
    const local = new Map<string, string>();
    vi.stubGlobal("localStorage", {
      getItem: (key: string) => local.get(key) ?? null,
      setItem: (key: string, value: string) => local.set(key, value),
      removeItem: (key: string) => local.delete(key),
    });
    items.length = 0;
    request.mockReset();
    sendTo.mockReset();
    setPendingTemplate("kami", "pr-review");
  });

  afterEach(() => vi.unstubAllGlobals());

  it("checks the exact profile and skill without sending or changing the pending step on open", async () => {
    request.mockResolvedValue({ skills: [{ name: "omh-doctor" }, { name: APPLY_SKILL + "-beta" }] });
    await expect(checkTemplateSkill("kami")).resolves.toBe("missing");
    expect(request).toHaveBeenCalledWith("skills.list", { bot: "kami" });
    expect(sendTo).not.toHaveBeenCalled();
    expect(pendingTemplate("kami")).toBe("pr-review");
  });

  it("rechecks on apply, distinguishing a failed read from a missing skill", async () => {
    request.mockResolvedValueOnce({ skills: [{ name: APPLY_SKILL }] })
      .mockRejectedValueOnce(new Error("not connected"))
      .mockResolvedValueOnce({ skills: [] });
    await expect(checkTemplateSkill("kami")).resolves.toBe("ready");
    await expect(applyTemplate("kami", "pr-review")).resolves.toBe("unreadable");
    await expect(applyTemplate("kami", "pr-review")).resolves.toBe("missing");
    expect(sendTo).not.toHaveBeenCalled();
    expect(pendingTemplate("kami")).toBe("pr-review");
  });

  it("keeps a failed send pending, then clears only this bot on successful retry", async () => {
    setPendingTemplate("other", "inbox-triage");
    request.mockResolvedValue({ skills: [{ name: APPLY_SKILL }] });
    sendTo.mockRejectedValueOnce(new Error("offline"))
      .mockImplementationOnce((_bot, text) => { items.push({ kind: "user", text, error: "offline" }); })
      .mockImplementationOnce((_bot, text) => { items.push({ kind: "user", text }); });
    for (let i = 0; i < 2; i++) {
      await expect(applyTemplate("kami", "pr-review")).resolves.toBe("sendFailed");
      expect(pendingTemplate("kami")).toBe("pr-review");
    }
    await expect(applyTemplate("kami", "pr-review")).resolves.toBe("sent");
    expect(request).toHaveBeenCalledTimes(3);
    expect(sendTo).toHaveBeenCalledTimes(3);
    expect(sendTo).toHaveBeenLastCalledWith("kami", applyMessage("pr-review"));
    expect(pendingTemplate("kami")).toBeNull();
    expect(pendingTemplate("other")).toBe("inbox-triage");
  });
});
